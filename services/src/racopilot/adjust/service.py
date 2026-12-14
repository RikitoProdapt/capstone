"""是正の提案、承認、却下、取り消しの依頼。状態の移り変わりはここだけが決める。

    proposed → approved | rejected
    approved → executed → reconciled → reversed

- 提案した本人は承認できない。
- 一括の補償と料金の巻き戻しは、approver_ops と approver_finance の2人(別の人)が要る。
- 役割ごとの上限は approval_limit の表から読む。行が無い組み合わせはできない。
- すべての段階を監査記録に書く。拒否(Denied)は API の側が別の接続で監査記録に書く。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from psycopg.types.json import Jsonb

from racopilot import audit, tracing
from racopilot.adjust.scopes import incident_scopes
from racopilot.auth.policy import SUB_TOKEN_RE, Denied, Principal, enforce, enforce_subscriber

TRANSITIONS: dict[str, frozenset[str]] = {
    "proposed": frozenset({"approved", "rejected"}),
    "approved": frozenset({"executed"}),
    "rejected": frozenset(),
    "executed": frozenset({"reconciled"}),
    "reconciled": frozenset({"reversed"}),
    "reversed": frozenset(),
}
APPROVER_ROLES = ("approver_ops", "approver_finance")
BATCH_SIZE = 500
MAX_BULK_SUBSCRIBERS = 200_000
NOTIFY_CHANNEL = "adjustment_work"
_CENT = Decimal("0.01")


class WorkflowError(Exception):
    """流れの上でできないこと(状態が違う、対象が無いなど)。権限の拒否は Denied。"""

    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass(frozen=True)
class Proposal:
    kind: str                       # credit | tariff_rollback | settlement_hold
    scope: str                      # single | bulk
    reason: str
    rollback_plan: str
    evidence: list[dict[str, Any]]
    sub_token: str | None = None
    incident_id: str | None = None
    amount: Decimal | None = None   # 1加入者あたり
    amount_mode: str = "fixed"      # fixed | overcharged(取りすぎた額をそのまま返す)
    tariff_id: str | None = None
    to_version: str | None = None
    partner_id: str | None = None
    usage_date: date | None = None


def required_roles(kind: str, scope: str) -> tuple[str, ...]:
    """そろえる必要のある承認の役割。空なら、承認の役割のどれか1人でよい。"""
    if kind == "tariff_rollback" or (kind == "credit" and scope == "bulk"):
        return APPROVER_ROLES
    return ()


def _money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _limit_roles(conn, principal: Principal, action: str, kind: str, scope: str,
                 per_subscriber: Decimal, total: Decimal) -> tuple[list[str], bool]:
    """(上限の中に収まる役割, 行はあるが上限を超えた役割があるか)"""
    rows = conn.execute(
        """SELECT role, max_per_subscriber, max_total FROM approval_limit
           WHERE action=%s AND kind=%s AND scope=%s AND role = ANY(%s) ORDER BY role""",
        (action, kind, scope, sorted(principal.roles))).fetchall()
    ok, over = [], False
    for r in rows:
        if ((r["max_per_subscriber"] is None or per_subscriber <= r["max_per_subscriber"])
                and (r["max_total"] is None or total <= r["max_total"])):
            ok.append(r["role"])
        else:
            over = True
    return ok, over


def _check_limit(conn, principal: Principal, action: str, row_or_kind: Any, scope: str,
                 per_subscriber: Decimal, total: Decimal, object_id: str | None = None) -> list[str]:
    permission = f"adjustment.{action}"
    ok, over = _limit_roles(conn, principal, action, row_or_kind, scope, per_subscriber, total)
    if not ok:
        raise Denied(permission, "limit_exceeded" if over else "no_limit_for_role", "adjustment", object_id,
                     {"kind": row_or_kind, "scope": scope})
    return ok


def _max_item_amount(conn, adjustment_id: str) -> Decimal:
    row = conn.execute("SELECT COALESCE(max(amount),0) AS m FROM adjustment_item WHERE adjustment_id=%s",
                       (adjustment_id,)).fetchone()
    return Decimal(row["m"])


# --- 提案 ---

def propose(conn, principal: Principal, p: Proposal, analytics) -> dict[str, Any]:
    enforce(principal, "adjustment.propose")
    items: list[tuple[str, Decimal]] = []
    params: dict[str, Any] = {}
    evidence = list(p.evidence)

    if p.kind == "credit" and p.scope == "single":
        if not p.sub_token or not SUB_TOKEN_RE.match(p.sub_token) or p.amount is None:
            raise WorkflowError("invalid_proposal", "単発の補償には sub_token と amount が要る", 422)
        stored = analytics.subscriber_circle(p.sub_token)
        enforce_subscriber(principal, "adjustment.propose", p.sub_token, stored)
        if stored is None:
            raise WorkflowError("unknown_subscriber", "この加入者の記録が無い", 404)
        items = [(p.sub_token, _money(p.amount))]
    elif p.kind == "credit" and p.scope == "bulk":
        if not p.incident_id:
            raise WorkflowError("invalid_proposal", "一括の補償には incident_id が要る", 422)
        if p.amount_mode == "fixed" and p.amount is None:
            raise WorkflowError("invalid_proposal", "amount_mode=fixed には amount が要る", 422)
        _require_incident(conn, p.incident_id)
        affected = analytics.affected_subscribers(incident_scopes(conn, p.incident_id))
        for row in affected:
            over = _money(row.get("amount_over") or 0)
            if over <= 0:
                continue        # 補償するのは取りすぎた加入者だけ
            items.append((row["sub_token"], _money(p.amount) if p.amount_mode == "fixed" else over))
        if not items:
            raise WorkflowError("no_affected_subscribers", "取りすぎの加入者が見つからない", 422)
        if len(items) > MAX_BULK_SUBSCRIBERS:
            raise WorkflowError("too_many_subscribers", "1回の提案で扱える人数を超えている", 422)
        params["amount_mode"] = p.amount_mode
        if not any(e.get("type") == "incident" and e.get("ref") == p.incident_id for e in evidence):
            evidence.append({"type": "incident", "ref": p.incident_id, "note": "影響を受けた加入者の出どころ"})
    elif p.kind == "tariff_rollback" and p.scope == "bulk":
        if not p.tariff_id or not p.to_version:
            raise WorkflowError("invalid_proposal", "料金の巻き戻しには tariff_id と to_version が要る", 422)
        known = conn.execute(
            """SELECT 1 FROM tariff WHERE tariff_id=%(t)s UNION ALL
               SELECT 1 FROM tariff_change WHERE tariff_id=%(t)s LIMIT 1""", {"t": p.tariff_id}).fetchone()
        if not known:
            raise WorkflowError("unknown_tariff", "このタリフの記録が無い", 404)
        if p.incident_id:
            _require_incident(conn, p.incident_id)
        params.update(tariff_id=p.tariff_id, to_version=p.to_version)
    elif p.kind == "settlement_hold" and p.scope == "single":
        if not p.partner_id or not p.usage_date:
            raise WorkflowError("invalid_proposal", "精算の保留には partner_id と usage_date が要る", 422)
        if p.incident_id:
            _require_incident(conn, p.incident_id)
        params.update(partner_id=p.partner_id, usage_date=p.usage_date.isoformat())
    else:
        raise WorkflowError("invalid_proposal", "kind と scope の組み合わせが正しくない", 422)

    total = sum((a for _, a in items), Decimal("0"))
    per_sub = max((a for _, a in items), default=Decimal("0"))
    _check_limit(conn, principal, "propose", p.kind, p.scope, per_sub, total)

    adjustment_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO adjustment (adjustment_id, kind, scope, subscriber_count, total_amount, requested_by,
                                   status, incident_id, reason, params, evidence, rollback_plan)
           VALUES (%s,%s,%s,%s,%s,%s,'proposed',%s,%s,%s,%s,%s)""",
        (adjustment_id, p.kind, p.scope, len(items), total, principal.user_id, p.incident_id, p.reason,
         Jsonb(params), Jsonb(evidence), p.rollback_plan))
    if items:
        items.sort()
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO adjustment_item (adjustment_id, sub_token, amount, batch_no) VALUES (%s,%s,%s,%s)",
                [(adjustment_id, tok, amt, i // BATCH_SIZE) for i, (tok, amt) in enumerate(items)])
    audit.write(conn, actor=principal.user_id, roles=principal.roles, event="adjustment_proposed",
                outcome="allowed", object_type="adjustment", object_id=adjustment_id,
                detail={"kind": p.kind, "scope": p.scope, "subscriber_count": len(items),
                        "total_amount": str(total), "incident_id": p.incident_id, "params": params})
    return get(conn, adjustment_id)


def _require_incident(conn, incident_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT incident_id, status FROM incident WHERE incident_id=%s", (incident_id,)).fetchone()
    if not row:
        raise WorkflowError("unknown_incident", "このインシデントは無い", 404)
    if row["status"] == "merged":
        raise WorkflowError("incident_merged", "このインシデントは別のインシデントにまとめられている", 409)
    return row


# --- 承認、却下 ---

def _lock(conn, adjustment_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM adjustment WHERE adjustment_id=%s FOR UPDATE", (adjustment_id,)).fetchone()
    if not row:
        raise WorkflowError("not_found", "この是正は無い", 404)
    return row


def transition(conn, row: dict[str, Any], to: str, **sets: Any) -> None:
    """状態を移す。表に無い移り方は断る。"""
    if to not in TRANSITIONS[row["status"]]:
        raise WorkflowError("illegal_transition", f"{row['status']} から {to} には移せない", 409)
    cols = "".join(f", {k} = %s" for k in sets)
    conn.execute(f"UPDATE adjustment SET status = %s, updated_at = now(){cols} WHERE adjustment_id = %s",  # noqa: S608 列名は呼び出し側の固定の語
                 (to, *sets.values(), row["adjustment_id"]))
    row["status"] = to


def approve(conn, principal: Principal, adjustment_id: str, comment: str = "") -> dict[str, Any]:
    enforce(principal, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
    row = _lock(conn, adjustment_id)
    if row["status"] != "proposed":
        raise WorkflowError("illegal_transition", f"{row['status']} の是正は承認できない", 409)
    if row["requested_by"] == principal.user_id:
        raise Denied("adjustment.approve", "self_approval", "adjustment", adjustment_id)
    decided = conn.execute("SELECT approver, role FROM adjustment_approval WHERE adjustment_id=%s",
                           (adjustment_id,)).fetchall()
    if any(d["approver"] == principal.user_id for d in decided):
        raise Denied("adjustment.approve", "already_approved_by_same_person", "adjustment", adjustment_id)
    within = _check_limit(conn, principal, "approve", row["kind"], row["scope"],
                          _max_item_amount(conn, adjustment_id), Decimal(row["total_amount"]), adjustment_id)
    needed = required_roles(row["kind"], row["scope"])
    have = {d["role"] for d in decided}
    if needed:
        usable = [r for r in needed if r in within and r not in have]
        if not usable:
            raise Denied("adjustment.approve", "role_already_covered", "adjustment", adjustment_id,
                         {"missing": [r for r in needed if r not in have]})
        role = usable[0]
    else:
        role = within[0]
    conn.execute(
        "INSERT INTO adjustment_approval (adjustment_id, approver, role, decision, comment)"
        " VALUES (%s,%s,%s,'approved',%s)", (adjustment_id, principal.user_id, role, comment))
    conn.execute("UPDATE adjustment SET approved_by = array_append(approved_by, %s), updated_at = now()"
                 " WHERE adjustment_id=%s", (principal.user_id, adjustment_id))
    have.add(role)
    missing = [r for r in needed if r not in have]
    audit.write(conn, actor=principal.user_id, roles=principal.roles, event="approval_granted",
                outcome="allowed", object_type="adjustment", object_id=adjustment_id,
                detail={"as_role": role, "still_missing": missing})
    if not missing:
        params = dict(row["params"] or {})
        params["_trace_id"] = tracing.current_trace_id()
        transition(conn, row, "approved", params=Jsonb(params))
        conn.execute("SELECT pg_notify(%s, %s)", (NOTIFY_CHANNEL, adjustment_id))
    return get(conn, adjustment_id)


def reject(conn, principal: Principal, adjustment_id: str, comment: str = "") -> dict[str, Any]:
    enforce(principal, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
    row = _lock(conn, adjustment_id)
    if row["status"] != "proposed":
        raise WorkflowError("illegal_transition", f"{row['status']} の是正は却下できない", 409)
    within = _check_limit(conn, principal, "approve", row["kind"], row["scope"],
                          _max_item_amount(conn, adjustment_id), Decimal(row["total_amount"]), adjustment_id)
    conn.execute(
        """INSERT INTO adjustment_approval (adjustment_id, approver, role, decision, comment)
           VALUES (%s,%s,%s,'rejected',%s)
           ON CONFLICT (adjustment_id, approver) DO UPDATE SET decision='rejected', comment=EXCLUDED.comment,
               decided_at=now()""", (adjustment_id, principal.user_id, within[0], comment))
    transition(conn, row, "rejected")
    audit.write(conn, actor=principal.user_id, roles=principal.roles, event="approval_rejected",
                outcome="allowed", object_type="adjustment", object_id=adjustment_id,
                detail={"as_role": within[0]})
    return get(conn, adjustment_id)


def request_reversal(conn, principal: Principal, adjustment_id: str, reason: str) -> dict[str, Any]:
    """取り消しを依頼する。実際に OCS へ取り消しを送るのは executor で、終わると reversed になる。"""
    enforce(principal, "adjustment.reverse", object_type="adjustment", object_id=adjustment_id)
    row = _lock(conn, adjustment_id)
    if "reversed" not in TRANSITIONS[row["status"]]:
        raise WorkflowError("illegal_transition", f"{row['status']} の是正は取り消せない", 409)
    params = dict(row["params"] or {})
    if params.get("_reversal"):
        raise WorkflowError("reversal_in_progress", "取り消しは既に依頼されている", 409)
    params["_reversal"] = {"requested_by": principal.user_id, "reason": reason,
                           "trace_id": tracing.current_trace_id()}
    conn.execute("UPDATE adjustment SET params=%s, updated_at=now() WHERE adjustment_id=%s",
                 (Jsonb(params), adjustment_id))
    audit.write(conn, actor=principal.user_id, roles=principal.roles, event="reversal_requested",
                outcome="allowed", object_type="adjustment", object_id=adjustment_id, detail={"reason": reason})
    conn.execute("SELECT pg_notify(%s, %s)", (NOTIFY_CHANNEL, adjustment_id))
    return get(conn, adjustment_id)


# --- 読み出し ---

def _view(conn, row: dict[str, Any], with_items: int = 0) -> dict[str, Any]:
    aid = str(row["adjustment_id"])
    approvals = conn.execute(
        "SELECT approver, role, decision, comment, decided_at FROM adjustment_approval"
        " WHERE adjustment_id=%s ORDER BY decided_at", (aid,)).fetchall()
    states = {r["state"]: r["n"] for r in conn.execute(
        "SELECT state, count(*) AS n FROM adjustment_item WHERE adjustment_id=%s GROUP BY state", (aid,))}
    needed = required_roles(row["kind"], row["scope"])
    have = {a["role"] for a in approvals if a["decision"] == "approved"}
    params = {k: v for k, v in (row["params"] or {}).items() if not k.startswith("_")}
    reversal = (row["params"] or {}).get("_reversal")
    out = {
        "adjustment_id": aid, "kind": row["kind"], "scope": row["scope"],
        "subscriber_count": row["subscriber_count"], "total_amount": float(row["total_amount"]),
        "requested_by": row["requested_by"], "approved_by": list(row["approved_by"]),
        "status": row["status"], "incident_id": row["incident_id"], "reason": row["reason"],
        "params": params, "evidence": row["evidence"], "rollback_plan": row["rollback_plan"],
        "created_at": row["created_at"], "updated_at": row["updated_at"], "executed_at": row["executed_at"],
        "reconciliation": row["reconciliation"],
        "approvals": [dict(a) for a in approvals],
        "required_approvals": list(needed) if needed else ["approver_ops|approver_finance"],
        "missing_approvals": ([r for r in needed if r not in have] if needed
                              else ([] if have else ["approver_ops|approver_finance"]))
        if row["status"] == "proposed" else [],
        "item_states": {s: states.get(s, 0) for s in ("pending", "done", "failed", "reversed")},
        "reversal_requested": bool(reversal),
    }
    if with_items:
        out["items"] = [
            {"sub_token": r["sub_token"], "amount": float(r["amount"]), "batch_no": r["batch_no"],
             "state": r["state"]}
            for r in conn.execute(
                "SELECT sub_token, amount, batch_no, state FROM adjustment_item WHERE adjustment_id=%s"
                " ORDER BY batch_no, sub_token LIMIT %s", (aid, with_items))]
    return out


def get(conn, adjustment_id: str, with_items: int = 0) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM adjustment WHERE adjustment_id=%s", (adjustment_id,)).fetchone()
    if not row:
        raise WorkflowError("not_found", "この是正は無い", 404)
    return _view(conn, row, with_items)


def get_for(conn, principal: Principal, adjustment_id: str, with_items: int = 0) -> dict[str, Any]:
    enforce(principal, "adjustment.read", object_type="adjustment", object_id=adjustment_id)
    out = get(conn, adjustment_id, with_items)
    if not principal.has("adjustment.read_all") and out["requested_by"] != principal.user_id:
        raise Denied("adjustment.read", "not_own_adjustment", "adjustment", adjustment_id)
    return out


def list_for(conn, principal: Principal, status: str | None = None, incident_id: str | None = None,
             limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
    enforce(principal, "adjustment.read")
    where, args = ["true"], []
    if status:
        where.append("status = %s"); args.append(status)                      # noqa: E702
    if incident_id:
        where.append("incident_id = %s"); args.append(incident_id)            # noqa: E702
    if not principal.has("adjustment.read_all"):
        where.append("requested_by = %s"); args.append(principal.user_id)     # noqa: E702
    rows = conn.execute(
        f"SELECT * FROM adjustment WHERE {' AND '.join(where)} ORDER BY created_at DESC, adjustment_id"  # noqa: S608
        " LIMIT %s OFFSET %s", (*args, limit, offset)).fetchall()
    return [_view(conn, r) for r in rows]
