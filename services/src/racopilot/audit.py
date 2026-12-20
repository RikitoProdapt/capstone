"""監査記録。追記だけ。前の行のハッシュを各行に持たせ、途中の行を変えたり抜いたりすると分かるようにする。

- `detail` に入れてよいのはマスク済みの値だけ。念のため、書く前に平文の形をしたものを [REMOVED] に置き換える。
- 行のハッシュ = SHA-256(前の行のハッシュ + 行の中身を決まった形の JSON にしたもの)。
- 書き込みは勧告ロックで1本に並べる(前の行のハッシュを読んでから書くまでの間に、他の書き込みが入らないように)。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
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
    "adjustment_batch_executed", "adjustment_retry_requested", "reversal_approved", "reversal_rejected",
)
# 鎖の外に置く控え。この行数ごとに、先頭(いちばん新しい行)の seq とハッシュをアプリのログに出す。
# 鎖だけでは、末尾の行をまとめて消されても気づけない。ログ(別のストアに集める)に残った控えと
# `verify_chain(anchor_seq, anchor_hash)` を突き合わせると分かる。控えの間隔より新しい分の末尾の削除は分からない。
ANCHOR_EVERY = max(1, int(os.environ.get("AUDIT_ANCHOR_EVERY", "50")))
anchor_log = logging.getLogger("racopilot.audit.anchor")
anchor_log.setLevel(logging.INFO)      # LOG_LEVEL を上げても、控えは出す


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


# このシステムが作る ID の形。形を細かく決めてある(数字を埋めて番号を運べないように)
_KNOWN_ID = re.compile(
    r"[0-9]{2}XX-CIRCLE[0-9]{2}-SUB_[A-Z2-7]{12}"                          # 加入者のトークン
    r"|(?:IMSI|IMEI|ACC|CELL|NE)_[A-Z2-7]{12}|NET_[A-Z2-7]{8}\.[A-Z2-7]{4}"  # ほかのトークン
    r"|INC-20[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])-[0-9A-F]{8}")  # インシデント(日付-ハッシュの頭)
# 乱数で作る ID。UUID(是正、会話)は、数字が10桁以上続く組が無ければそのまま通す(組をまたいで分けた番号は、
# 本物の UUID と見分けられないので通る。1つの組に収まる番号は伏せる)。足跡の ID(32桁の16進)は下の規則
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_TRACE_ID = re.compile(r"[0-9a-f]{32}")


def _identifier(value: str | None, chosen_by_user: bool = True) -> str | None:
    """actor と object_id に書く値。利用者が打った文字列がそのまま来るので、自由文の検査より厳しく見る。

    形を細かく決めた ID ならそのまま。足跡の ID は、このシステムが作ったもの(`chosen_by_user=False`: 許された
    操作の対象)ならそのまま、利用者が打ったかもしれないもの(拒否・失敗の記録)なら数字が10個以上で伏せる。
    それ以外は、区切りや文字を問わず数字が合わせて10個以上あるか、検査に当たれば、値ごと `[REMOVED]` にする。"""
    if value is None or _KNOWN_ID.fullmatch(value):
        return value
    digits = sum(c.isdigit() for c in value)
    if _UUID.fullmatch(value):
        return "[REMOVED]" if re.search(r"[0-9]{10,}", value) else value
    if _TRACE_ID.fullmatch(value):
        return value if not chosen_by_user or digits < 10 else "[REMOVED]"
    if DEFAULT_GUARD.scan(value) or digits >= 10:
        return "[REMOVED]"
    return value


# 監査の detail のうち、利用者が書いた文の項目。語ごとに、識別子と同じ規則で番号らしい語を伏せる
_FREE_TEXT_KEYS = frozenset({"reason", "comment", "note", "cause", "confirmed", "previous", "text", "resolution"})
_STAMP = re.compile(r"(?:19|20)[0-9]{2}-[0-9]{2}-[0-9]{2}(?:[T ][0-9:.]+Z?)?|[0-9]{2}:[0-9]{2}(?::[0-9]{2})?")


def _free_text(text: str) -> str:
    def word(m: re.Match[str]) -> str:
        w = m.group(0)
        bare = _STAMP.sub("", w)            # 日付と時刻は数えない
        return w if _KNOWN_ID.fullmatch(w) or sum(c.isdigit() for c in bare) < 10 else "[REMOVED]"
    return re.sub(r"\S+", word, text)


def _clean_detail(obj: Any, key: str | None = None) -> Any:
    if isinstance(obj, str):
        return _free_text(obj) if key in _FREE_TEXT_KEYS else obj
    if isinstance(obj, dict):
        return {k: _clean_detail(v, k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_detail(v, key) for v in obj]
    return obj


def write(conn, *, actor: str, event: str, outcome: str, roles: Iterable[str] = (),
          object_type: str | None = None, object_id: str | None = None,
          detail: dict[str, Any] | None = None, trace_id: str | None = None) -> int:
    """1行足す。呼んだ側のトランザクションの中で書く(状態の変更と監査記録が一緒に確定する)。"""
    if outcome not in ("allowed", "denied", "error"):
        raise ValueError("outcome は allowed / denied / error")
    if trace_id is None:
        from racopilot import tracing
        trace_id = tracing.current_trace_id()
    clean = _clean_detail(DEFAULT_GUARD.redact_obj(_jsonable(detail or {})))
    # 利用者が打った値(ログインの ID、unmask や経路に渡した ID)もここに入る。番号らしければ丸ごと伏せてから書く
    actor = _identifier(actor) or "[REMOVED]"
    object_id = _identifier(object_id, chosen_by_user=outcome != "allowed")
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
    seq = row["seq"] if isinstance(row, dict) else row[0]
    if seq % ANCHOR_EVERY == 0:
        anchor_log.info("audit anchor seq=%d row_hash=%s", seq, row_hash)
    return seq


def write_now(pool, **kwargs: Any) -> int:
    """別の接続ですぐ確定する。拒否の記録に使う(本体の処理が取り消されても残るように)。"""
    with pool.connection() as conn:
        return write(conn, **kwargs)


def verify_chain(conn, anchor_seq: int | None = None, anchor_hash: str | None = None) -> dict[str, Any]:
    """先頭から順にハッシュを計算し直す。合わない最初の行の seq を返す。

    `anchor_seq` と `anchor_hash`(前にログに出した控え)を渡すと、その行がいまも同じハッシュで残っているかも見る
    (`anchor_ok`)。末尾の行を消された場合は、控えの行が無くなるので False になる。
    """
    prev = GENESIS_HASH
    count = 0
    last_seq = None
    anchor_ok: bool | None = None if anchor_seq is None else False
    cur = conn.execute("""SELECT seq, at, actor, actor_roles, event, outcome, object_type, object_id, detail,
                                 trace_id, prev_hash, row_hash FROM audit_log ORDER BY seq""")
    for r in cur:
        count += 1
        expected = _hash(prev, _canonical(r["at"], r["actor"], list(r["actor_roles"]), r["event"],
                                          r["outcome"], r["object_type"], r["object_id"], r["detail"],
                                          r["trace_id"]))
        if r["prev_hash"] != prev or r["row_hash"] != expected:
            return {"ok": False, "rows": count, "broken_at_seq": r["seq"], "head_seq": None, "head_hash": None,
                    "anchor_ok": False if anchor_seq is not None else None}
        prev, last_seq = r["row_hash"], r["seq"]
        if anchor_seq is not None and r["seq"] == anchor_seq:
            anchor_ok = r["row_hash"] == anchor_hash
    return {"ok": True, "rows": count, "broken_at_seq": None, "head_seq": last_seq, "head_hash": prev,
            "anchor_ok": anchor_ok}
