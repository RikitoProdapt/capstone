"""監査記録。追記だけ。前の行のハッシュを各行に持たせ、途中の行を変えたり抜いたりすると分かるようにする。

- `detail` に入れてよいのはマスク済みの値だけ。念のため、書く前に平文の形をしたものを [REMOVED] に置き換える。
- 行のハッシュ = SHA-256(前の行のハッシュ + 行の中身を決まった形の JSON にしたもの)。
- 書き込みは勧告ロックで1本に並べる(前の行のハッシュを読んでから書くまでの間に、他の書き込みが入らないように)。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Iterable

from psycopg.types.json import Jsonb

from racopilot.copilot.guard import DEFAULT_GUARD

GENESIS_HASH = "0" * 64
_LOCK_KEY = 727002

EVENTS = (
    "login", "logout", "access_denied", "unmask", "adjustment_proposed", "approval_granted",
    "approval_rejected", "adjustment_executed", "adjustment_reconciled", "adjustment_reversed",
    "adjustment_execution_failed", "reversal_requested", "leakage_blocked", "injection_blocked",
    "role_granted", "role_revoked", "session_revoked", "incident_confirmed", "audit_viewed",
)


def _canonical(at: datetime, actor: str, roles: list[str], event: str, outcome: str,
               object_type: str | None, object_id: str | None, detail: Any, trace_id: str | None) -> str:
    body = {
        "at": at.astimezone(timezone.utc).isoformat(timespec="microseconds"),
        "actor": actor, "actor_roles": sorted(roles), "event": event, "outcome": outcome,
        "object_type": object_type, "object_id": object_id, "detail": detail, "trace_id": trace_id,
    }
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hash(prev_hash: str, canonical: str) -> str:
    return hashlib.sha256((prev_hash + "\n" + canonical).encode("utf-8")).hexdigest()


def _jsonable(value: Any) -> Any:
    """jsonb に入れて読み戻しても同じ形になる値にそろえる(Decimal や日時は文字列)。"""
    return json.loads(json.dumps(value, default=str, ensure_ascii=False))


def write(conn, *, actor: str, event: str, outcome: str, roles: Iterable[str] = (),
          object_type: str | None = None, object_id: str | None = None,
          detail: dict[str, Any] | None = None, trace_id: str | None = None) -> int:
    """1行足す。呼んだ側のトランザクションの中で書く(状態の変更と監査記録が一緒に確定する)。"""
    if outcome not in ("allowed", "denied", "error"):
        raise ValueError("outcome は allowed / denied / error")
    if trace_id is None:
        from racopilot import tracing
        trace_id = tracing.current_trace_id()
    clean = DEFAULT_GUARD.redact_obj(_jsonable(detail or {}))
    role_list = sorted(set(roles))
    at = datetime.now(timezone.utc)
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
    last = conn.execute("SELECT row_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    prev_hash = (last["row_hash"] if isinstance(last, dict) else last[0]) if last else GENESIS_HASH
    row_hash = _hash(prev_hash, _canonical(at, actor, role_list, event, outcome, object_type, object_id,
                                           clean, trace_id))
    row = conn.execute(
        """INSERT INTO audit_log (at, actor, actor_roles, event, outcome, object_type, object_id, detail,
                                  trace_id, prev_hash, row_hash)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING seq""",
        (at, actor, role_list, event, outcome, object_type, object_id, Jsonb(clean), trace_id,
         prev_hash, row_hash)).fetchone()
    return row["seq"] if isinstance(row, dict) else row[0]


def write_now(pool, **kwargs: Any) -> int:
    """別の接続ですぐ確定する。拒否の記録に使う(本体の処理が取り消されても残るように)。"""
    with pool.connection() as conn:
        return write(conn, **kwargs)


def verify_chain(conn) -> dict[str, Any]:
    """先頭から順にハッシュを計算し直す。合わない最初の行の seq を返す。"""
    prev = GENESIS_HASH
    count = 0
    cur = conn.execute("""SELECT seq, at, actor, actor_roles, event, outcome, object_type, object_id, detail,
                                 trace_id, prev_hash, row_hash FROM audit_log ORDER BY seq""")
    for r in cur:
        count += 1
        expected = _hash(prev, _canonical(r["at"], r["actor"], list(r["actor_roles"]), r["event"],
                                          r["outcome"], r["object_type"], r["object_id"], r["detail"],
                                          r["trace_id"]))
        if r["prev_hash"] != prev or r["row_hash"] != expected:
            return {"ok": False, "rows": count, "broken_at_seq": r["seq"]}
        prev = r["row_hash"]
    return {"ok": True, "rows": count, "broken_at_seq": None, "head_hash": prev}
