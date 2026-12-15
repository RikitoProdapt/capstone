"""インシデントを、過去のインシデントとして検索できる文書(`document`、kind = incident)にする。

課題文: 「料金表・過去のインシデント・苦情を、語と意味の両方で、プラン・地域・日付で絞って探せる」。

- 書くのは、インシデントの姿が変わったとき: 検知がまとめ直した直後(`racopilot.detector.on_alarms_changed`)と、
  分析担当が原因を確定・取り消し・閉じたとき、是正が済んで対処済みになったとき。同じトランザクションの中で書く。
- 中身は、題・状態・場所(signature)・原因の順位と根拠・確定した原因・影響。どれも検知が作ったマスク済みの値で、
  加入者の平文は入らない。不正調査のメモ(`restricted_notes`)は入れない(別の文書 `fraud:<id>`、restricted)。
- アラームが消えたインシデント(cleared)は、題と影響が「開いているアラームなし」に書き換わるので、消える前の姿
  (`last_open`)で書く。まとめられたインシデント(merged)は、まとめ先と同じものなので文書を消す。
- 意味の検索への投入は、ほかの文書と同じ(`indexed_at` を空にしておけば、次の検索か `reindex` で入る)。
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import psycopg
from psycopg.rows import dict_row

DOC_PREFIX = "incident:"
TOP_CAUSES = 3


def doc_id(incident_id: str) -> str:
    return DOC_PREFIX + incident_id


def _text(item: Any) -> str:
    """根拠1つの文。検知は {kind, strength, text, …} で書く。文字列だけのものも受ける。"""
    return str(item.get("text") or "") if isinstance(item, dict) else str(item or "")


def _money(value: Any) -> str:
    return f"Rs {float(value or 0):,.2f}"


def render(row: dict[str, Any]) -> tuple[str, str]:
    """(題, 本文)。本文は語の検索と意味の検索の両方に効くよう、文で書く。"""
    snapshot = row.get("last_open") if row["status"] == "cleared" and row.get("last_open") else row
    title = str(snapshot.get("title") or row["title"])
    place = ", ".join(f"{p.get('column')}={p.get('value')}" for p in row.get("signature") or [])
    lines = [f"Incident {row['incident_id']} ({row['status']}). Where: {place or 'unknown'}.",
             f"Opened {row['opened_at']:%Y-%m-%d %H:%M} UTC."]
    if row.get("confirmed_cause"):
        lines.append(f"Confirmed cause: {row['confirmed_cause']}.")
    causes = [c for c in snapshot.get("causes") or [] if float(c.get("score") or 0) > 0][:TOP_CAUSES]
    for rank, c in enumerate(causes, 1):
        evidence = "; ".join(_text(e) for e in c.get("evidence") or [] if _text(e))
        lines.append(f"Cause {rank}: {c.get('cause')} (score {float(c.get('score') or 0):.2f}). {evidence}".rstrip())
    impact = snapshot.get("impact") or {}
    if impact:
        lines.append(f"Impact: {int(impact.get('subscribers') or 0)} subscribers, over-charged "
                     f"{_money(impact.get('amount_over'))}, under-charged {_money(impact.get('amount_under'))}"
                     + (" (estimated)." if impact.get("estimated") else "."))
    if row.get("close_resolution"):
        lines.append(f"Closed: {row['close_resolution']}.")
    return title[:200], "\n".join(lines)


def sync(conn: psycopg.Connection, incident_ids: Iterable[str]) -> int:
    """インシデントの文書を書き直す(まとめられたものは消す)。書いた・消した件数を返す。"""
    ids = sorted(set(incident_ids))
    if not ids:
        return 0
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT incident_id, status, signature, title, opened_at, causes, impact, confirmed_cause, "
                    "close_resolution, last_open FROM incident WHERE incident_id = ANY(%s)", (ids,))
        rows = cur.fetchall()
    done = 0
    for row in rows:
        if row["status"] == "merged":
            conn.execute("DELETE FROM document WHERE doc_id = %s", (doc_id(row["incident_id"]),))
            done += 1
            continue
        title, body = render(row)
        sig = {p.get("column"): p.get("value") for p in row.get("signature") or []}
        conn.execute(
            """INSERT INTO document (doc_id, kind, title, body, plan, circle, doc_date, source_ref, restricted)
               VALUES (%s, 'incident', %s, %s, %s, %s, %s, %s, false)
               ON CONFLICT (doc_id) DO UPDATE SET title = EXCLUDED.title, body = EXCLUDED.body, plan = EXCLUDED.plan,
                   circle = EXCLUDED.circle, doc_date = EXCLUDED.doc_date, indexed_at = NULL
               WHERE document.title IS DISTINCT FROM EXCLUDED.title OR document.body IS DISTINCT FROM EXCLUDED.body
                  OR document.plan IS DISTINCT FROM EXCLUDED.plan OR document.circle IS DISTINCT FROM EXCLUDED.circle""",
            (doc_id(row["incident_id"]), title, body, sig.get("tariff_id"), sig.get("circle"),
             row["opened_at"].date(), f"incident {row['incident_id']}"))
        done += 1
    return done
