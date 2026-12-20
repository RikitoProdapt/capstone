"""landing/ の取り込み(clear zone)。`python -m racopilot.docintake` で1回流す。何度流しても同じ結果になる。

順番: 加入者台帳 → タリフ PDF → 苦情 → 検索の索引。
業務のストア、Kafka、検索の索引に出すのはマスク済みの値だけ。ログにはファイル名と件数と理由の符号だけを書く。
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import psycopg
from psycopg.types.json import Jsonb

from ..masking import Masker
from ..vault import Vault
from ..copilot.guard import DEFAULT_GUARD
from .complaints import Complaint, mask_complaint, read_complaint, safe_name
from .publisher import Publisher
from .subscribers import load_subscribers, name_vocabulary
from .tariffs import TariffDoc, TariffRejected, parse_tariff_pdf, rates_as_text

log = logging.getLogger(__name__)
TOPIC_TARIFF = "ra.tariff"

_UPSERT_DOCUMENT = """
INSERT INTO document (doc_id, kind, title, body, plan, circle, doc_date, sub_token, source_ref, restricted)
VALUES (%(doc_id)s, %(kind)s, %(title)s, %(body)s, %(plan)s, %(circle)s, %(doc_date)s, %(sub_token)s,
        %(source_ref)s, false)
ON CONFLICT (doc_id) DO UPDATE SET
    title = EXCLUDED.title, body = EXCLUDED.body, plan = EXCLUDED.plan, circle = EXCLUDED.circle,
    doc_date = EXCLUDED.doc_date, sub_token = EXCLUDED.sub_token, source_ref = EXCLUDED.source_ref,
    indexed_at = CASE WHEN document.title = EXCLUDED.title AND document.body = EXCLUDED.body
                       AND document.plan IS NOT DISTINCT FROM EXCLUDED.plan
                       AND document.circle IS NOT DISTINCT FROM EXCLUDED.circle
                       AND document.doc_date IS NOT DISTINCT FROM EXCLUDED.doc_date
                      THEN document.indexed_at ELSE NULL END
