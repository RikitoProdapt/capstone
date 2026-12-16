"""漏れの後片付け: 識別子を漏らした copilot のリリースから戻したあと、その間に残った平文を伏せる(計画 14.4)。

    python -m racopilot.purge --since 2026-12-16T09:00:00Z [--until …] [--values values.txt]           # 見るだけ
    python -m racopilot.purge --since 2026-12-16T09:00:00Z [--until …] [--values values.txt] --apply   # 伏せる

- 伏せる場所: copilot の会話(`copilot_message`。答えの文と、LLM に渡したツールの結果)、会話の要約(`copilot_session.summary`)、
  追跡の付帯情報(`trace_span.attrs`)。期間([since, until))に書かれた行だけ。
- 見つけ方: 出口の検査(`copilot.guard.OutboundGuard`)と同じ形(10桁以上の数字、メール、IP、セル、座標、PAN など)と、
  `--values` で渡した値(漏れた加入者の番号など。保管庫で引いたもの)。当たった所を `[REMOVED]` に置き換える。
- 監査記録(`audit_log`)は伏せない。改ざんの分かる鎖なので書き換えられず、もとから値を入れていない(種類と件数だけ)。
  伏せたことを `leak_purged` として、期間と件数だけを残す(値は残さない)。
- 文書と検索の索引(`document`、Qdrant)は copilot が書かない。そこに平文があれば、取り込みのマスクの不具合なので、
  直したあとに docintake を流し直し、索引を入れ直す(`docs/vulnerability-response.md` の手順)。
- 部品のログ(Docker の json-file)は、この道具では消せない。手順は同じ文書にある。

終わりの値: 0 = 伏せた(--apply)か、伏せるものが無い / 1 = 伏せるものがある(見るだけのとき)。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .copilot.guard import OutboundGuard

ACTOR = "system:purge"

# (場所, 行を選ぶ SQL, 伏せた値を書く SQL)。期間は書いた時刻で切る。SQL は組み立てずに、決まった文で持つ
TARGETS = (
    ("copilot_message",
     ("SELECT message_id AS id, content AS value FROM copilot_message"
      " WHERE created_at >= %(since)s AND created_at < %(until)s"),
     "UPDATE copilot_message SET content = %s WHERE message_id = %s"),
    ("copilot_session.summary",
     ("SELECT s.session_id AS id, s.summary AS value FROM copilot_session s"
      " WHERE EXISTS (SELECT 1 FROM copilot_message m WHERE m.session_id = s.session_id"
      " AND m.created_at >= %(since)s AND m.created_at < %(until)s)"),
     "UPDATE copilot_session SET summary = %s WHERE session_id = %s"),
    ("trace_span",
     ("SELECT span_id AS id, attrs AS value FROM trace_span"
      " WHERE started_at >= %(since)s AND started_at < %(until)s"),
     "UPDATE trace_span SET attrs = %s WHERE span_id = %s"),
)


def _clean(guard: OutboundGuard, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        try:                                    # 要約は JSON を文字列で持つ
            return json.dumps(guard.redact_obj(json.loads(value)), ensure_ascii=False)
        except ValueError:
            return guard.redact(value)
    return guard.redact_obj(value)


def purge(conn: Any, since: datetime, until: datetime, guard: OutboundGuard, apply: bool) -> dict[str, Counter]:
    """場所ごとに、見た行・当たった行の数。apply なら当たった行を伏せ、`leak_purged` を残す。"""
    from . import audit

    counts: dict[str, Counter] = {}
    with conn.cursor(row_factory=dict_row) as cur:
        for where, select, update in TARGETS:
            c = counts.setdefault(where, Counter())
            for row in cur.execute(select, {"since": since, "until": until}).fetchall():
                c["rows"] += 1
                cleaned = _clean(guard, row["value"])
                if cleaned == row["value"]:
                    continue
                c["redacted"] += 1
                if apply:
                    conn.execute(update, (cleaned if isinstance(cleaned, str) else Jsonb(cleaned), row["id"]))
    if apply:
        audit.write(conn, actor=ACTOR, event="leak_purged", outcome="allowed",
                    detail={"since": since.isoformat(), "until": until.isoformat(),
                            "redacted": {w: c["redacted"] for w, c in counts.items()}})
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True, type=datetime.fromisoformat, help="漏らしたリリースを載せた時刻(ISO 8601)")
    ap.add_argument("--until", type=datetime.fromisoformat, default=None, help="戻した時刻(既定: いま)")
    ap.add_argument("--values", type=Path, default=None, help="漏れた値(1行に1つ)。出口の検査の形に当たらないものも伏せる")
    ap.add_argument("--apply", action="store_true", help="伏せる(無ければ見るだけ)")
    a = ap.parse_args(argv)

    import psycopg

    from .config import Settings

    until = a.until or datetime.now(a.since.tzinfo)
    values = [v.strip() for v in a.values.read_text(encoding="utf-8").splitlines() if v.strip()] if a.values else []
    guard = OutboundGuard(values)
    with psycopg.connect(Settings.from_env().pg_dsn) as conn:
        counts = purge(conn, a.since, until, guard, a.apply)
    found = sum(c["redacted"] for c in counts.values())
    for where, c in counts.items():
        print(f"{where:26} 見た行 {c['rows']:6}  {'伏せた' if a.apply else '伏せる'}行 {c['redacted']:6}")
    if not a.apply and found:
        print("--apply を付けて流すと伏せる")
    return 1 if found and not a.apply else 0


if __name__ == "__main__":
    sys.exit(main())
