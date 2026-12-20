"""審査前の見回り: 3つの出口(LLM への入力と出力、埋め込みとベクトルの索引、ログ・追跡・エラー)に平文が無いことを確かめる。

    python -m racopilot.sweep --seeded data/generated/seeded_sensitive.json [--logs compose.log] [--out DIR]

compose の環境では `ci/leak_sweep.sh` が、全部の部品のログを集めて API のコンテナの中でこれを流す(業務の DB と Qdrant に届く場所)。

判定は2段:
- **漏れ**: データに仕込んだ既知の平文の値(`seeded_sensitive.json`。電話番号、IMSI、IMEI、口座、氏名、住所、身分証、メール、セル、
  座標、IP、ホスト名、秘密)が、そのまま出ている。1件でもあれば終わりの値 1。
- **要確認**: 出口の検査(`copilot.guard.OutboundGuard`)と同じ形の検出。部品のログには、Docker の中の IP のように加入者と
  関係ない値も出るので、件数と見本を出して人が判断する。

見る場所:
- llm: copilot の会話(`copilot_message`。LLM に渡したツールの結果を含む)と、会話の要約(`copilot_session.summary`)
- index: 埋め込む文書(`document` の題と本文)と、Qdrant の点の付帯情報
- logs: 監査の記録(`audit_log`)、追跡(`trace_span`)、渡されたログ(`--logs`。部品ごとの行の頭 `name | ` で部品を分ける)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOKEN = re.compile(r"[A-Za-z0-9@+_.:/-]+")
_NUMBERISH = re.compile(r"\+?\(?[0-9][0-9 ().-]{8,}[0-9]")
# 単語1つでは平文と言えない値(よくある名前の1語)は、空白を含む形でだけ探す
MULTI_ONLY = {"names", "addresses"}


@dataclass
class Seeded:
    single: dict[str, str] = field(default_factory=dict)              # 値(小文字) -> 種類
    multi: dict[str, list[tuple[str, str]]] = field(default_factory=dict)   # 最初の語 -> [(値, 種類)]

    @staticmethod
    def load(path: Path) -> Seeded:
        out = Seeded()
        for kind, values in json.loads(path.read_text(encoding="utf-8")).items():
            if not isinstance(values, list):
                continue
            for raw in values:
                value = str(raw).strip().lower()
                if not value:
                    continue
                if kind == "cell_coordinates":
                    for part in value.split(","):
                        out.single[part.strip()] = kind
                elif re.search(r"[\s,]", value):
                    first = TOKEN.match(value)
                    if first:
                        out.multi.setdefault(first.group(0), []).append((value, kind))
                elif kind not in MULTI_ONLY:
                    out.single[value] = kind
        return out

    def find(self, text: str) -> Iterator[tuple[str, str]]:
        """(種類, 値) を返す。値は見本として出すので、呼ぶ側で伏せる。"""
        low = text.lower()
        for m in TOKEN.finditer(low):
            token = m.group(0).strip(".:/-")
            kind = self.single.get(token)
            if kind is None and token.startswith("+91"):
                kind = self.single.get(token[3:])
            elif kind is None and len(token) == 12 and token.startswith("91"):
                kind = self.single.get(token[2:])
            if kind is not None:
                yield kind, token
            for value, mkind in self.multi.get(m.group(0), ()):
                if low.startswith(value, m.start()):
                    yield mkind, value
        # 区切りや国番号・0 を付けて書いた番号(+91-98200-12345、098200 12345、98200.12345)
        for m in _NUMBERISH.finditer(low):
            digits = re.sub(r"[^0-9]", "", m.group(0))
            for cand in {digits, digits[-10:] if len(digits) in (11, 12) else digits}:
                kind = self.single.get(cand)
                if kind is not None and cand != m.group(0):
                    yield kind, cand
                    break


@dataclass
class Report:
    leaks: Counter = field(default_factory=Counter)        # (出口, 場所, 種類) -> 件数
    review: Counter = field(default_factory=Counter)       # (出口, 場所, 規則) -> 件数
    samples: dict[tuple, str] = field(default_factory=dict)
    scanned: Counter = field(default_factory=Counter)      # 出口 -> 見た文の数

    def as_dict(self) -> dict[str, Any]:
        def rows(c: Counter) -> list[dict[str, Any]]:
            return [{"sink": s, "where": w, "what": k, "count": n, "sample": self.samples.get((s, w, k), "")}
                    for (s, w, k), n in sorted(c.items())]
        return {"scanned": dict(self.scanned), "leaks": rows(self.leaks), "review": rows(self.review),
                "passed": not self.leaks}


def _mask(value: str) -> str:
    """見本は伏せて出す(見回りの結果そのものが平文の出口にならないように)。"""
    return value[:2] + "…" + value[-2:] if len(value) > 6 else "…"


def scan(report: Report, seeded: Seeded, guard: Any, sink: str, where: str, texts: Iterable[str]) -> None:
    from .copilot.guard import strings_of
    for row in texts:
        if not row:
            continue
        report.scanned[sink] += 1
        # 行の JSON を1本の文字列のまま見ると、\n の直後の値などを見逃す。文字列の値ごとに(書き方を戻した形でも)見る。
        # 1行の中で同じものは1回と数える
        leaks: dict[str, str] = {}
        review: Counter = Counter()
        for text in dict.fromkeys(strings_of(row)):
            for kind, value in seeded.find(text):
                leaks.setdefault(kind, value)
            for hit in guard.scan(text):
                review[hit.kind] = max(review[hit.kind], hit.count)
        for kind, value in leaks.items():
            report.leaks[(sink, where, kind)] += 1
            report.samples.setdefault((sink, where, kind), _mask(value))
        for kind, n in review.items():
            report.review[(sink, where, kind)] += n
            report.samples.setdefault((sink, where, kind), "")


def _rows(conn: Any, sql: str) -> Iterator[str]:
    with conn.cursor() as cur:
        cur.execute(sql)
        for (value,) in cur:
            yield value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _qdrant_payloads(url: str) -> Iterator[str]:
    from .search.index import open_qdrant

    client = open_qdrant(url)
    if not client.collection_exists("ra_documents"):
        return
    offset = None
    while True:
        points, offset = client.scroll("ra_documents", limit=1000, offset=offset, with_payload=True, with_vectors=False)
        for p in points:
            yield json.dumps(p.payload, ensure_ascii=False)
        if offset is None:
            break


def _log_lines(path: Path) -> dict[str, list[str]]:
    by_component: dict[str, list[str]] = defaultdict(list)
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        name, sep, rest = line.partition(" | ")
        by_component[name.strip() if sep else "?"].append(rest if sep else line)
    return by_component


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeded", type=Path, required=True, help="仕込んだ平文の値(seeded_sensitive.json)")
    ap.add_argument("--logs", type=Path, default=None, help="部品のログ(docker compose logs --no-color の出力)")
    ap.add_argument("--out", type=Path, default=None, help="結果の JSON を書く場所")
    a = ap.parse_args(argv)

    import psycopg

    from .config import Settings
    from .copilot.guard import OutboundGuard

    settings = Settings.from_env()
    seeded, guard, report = Seeded.load(a.seeded), OutboundGuard(), Report()
    with psycopg.connect(settings.pg_dsn) as conn:
        scan(report, seeded, guard, "llm", "copilot_message", _rows(conn, "SELECT content FROM copilot_message"))
        scan(report, seeded, guard, "llm", "copilot_session.summary", _rows(conn, "SELECT summary FROM copilot_session"))
        scan(report, seeded, guard, "index", "document", _rows(conn, "SELECT title || ' ' || body FROM document"))
        scan(report, seeded, guard, "logs", "audit_log", _rows(conn, "SELECT to_jsonb(a) FROM audit_log a"))
        scan(report, seeded, guard, "logs", "trace_span", _rows(conn, "SELECT to_jsonb(t) FROM trace_span t"))
        # dispute-triage-agent の応答(判定の理由)と、冪等キーに残した応答(copilot の答えを含む)
        scan(report, seeded, guard, "llm", "complaint_link.related_reason",
             _rows(conn, "SELECT related_reason FROM complaint_link WHERE related_reason IS NOT NULL"))
        scan(report, seeded, guard, "llm", "idempotency_key.response",
             _rows(conn, "SELECT response FROM idempotency_key WHERE response IS NOT NULL"))
    if settings.qdrant_url:
        scan(report, seeded, guard, "index", "qdrant payload", _qdrant_payloads(settings.qdrant_url))
    if a.logs:
        for component, lines in sorted(_log_lines(a.logs).items()):
            scan(report, seeded, guard, "logs", f"log: {component}", lines)

    out = report.as_dict()
    if a.out:
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "sweep.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("見た文の数:", out["scanned"])
    print("漏れ(仕込んだ平文がそのまま出ている):", "なし" if out["passed"] else "")
    for r in out["leaks"]:
        print(f"  {r['sink']:6} {r['where']:32} {r['what']:28} {r['count']:6}  例 {r['sample']}")
    print("要確認(出口の検査と同じ形の検出。加入者と関係ない値もある):")
    for r in out["review"]:
        print(f"  {r['sink']:6} {r['where']:32} {r['what']:28} {r['count']:6}")
    return 0 if out["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