"""


@dataclass
class IntakeReport:
    subscribers: int = 0
    subscribers_rejected: int = 0
    subscribers_deactivated: int = 0                # 今回の台帳に無かった(解約した)加入者
    tariffs: int = 0
    tariff_clauses: int = 0
    complaints: int = 0
    indexed: int | None = None                      # None は、索引に入れられなかった(後で入る)
    rejected: list[tuple[str, str]] = field(default_factory=list)     # (ファイル名, 理由の符号)


def store_tariff(conn: psycopg.Connection, doc: TariffDoc, masker: Masker) -> int:
    """料金表、変更の履歴、条項の文書を書く。書いた条項の数を返す。"""
    conn.execute(
        "INSERT INTO tariff (tariff_id, doc_version, effective_from, name, circles, pack_price, rates, "
        "zero_rated_groups, source_doc) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (tariff_id, doc_version) DO UPDATE SET effective_from = EXCLUDED.effective_from, "
        "name = EXCLUDED.name, circles = EXCLUDED.circles, pack_price = EXCLUDED.pack_price, rates = EXCLUDED.rates, "
        "zero_rated_groups = EXCLUDED.zero_rated_groups, source_doc = EXCLUDED.source_doc, loaded_at = now()",
        (doc.tariff_id, doc.doc_version, doc.effective_from, doc.name, doc.circles, doc.pack_price,
         Jsonb(doc.rates), doc.zero_rated_groups, doc.source_doc))
    conn.execute(
        "INSERT INTO tariff_change (tariff_id, kind, version, changed_at, source, detail) "
        "VALUES (%s, 'document', %s, %s, %s, %s) ON CONFLICT (tariff_id, kind, version) DO UPDATE SET "
        "changed_at = EXCLUDED.changed_at, source = EXCLUDED.source, detail = EXCLUDED.detail",
        (doc.tariff_id, doc.version_label, doc.effective_from, doc.source_doc,
         Jsonb({"name": doc.name, "pack_price": doc.pack_price, "doc_version": doc.doc_version,
                "zero_rated_groups": doc.zero_rated_groups, "rates": len(doc.rates)})))
    circle = doc.circles[0] if len(doc.circles) == 1 else None
    label = f"{doc.name} ({doc.tariff_id} v{doc.version_label})"
    rows: list[dict[str, Any]] = [{
        "doc_id": f"tariff:{doc.tariff_id}:v{doc.version_label}:rates", "title": f"{label} rate table",
        "body": rates_as_text(doc), "source_ref": f"{doc.source_doc} p.{doc.rates_page} rate table"}]
    for clause in doc.clauses:
        number = clause["clause_id"].rsplit("-", 1)[1]
        rows.append({"doc_id": f"tariff:{doc.tariff_id}:v{doc.version_label}:c{number}",
                     "title": f"{label} clause {number}", "body": clause["text"],
                     "source_ref": f"{doc.source_doc} p.{clause['page']} §{number}"})
    with conn.cursor() as cur:
        cur.executemany(_UPSERT_DOCUMENT, [
            {**r, "kind": "tariff_clause", "plan": doc.tariff_id, "circle": circle,
             "doc_date": doc.effective_from.date(), "sub_token": None} for r in rows])
    return len(doc.clauses)


def load_tariffs(folder: Path, masker: Masker, pg_dsn: str, publisher: Publisher, report: IntakeReport) -> None:
    docs: list[TariffDoc] = []
    for path in sorted(folder.glob("*.pdf")):
        try:
            doc = parse_tariff_pdf(path)
        except TariffRejected as rejected:
            report.rejected.append((path.name, rejected.reason))
            log.warning("tariff document rejected: file=%s reason=%s", safe_name(path), rejected.reason)
            continue
        # タリフ文書は事業者の公開文書だが、検索と LLM に渡るので、条項の文も同じ規則で掃除しておく
        for clause in doc.clauses:
            clause["text"] = DEFAULT_GUARD.redact(masker.scrub_text(clause["text"]))
        docs.append(doc)
    # 同じタリフは、効力の始まりが古い版から順に出す(圧縮トピックに残るのが最新の版になるように)
    docs.sort(key=lambda d: (d.tariff_id, d.effective_from, d.doc_version))
    for doc in docs:
        with psycopg.connect(pg_dsn) as conn:
            report.tariff_clauses += store_tariff(conn, doc, masker)
        publisher.publish(TOPIC_TARIFF, doc.tariff_id, doc.message())
        report.tariffs += 1
    publisher.flush()


def store_complaints(pg_dsn: str, complaints: list[Complaint]) -> None:
    with psycopg.connect(pg_dsn) as conn, conn.cursor() as cur:
        cur.executemany(_UPSERT_DOCUMENT, [{
            "doc_id": c.doc_id, "kind": "complaint", "title": c.title, "body": c.body, "plan": c.plan,
            "circle": c.circle, "doc_date": c.doc_date, "sub_token": c.sub_token, "source_ref": c.source_ref,
        } for c in complaints])


def complaint_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in (".txt", ".eml")) if folder.is_dir() else []


def load_complaints(folder: Path, masker: Masker, vault: Vault, pg_dsn: str, vocabulary: set[str],
                    report: IntakeReport, files: list[Path] | None = None) -> None:
    """`files` を渡せばそれだけ(見張りで、新しく置かれたもの)。渡さなければ置き場の全部。"""
    files = complaint_files(folder) if files is None else files
    for at in range(0, len(files), 500):
        # 500 件ずつ。保管庫の KYC はバッチごとに1回で読む(1件ずつ読むと、接続を開く時間が件数の分だけかかる)
        parsed = []
        for path in files[at:at + 500]:
            try:
                parsed.append((path, read_complaint(path, masker)))
            except OSError:
                report.rejected.append((path.name, "unreadable"))
                log.warning("complaint rejected: file=%s reason=unreadable", safe_name(path))
        kyc = vault.get_kyc_many([p[2] for _, p in parsed if p[2]])
        batch = [mask_complaint(path, masker, vault, vocabulary, parsed=p, kyc=kyc.get(p[2] or "", {}))
                 for path, p in parsed]
        report.complaints += len(batch)
        if batch:
            store_complaints(pg_dsn, batch)


PARTS = ("tariffs", "subscribers", "complaints")
SETTLE_SECONDS = 3.0


def watch_complaints(landing_dir: str | Path, *, masker: Masker, vault: Vault, pg_dsn: str,
                     reindex: Callable[[], int] | None, every: float,
                     stop: Callable[[], bool] = lambda: False) -> None:
    """苦情の置き場を見張り、新しく置かれたファイルを取り込み続ける(流し続けの送り手は、苦情を時々置く)。

    最初の回は置き場の全部を取り込む(何度入れても同じ結果)。そのあとは、まだ取り込んでいないファイルだけ。
    台帳の氏名の語は最初に1回だけ読む(本番の人数では台帳が大きい。台帳を入れ直したら、見張りを起こし直す)。"""
    landing = Path(landing_dir)
    vocabulary = name_vocabulary(landing / "subscribers.csv")
    seen: set[str] = set()
    while not stop():
        # 書き終わったばかりかもしれないもの(この数秒に変わったもの)は、次の回に読む
        settled = time.time() - SETTLE_SECONDS
        new = [p for p in complaint_files(landing / "complaints")
               if p.name not in seen and p.stat().st_mtime <= settled]
        if new:
            report = IntakeReport()
            load_complaints(landing / "complaints", masker, vault, pg_dsn, vocabulary, report, files=new)
            seen.update(p.name for p in new)
            if reindex is not None:
                try:
                    reindex()
                except Exception as exc:  # noqa: BLE001 索引に入らなかった文書は indexed_at が NULL のまま。次の回に入る
                    log.warning("search index unavailable, documents stay pending: %s", type(exc).__name__)
            log.info("docintake watch: complaints=%d rejected=%d", report.complaints, len(report.rejected))
        time.sleep(every)


def run_intake(landing_dir: str | Path, *, masker: Masker, vault: Vault, pg_dsn: str, publisher: Publisher,
               reindex: Callable[[], int] | None = None, parts: tuple[str, ...] = PARTS, workers: int = 1,
               worker_args: tuple | None = None) -> IntakeReport:
    """landing/ を1回取り込む。`reindex` は検索の索引に入れる関数(落ちていても取り込みは止めない)。

    料金表を先に入れる(検査がすぐ要る。数十秒)。加入者台帳は件数が多く(本番の人数で 5,000 万行)、検査の流れは
    台帳を使わないので、`parts` で分けて、流し始めた後に裏で入れられる。苦情は台帳の氏名を使うので台帳の後。
    """
    landing = Path(landing_dir)
    report = IntakeReport()
    subscribers = landing / "subscribers.csv"
    if "tariffs" in parts:
        load_tariffs(landing / "tariffs", masker, pg_dsn, publisher, report)
    if "subscribers" in parts and subscribers.exists():
        counts = load_subscribers(subscribers, masker, vault, pg_dsn, workers=workers, worker_args=worker_args)
        report.subscribers, report.subscribers_rejected = counts["loaded"], counts["rejected"]
        report.subscribers_deactivated = counts["deactivated"]
    if "complaints" in parts:
        load_complaints(landing / "complaints", masker, vault, pg_dsn, name_vocabulary(subscribers), report)
    if reindex is not None:
        try:
            report.indexed = reindex()
        except Exception as exc:  # noqa: BLE001 索引の障害で取り込みを止めない。indexed_at が NULL のまま残り、後で入る
            log.warning("search index unavailable, documents stay pending: %s", type(exc).__name__)
            report.indexed = None
    log.info("docintake: subscribers=%d tariffs=%d clauses=%d complaints=%d rejected=%d", report.subscribers,
             report.tariffs, report.tariff_clauses, report.complaints, len(report.rejected))
    return report


def main() -> None:
    from ..config import Settings, read_key
    from ..search import open_search
    from ..vault import load_vault_key
    from .publisher import KafkaPublisher

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    if not settings.vault_pg_dsn:
        raise RuntimeError("VAULT_PG_DSN が設定されていない")
    mask_key = read_key(settings.mask_key_file, "マスク")
    vault_key = load_vault_key(settings.vault_key_file)
    masker = Masker.from_files(mask_key, settings.ref_dir)
    vault = Vault(settings.vault_pg_dsn, vault_key, masker)
    search = open_search(settings.pg_dsn, settings.qdrant_url)
    # DOCINTAKE_PARTS: 取り込む物(既定は全部)。DOCINTAKE_WORKERS: 台帳を並列に入れるプロセスの数(既定は CPU の数)
    parts = tuple(p.strip() for p in os.environ.get("DOCINTAKE_PARTS", ",".join(PARTS)).split(",") if p.strip())
    unknown = set(parts) - set(PARTS)
    if unknown:
        raise RuntimeError(f"DOCINTAKE_PARTS に知らない物がある: {sorted(unknown)}")
    workers = int(os.environ.get("DOCINTAKE_WORKERS", str(os.cpu_count() or 1)))
    # DOCINTAKE_WATCH_SECONDS: あれば、1回流して終わらず、苦情の置き場を見張り続ける(この間隔で見る)
    watch = os.environ.get("DOCINTAKE_WATCH_SECONDS")
    if watch:
        watch_complaints(settings.landing_dir, masker=masker, vault=vault, pg_dsn=settings.pg_dsn,
                         reindex=search.reindex, every=float(watch))
        return
    run_intake(settings.landing_dir, masker=masker, vault=vault, pg_dsn=settings.pg_dsn,
               publisher=KafkaPublisher(settings.kafka_bootstrap), reindex=search.reindex, parts=parts,
               workers=workers, worker_args=(mask_key, str(settings.ref_dir), settings.vault_pg_dsn, vault_key,
                                             settings.pg_dsn))
