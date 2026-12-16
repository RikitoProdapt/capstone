"""漏れの後片付け(racopilot.purge)。識別子を漏らしたリリースの間に、copilot の会話と追跡に残った平文を伏せる。"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone

import psycopg
from api_support import MSISDN_7A, S7A, env, make_env  # noqa: F401
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from racopilot.copilot.guard import OutboundGuard
from racopilot.purge import purge

T = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)


def _seed(env):
    with psycopg.connect(env.pg_dsn) as conn:
        for sid, at in (("00000000-0000-0000-0000-000000000001", T + timedelta(minutes=5)),
                        ("00000000-0000-0000-0000-000000000002", T - timedelta(hours=1))):
            conn.execute("INSERT INTO copilot_session (session_id, user_id, scope_type, scope_id, summary)"
                         " VALUES (%s, 'care07', 'subscriber', %s, %s)",
                         (sid, S7A, json.dumps({"upto": 1, "text": f"User: call me on {MSISDN_7A}"})))
            conn.execute("INSERT INTO copilot_message (session_id, role, content, created_at) VALUES (%s, %s, %s, %s)",
                         (sid, "assistant", Jsonb({"text": f"The subscriber {MSISDN_7A} ({S7A}) was charged Rs 30.",
                                                   "citations": [{"id": "finding:F-7A-1"}]}), at))
        conn.execute("INSERT INTO trace_span (trace_id, name, started_at, attrs) VALUES ('t1', 'copilot.turn', %s, %s)",
                     (T + timedelta(minutes=5), Jsonb({"note": f"msisdn {MSISDN_7A}"})))


def _run(env, apply):
    with psycopg.connect(env.pg_dsn) as conn:
        return purge(conn, T, T + timedelta(hours=1), OutboundGuard(), apply)


def test_purge_shows_first_then_redacts_only_inside_the_window(env):
    _seed(env)
    found = _run(env, apply=False)
    assert {w: c["redacted"] for w, c in found.items()} == {
        "copilot_message": 1, "copilot_session.summary": 1, "trace_span": 1}
    assert MSISDN_7A in json.dumps(env.sql("SELECT content FROM copilot_message"))     # 見るだけでは変えない

    _run(env, apply=True)
    rows = {r["created_at"] > T: r["content"]["text"] for r in env.sql("SELECT content, created_at FROM copilot_message")}
    assert MSISDN_7A not in rows[True] and "[REMOVED]" in rows[True] and S7A in rows[True]   # トークンは残す
    assert MSISDN_7A in rows[False]                                                       # 期間の外は触らない
    summaries = {str(r["session_id"]): r["summary"] for r in env.sql("SELECT session_id, summary FROM copilot_session")}
    assert MSISDN_7A not in summaries["00000000-0000-0000-0000-000000000001"]
    assert json.loads(summaries["00000000-0000-0000-0000-000000000001"])["upto"] == 1         # 形は崩さない
    assert MSISDN_7A not in json.dumps(env.sql("SELECT attrs FROM trace_span"))
    # 伏せたことは、値を含めずに監査に残る
    with psycopg.connect(env.pg_dsn, row_factory=dict_row) as conn:
        [row] = conn.execute("SELECT detail FROM audit_log WHERE event = 'leak_purged'").fetchall()
    assert row["detail"]["redacted"] == {"copilot_message": 1, "copilot_session.summary": 1, "trace_span": 1}
    assert MSISDN_7A not in json.dumps(row["detail"])
    # もう一度流しても、伏せるものは無い
    assert all(c["redacted"] == 0 for c in _run(env, apply=False).values())


def test_purge_also_redacts_values_that_do_not_look_like_identifiers(env):
    _seed(env)
    with psycopg.connect(env.pg_dsn) as conn:
        conn.execute("UPDATE copilot_message SET content = %s WHERE created_at > %s",
                     (Jsonb({"text": "The customer Ramesh Kumar asked about the bill."}), T))
    with psycopg.connect(env.pg_dsn) as conn:
        assert purge(conn, T, T + timedelta(hours=1), OutboundGuard(), apply=False)["copilot_message"]["redacted"] == 0
        purge(conn, T, T + timedelta(hours=1), OutboundGuard(["Ramesh Kumar"]), apply=True)
    assert "Ramesh" not in json.dumps(env.sql("SELECT content FROM copilot_message WHERE created_at > %s", (T,)))
