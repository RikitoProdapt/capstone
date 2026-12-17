"""加入者台帳(`landing/subscribers.csv`)の取り込み(clear zone)。

- MSISDN、IMSI、IMEI、口座番号はトークンにし、対応を保管庫に入れる。
- 氏名、住所、口座番号は保管庫だけに置く(暗号化)。身分証の番号(`id_doc_no`)は読んだ行から捨てる。
- 業務のストアには、マスク済みの台帳(`subscriber_profile`)だけを書く。
"""
from __future__ import annotations

import csv
import logging
import re
from datetime import date
from pathlib import Path

import psycopg

from ..masking import Masker
from ..vault import Vault

log = logging.getLogger(__name__)
_BATCH = 50_000
_SAFE = re.compile(r"[A-Za-z0-9_.\-]{1,40}")


def _safe(value: str | None) -> str | None:
    value = (value or "").strip()
    return value if _SAFE.fullmatch(value) else None


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "").strip()[:10])
    except ValueError:
        return None


def _store_profiles(pg_dsn: str, profiles: list[tuple]) -> None:
    """マスク済みの台帳をまとめて入れる(COPY で一時表に流し込み、1 回の INSERT で上書き)。"""
    with psycopg.connect(pg_dsn) as conn, conn.cursor() as cur:
        cur.execute("CREATE TEMP TABLE sp_in (sub_token text, circle text, tariff_id text, status text, "
                    "activation_date date, imsi_token text, imei_token text, account_token text, n bigserial) "
                    "ON COMMIT DROP")
        with cur.copy("COPY sp_in (sub_token, circle, tariff_id, status, activation_date, imsi_token, imei_token, "
                      "account_token) FROM STDIN") as cp:
            for r in profiles:
                cp.write_row(r)
        # 同じ加入者が1回のまとまりに2度あれば、後の行が勝つ(1行ずつ入れていた時と同じ)
        cur.execute(
            "INSERT INTO subscriber_profile (sub_token, circle, tariff_id, status, activation_date, "
            "imsi_token, imei_token, account_token, holder_since) "
            "SELECT DISTINCT ON (sub_token) sub_token, circle, tariff_id, status, activation_date, imsi_token, "
            "imei_token, account_token, activation_date::timestamp AT TIME ZONE 'UTC' FROM sp_in ORDER BY sub_token, n DESC "
            "ON CONFLICT (sub_token) DO UPDATE SET circle = EXCLUDED.circle, tariff_id = EXCLUDED.tariff_id, "
            "status = EXCLUDED.status, activation_date = EXCLUDED.activation_date, "
            # 持ち主の始まりは開通日。開通日が変われば、番号が別の人に割り当て直された
            "holder_since = EXCLUDED.holder_since, deactivated_at = NULL, "
            "imsi_token = EXCLUDED.imsi_token, imei_token = EXCLUDED.imei_token, "
            "account_token = EXCLUDED.account_token, updated_at = now()")


def _load_rows(rows: list[tuple[int, dict]], masker: Masker, vault: Vault, pg_dsn: str) -> tuple[int, int]:
    """台帳の行のまとまり(行番号, 行)を隠して入れる。→ (入れた件数, 拒否した件数)。"""
    loaded = rejected = 0
    tokens: list[tuple[str, str, str | None]] = []
    kyc: list[tuple[str, dict]] = []
    profiles: list[tuple] = []
    for line_no, row in rows:
        row.pop("id_doc_no", None)                      # 身分証の番号はここで捨てる
        sub_token = masker.msisdn(row.get("msisdn") or "")
        if sub_token is None:
            rejected += 1
            log.warning("subscribers.csv: row rejected (line %d, reason=bad_msisdn)", line_no)
            continue
        imsi = (row.get("imsi") or "").strip()
        imei = (row.get("imei") or "").strip()
        account = (row.get("account_no") or "").strip()
        imsi_token = masker.imsi(imsi) if imsi else None
        imei_token = masker.imei(imei) if imei else None
        account_token = masker.account(account) if account else None
        tokens.append(("msisdn", row["msisdn"], sub_token))
        if imsi:
            tokens.append(("imsi", imsi, imsi_token))
        if imei:
            tokens.append(("imei", imei, imei_token))
        if account:
            tokens.append(("account", account, account_token))
        kyc.append((sub_token, {"name": (row.get("name") or "").strip(),
                                "address": (row.get("address") or "").strip(), "account_no": account}))
        circle = _safe(row.get("circle")) or sub_token.split("-")[1]
        profiles.append((sub_token, circle, _safe(row.get("tariff_id")), _safe(row.get("status")),
                         _date(row.get("activation_date")), imsi_token, imei_token, account_token))
        loaded += 1
    if tokens:
        vault.register_many(tokens)
        vault.put_kyc_many(kyc)
        _store_profiles(pg_dsn, profiles)
    return loaded, rejected


def _chunks(path: Path):
    with path.open(encoding="utf-8", newline="") as f:
        chunk: list[tuple[int, dict]] = []
        for line_no, row in enumerate(csv.DictReader(f), start=2):
            chunk.append((line_no, row))
            if len(chunk) >= _BATCH:
                yield chunk
                chunk = []
        if chunk:
            yield chunk


# 並列に入れるときの、プロセスごとの道具(プロセスの始めに1回だけ作る)
_worker: dict = {}


def _init_worker(mask_key: bytes, ref_dir: str, vault_dsn: str, vault_key: bytes, pg_dsn: str) -> None:
    _worker["masker"] = Masker.from_files(mask_key, ref_dir)
    _worker["vault"] = Vault(vault_dsn, vault_key, _worker["masker"])
    _worker["pg_dsn"] = pg_dsn


def _load_chunk(rows: list[tuple[int, dict]]) -> tuple[int, int]:
    return _load_rows(rows, _worker["masker"], _worker["vault"], _worker["pg_dsn"])


def load_subscribers(path: Path, masker: Masker, vault: Vault, pg_dsn: str, *, workers: int = 1,
                     worker_args: tuple | None = None) -> dict[str, int]:
    """→ {"loaded": 件数, "rejected": 件数}。拒否した行は中身をログに出さない(行番号だけ)。

    CSV は1つの読み手が読み(住所などに改行があっても壊れないよう、ファイルを途中で切り分けない)、
    5 万行ずつのまとまりにして、隠す・暗号化する・まとめて入れる作業を `workers` 個のプロセスに配る。
    並列にするときは、各プロセスが道具を作り直すための `worker_args`(マスクの鍵、参照表の場所、保管庫の DSN と鍵、
    業務 DB の DSN)を渡す。

    台帳は全件で届く。読み終えたら、今回の台帳に無かった加入者を解約として印を付ける(`deactivated_at`)。
    番号は解約のあと別の人に割り当て直されるので、解約した番号への補償は送らずに人に回すため。
    """
    with psycopg.connect(pg_dsn) as conn:
        started = conn.execute("SELECT now()").fetchone()[0]
    loaded = rejected = 0
    if workers <= 1 or worker_args is None:
        for chunk in _chunks(path):
            n, r = _load_rows(chunk, masker, vault, pg_dsn)
            loaded, rejected = loaded + n, rejected + r
    else:
        import multiprocessing as mp

        with mp.get_context("spawn").Pool(workers, initializer=_init_worker, initargs=worker_args) as pool:
            for n, r in pool.imap_unordered(_load_chunk, _chunks(path)):
                loaded, rejected = loaded + n, rejected + r
                if loaded % 1_000_000 < _BATCH:
                    log.info("subscribers.csv: %d loaded", loaded)
    deactivated = 0
    if loaded:      # 空の台帳で全員を解約にしない
        with psycopg.connect(pg_dsn) as conn:
            deactivated = conn.execute(
                "UPDATE subscriber_profile SET deactivated_at = now() WHERE updated_at < %s AND deactivated_at IS NULL",
                (started,)).rowcount
    return {"loaded": loaded, "rejected": rejected, "deactivated": deactivated}


def name_vocabulary(path: Path) -> set[str]:
    """台帳にある氏名の語(小文字)。苦情の本文に出てくる、本人以外の氏名を消すのに使う。clear zone の中だけで持つ。"""
    words: set[str] = set()
    if not path.exists():
        return words
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            words.update(w.lower() for w in re.findall(r"[^\W\d_]{3,}", row.get("name") or ""))
    return words
