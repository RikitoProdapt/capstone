"""是正の提案、承認、却下、取り消しの依頼。状態の移り変わりはここだけが決める。

    proposed → approved | rejected
    approved → executed → reconciled → reversed
    approved → failed            (OCS が断り、何も実行されなかった。ここで終わり)
    executed → reversed          (一部だけ実行できた補償を、実行できた分について取り消す)

- 提案した本人は承認できない。
- 一括の補償と料金の巻き戻しは、approver_ops と approver_finance の2人(別の人)が要る。
- 取り消しも、元の是正と同じ承認が要る(同じ役割、別々の人、依頼した本人は承認できない、上限は取り消す額に効く)。
  依頼(`request_reversal`)だけでは何も動かない。承認がそろって初めて executor が OCS に取り消しを送る。
- 役割ごとの上限は approval_limit の表から読む。行が無い組み合わせはできない。
  1加入者あたりの上限は、同じインシデントの、生きている(却下・取り消し・失敗でない)ほかの補償と合わせた額に効く。
- すべての段階を監査記録に書く。拒否(Denied)は API の側が別の接続で監査記録に書く。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from psycopg.types.json import Jsonb

from racopilot import audit, tracing
from racopilot.adjust.scopes import incident_scopes
from racopilot.auth.policy import SUB_TOKEN_RE, Denied, Principal, enforce, enforce_subscriber

TRANSITIONS: dict[str, frozenset[str]] = {
    "proposed": frozenset({"approved", "rejected"}),
    "approved": frozenset({"executed", "failed"}),
    "rejected": frozenset(),
    "executed": frozenset({"reconciled", "reversed"}),
    "reconciled": frozenset({"reversed"}),
    "reversed": frozenset(),
    "failed": frozenset(),
}
DEAD_STATUSES = ("rejected", "reversed", "failed")       # 補償として生きていない状態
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
    separate: bool = False                # 単発の補償: インシデントの取りすぎとは別件だと明示した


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


def limits_for(conn, principal: Principal) -> list[dict[str, Any]]:
    """その人の役割の上限の行(役割ごと)。どれか1つの役割の行に収まれば通る。上限の値が null は、その軸に上限なし。"""
    rows = conn.execute(
        """SELECT role, action, kind, scope, max_per_subscriber, max_total FROM approval_limit
           WHERE role = ANY(%s) ORDER BY action, kind, scope, role""", (sorted(principal.roles),)).fetchall()
    return [{**r, "max_per_subscriber": float(r["max_per_subscriber"]) if r["max_per_subscriber"] is not None else None,
             "max_total": float(r["max_total"]) if r["max_total"] is not None else None} for r in rows]


_LIVE_OTHERS = """
    SELECT i2.sub_token, sum(i2.amount) AS s, array_agg(DISTINCT a2.adjustment_id::text) AS ids
    FROM adjustment_item i2 JOIN adjustment a2 USING (adjustment_id)
    WHERE a2.kind = 'credit' AND a2.status <> ALL(%(dead)s) AND i2.state NOT IN ('failed','reversed')
      AND a2.incident_id IS NOT DISTINCT FROM %(incident)s AND a2.adjustment_id::text <> %(self)s
"""


def _live_credits(conn, incident_id: str | None, tokens: list[str]) -> dict[str, tuple[Decimal, list[str]]]:
    """同じインシデント(インシデントなしどうしも同じ扱い)の、生きている補償。加入者 -> (合計, 是正の ID)。"""
    rows = conn.execute(
        _LIVE_OTHERS + " AND i2.sub_token = ANY(%(tokens)s) GROUP BY i2.sub_token",
        {"dead": list(DEAD_STATUSES), "incident": incident_id, "self": "", "tokens": tokens}).fetchall()
    return {r["sub_token"]: (Decimal(r["s"]), list(r["ids"])) for r in rows}


# 単発と一括の重なり(WORKFLOWS.md の B3)。お金を二重に払うと取り戻せないので、迷うときは払いすぎない側に倒し、
# 人が明示すれば通せるようにする。
#
# - 一括が先: その加入者を含む生きている一括の補償があると、単発は提案も承認もできない(`covered_by_bulk_credit`)。
#   別件だと明示した(`separate`)ときだけ通し、重なっている一括を `overlaps_bulk` に残して承認者に見せる。
# - 単発が先: 一括は、その加入者に既に払う単発の補償(承認済み以降、インシデントなし、別件と明示していないもの)を
#   1人あたりの額から差し引き、差し引いた額を対象の `netted` に残す。0 以下になる加入者は対象から外す。
#   まだ提案のままの単発は差し引かない(上の決まりで、その単発の承認が止まる)。
# - 単発どうし、同じインシデントの一括どうしは、これまでどおり(単発は合計で上限を見る、一括は断る)。
_LIVE_ITEM = """a.kind = 'credit' AND a.status <> ALL(%(dead)s) AND i.state NOT IN ('failed','reversed')"""


def covering_bulks(conn, sub_token: str) -> list[str]:
    """その加入者を含む、生きている一括の補償の ID。"""
    rows = conn.execute(
        f"""SELECT DISTINCT a.adjustment_id::text AS id FROM adjustment_item i JOIN adjustment a USING (adjustment_id)
            WHERE {_LIVE_ITEM} AND a.scope = 'bulk' AND i.sub_token = %(tok)s ORDER BY 1""",   # noqa: S608 固定の文
        {"dead": list(DEAD_STATUSES), "tok": sub_token}).fetchall()
    return [r["id"] for r in rows]


def _require_not_covered(conn, sub_token: str, separate: bool) -> list[str]:
    covering = covering_bulks(conn, sub_token)
    if covering and not separate:
        raise WorkflowError("covered_by_bulk_credit",
                            "この加入者は、生きている一括の補償に入っている: " + ", ".join(covering[:5])
                            + "。別件なら separate を true にする", 409)
    return covering


def _paid_singles(conn, tokens: list[str]) -> dict[str, tuple[Decimal, list[str]]]:
    """既に払う単発の補償(承認済み以降、インシデントなし、別件と明示していない)。加入者 -> (合計, 是正の ID)。"""
    rows = conn.execute(
        f"""SELECT i.sub_token, sum(i.amount) AS s, array_agg(DISTINCT a.adjustment_id::text) AS ids
            FROM adjustment_item i JOIN adjustment a USING (adjustment_id)
            WHERE {_LIVE_ITEM} AND a.scope = 'single' AND a.status <> 'proposed' AND a.incident_id IS NULL
              AND NOT COALESCE((a.params ->> 'separate')::boolean, false)
              AND i.sub_token = ANY(%(tokens)s) GROUP BY i.sub_token""",   # noqa: S608 固定の文
        {"dead": list(DEAD_STATUSES), "tokens": tokens}).fetchall()
    return {r["sub_token"]: (Decimal(r["s"]), list(r["ids"])) for r in rows}


def _bulk_targets(conn, analytics, incident_id: str, amount_mode: str,
                  amount: Decimal | None) -> tuple[list[tuple[str, Decimal]], dict[str, Any]]:
    """一括の補償の対象: インシデントで取りすぎになった加入者と、1人あたりの額。(対象, 最初に取りすぎた時刻)"""
    if amount_mode == "fixed" and amount is None:
        raise WorkflowError("invalid_proposal", "amount_mode=fixed には amount が要る", 422)
    _require_incident(conn, incident_id)
    items: list[tuple[str, Decimal]] = []
    charged_from: dict[str, Any] = {}
    for row in analytics.affected_subscribers(incident_scopes(conn, incident_id)):
        over = _money(row.get("amount_over") or 0)
        if over <= 0:
            continue        # 補償するのは取りすぎた加入者だけ
        items.append((row["sub_token"], _money(amount) if amount_mode == "fixed" else over))
        charged_from[row["sub_token"]] = row.get("first_over_at")
    if not items:
        raise WorkflowError("no_affected_subscribers", "取りすぎの加入者が見つからない", 422)
    if len(items) > MAX_BULK_SUBSCRIBERS:
        raise WorkflowError("too_many_subscribers", "1回の提案で扱える人数を超えている", 422)
    return items, charged_from


def _net_paid_singles(conn, items: list[tuple[str, Decimal]]
                      ) -> tuple[list[tuple[str, Decimal]], dict[str, Decimal], dict[str, Any] | None]:
    """既に払う単発の補償を差し引く。(残る対象, 加入者 -> 差し引いた額, まとめ。差し引きが無ければ None)"""
    paid = _paid_singles(conn, [t for t, _ in items])
    if not paid:
        return items, {}, None
    kept, netted = [], {}
    for tok, amt in items:
        already = paid.get(tok, (Decimal("0"), []))[0]
        if already:
            netted[tok] = min(already, amt)
        if amt - already > 0:
            kept.append((tok, amt - already))
    return kept, netted, {"subscribers": len(netted), "amount": str(sum(netted.values(), Decimal("0"))),
                          "excluded": len(items) - len(kept),
                          "against": sorted({i for _, ids in paid.values() for i in ids})}


def preview_bulk_credit(conn, principal: Principal, analytics, incident_id: str, amount_mode: str,
                        amount: Decimal | None) -> dict[str, Any]:
    """一括の補償を提案したら、誰にいくらになるかを、提案と同じ計算で数える(何も書かない)。"""
    enforce(principal, "adjustment.propose", object_type="incident", object_id=incident_id)
    if not _limit_roles(conn, principal, "propose", "credit", "bulk", Decimal("0"), Decimal("0"))[0]:
        raise Denied("adjustment.propose", "no_limit_for_role", "incident", incident_id,
                     {"kind": "credit", "scope": "bulk"})
    targets, _ = _bulk_targets(conn, analytics, incident_id, amount_mode, amount)
    items, _, summary = _net_paid_singles(conn, targets)
    total = sum((a for _, a in items), Decimal("0"))
    per_sub = max((a for _, a in items), default=Decimal("0"))
    overlapping = sorted({i for _, ids in _live_credits(conn, incident_id, [t for t, _ in items]).values()
                          for i in ids})
    within, over = _limit_roles(conn, principal, "propose", "credit", "bulk", per_sub, total)
    return {"incident_id": incident_id, "amount_mode": amount_mode,
            "amount": float(amount) if amount is not None else None,
            "overcharged_subscribers": len(targets), "subscriber_count": len(items),
            "total_amount": float(total), "max_per_subscriber": float(per_sub),
            "netted": summary, "overlapping_adjustments": overlapping,
            "within_my_limit": bool(within), "limit_reason": None if within else (
                "limit_exceeded" if over else "no_limit_for_role")}


def _max_item_amount(conn, adjustment_id: str, incident_id: str | None = None) -> Decimal:
    """1加入者あたりの額の最大。同じインシデントの生きているほかの補償を足した額で見る(小分けで上限をくぐれない)。"""
    row = conn.execute(
        f"""SELECT COALESCE(max(i.amount + COALESCE(o.s, 0)), 0) AS m
            FROM adjustment_item i LEFT JOIN ({_LIVE_OTHERS} GROUP BY i2.sub_token) o USING (sub_token)
            WHERE i.adjustment_id::text = %(self)s""",   # noqa: S608 固定の文
        {"dead": list(DEAD_STATUSES), "incident": incident_id, "self": str(adjustment_id)}).fetchone()
    return Decimal(row["m"])


# --- 提案 ---

VALID_KINDS = frozenset({("credit", "single"), ("credit", "bulk"), ("tariff_rollback", "bulk"),
                         ("settlement_hold", "single")})


def propose(conn, principal: Principal, p: Proposal, analytics) -> dict[str, Any]:
    enforce(principal, "adjustment.propose")
    if (p.kind, p.scope) not in VALID_KINDS:
        raise WorkflowError("invalid_proposal", "kind と scope の組み合わせが正しくない", 422)
    # その種類の上限の行が1つも無い役割は、対象(インシデント、加入者)を見に行く前に断る
    # (見に行ってから断ると、404 か 403 かで、読めないインシデントがあるかどうかが分かってしまう)
    if not _limit_roles(conn, principal, "propose", p.kind, p.scope, Decimal("0"), Decimal("0"))[0]:
        raise Denied("adjustment.propose", "no_limit_for_role", "adjustment", None, {"kind": p.kind, "scope": p.scope})
    items: list[tuple[str, Decimal]] = []
    netted: dict[str, Decimal] = {}          # sub_token -> 差し引いた単発の補償の額(一括の補償)
    charged_from: dict[str, Any] = {}        # sub_token -> 最初に取りすぎた記録の時刻(一括の補償)
    params: dict[str, Any] = {}
    evidence = list(p.evidence)

    if p.kind == "credit" and p.scope == "single":
        if not p.sub_token or not SUB_TOKEN_RE.match(p.sub_token) or p.amount is None:
            raise WorkflowError("invalid_proposal", "単発の補償には sub_token と amount が要る", 422)
        stored = analytics.subscriber_circle(p.sub_token)
        enforce_subscriber(principal, "adjustment.propose", p.sub_token, stored)
        if stored is None:
            raise WorkflowError("unknown_subscriber", "この加入者の記録が無い", 404)
        if p.incident_id:
            # 累計の上限と重なりはインシデントごとに数える。無いインシデントの ID で分けてくぐれないよう、在ることを確かめる
            _require_incident(conn, p.incident_id)
        items = [(p.sub_token, _money(p.amount))]
    elif p.kind == "credit" and p.scope == "bulk":
        if not p.incident_id:
            raise WorkflowError("invalid_proposal", "一括の補償には incident_id が要る", 422)
        items, charged_from = _bulk_targets(conn, analytics, p.incident_id, p.amount_mode, p.amount)
        params["amount_mode"] = p.amount_mode
        if not any(e.get("type") == "incident" and e.get("ref") == p.incident_id for e in evidence):
            evidence.append({"type": "incident", "ref": p.incident_id, "note": "Source of the affected subscribers"})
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
        # 巻き戻し先は、記録にある設定の版だけ(実行のときに OCS に断られる提案を作らせない)
        versions = {r["version"] for r in conn.execute(
            "SELECT version FROM tariff_change WHERE tariff_id=%s AND kind IN ('config_release','rollback')",
            (p.tariff_id,))}
        # 記録は、ログに出た版の切り替えから作る。それより前の版は行が無いことがあるので、
        # 番号が整数で、記録にあるいちばん新しい版より小さい番号も「あった版」とみなす
        numbered = [int(v) for v in versions if v.isdigit()]
        earlier = p.to_version.isdigit() and numbered and 1 <= int(p.to_version) < max(numbered)
        if p.to_version not in versions and not earlier:
            raise WorkflowError("unknown_tariff_version", "このタリフに、その設定の版の記録が無い", 422)
        params.update(tariff_id=p.tariff_id, to_version=p.to_version)
    elif p.kind == "settlement_hold" and p.scope == "single":
        if not p.partner_id or not p.usage_date:
            raise WorkflowError("invalid_proposal", "精算の保留には partner_id と usage_date が要る", 422)
        if p.incident_id:
            _require_incident(conn, p.incident_id)
        params.update(partner_id=p.partner_id, usage_date=p.usage_date.isoformat())
    else:
        raise WorkflowError("invalid_proposal", "kind と scope の組み合わせが正しくない", 422)

    if p.separate and (p.kind, p.scope) != ("credit", "single"):
        raise WorkflowError("invalid_proposal", "separate は単発の補償だけ", 422)
    if p.kind == "credit":
        # 補償の提案は1本に並べる(同時に2つ出して、互いを見ずに通るのを防ぐ。単発と一括も互いを見るので、鍵は1つ)
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('credit'))")
        if p.scope == "single":
            covering = _require_not_covered(conn, p.sub_token, p.separate)
            if p.separate:
                params["separate"] = True
            if covering:
                params["overlaps_bulk"] = covering
        else:
            items, netted, summary = _net_paid_singles(conn, items)
            if summary:
                params["netted"] = summary
            if not items:
                raise WorkflowError("no_affected_subscribers", "取りすぎの加入者は、全員が単発の補償で返されている", 422)
    total = sum((a for _, a in items), Decimal("0"))
    per_sub = max((a for _, a in items), default=Decimal("0"))
    if p.kind == "credit":
        live = _live_credits(conn, p.incident_id, [t for t, _ in items])
        if live:
            others = sorted({i for _, ids in live.values() for i in ids})
            if p.scope == "bulk":
                raise WorkflowError("overlapping_adjustment",
                                    "同じインシデントの同じ加入者に、生きている補償が既にある: " + ", ".join(others[:5]), 409)
            params["overlaps_with"] = others           # 単発は通すが、重なりを見せ、上限は合計で見る
            per_sub = max(a + live.get(t, (Decimal("0"), []))[0] for t, a in items)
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
                "INSERT INTO adjustment_item (adjustment_id, sub_token, amount, batch_no, charged_from, netted) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                [(adjustment_id, tok, amt, i // BATCH_SIZE, charged_from.get(tok), netted.get(tok, 0))
                 for i, (tok, amt) in enumerate(items)])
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
    if row["kind"] == "credit" and row["scope"] == "single":
        # 提案の後に、この加入者を含む一括の補償が出ていれば、別件と明示していない限り通さない
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('credit'))")
        tok = conn.execute("SELECT sub_token FROM adjustment_item WHERE adjustment_id=%s",
                           (adjustment_id,)).fetchone()["sub_token"]
        covering = _require_not_covered(conn, tok, bool((row["params"] or {}).get("separate")))
        if covering != (row["params"] or {}).get("overlaps_bulk", []):     # 承認者に見せる重なりを、いまのものにする
            conn.execute("UPDATE adjustment SET params = params || %s WHERE adjustment_id=%s",
                         (Jsonb({"overlaps_bulk": covering}), adjustment_id))
    within = _check_limit(conn, principal, "approve", row["kind"], row["scope"],
                          _max_item_amount(conn, adjustment_id, row["incident_id"]), Decimal(row["total_amount"]),
                          adjustment_id)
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
                          _max_item_amount(conn, adjustment_id, row["incident_id"]), Decimal(row["total_amount"]), adjustment_id)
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


# --- 取り消し(依頼 → 承認 → executor が実行) ---

def _reversible_amounts(conn, row: dict[str, Any]) -> tuple[Decimal, Decimal]:
    """取り消す額の (1加入者あたりの最大, 合計)。補償は実行できた分だけ。補償でなければ 0。"""
    if row["kind"] != "credit":
        return Decimal("0"), Decimal("0")
    r = conn.execute("SELECT COALESCE(max(amount),0) AS m, COALESCE(sum(amount),0) AS s FROM adjustment_item"
                     " WHERE adjustment_id=%s AND state='done'", (row["adjustment_id"],)).fetchone()
    return Decimal(r["m"]), Decimal(r["s"])


def request_reversal(conn, principal: Principal, adjustment_id: str, reason: str) -> dict[str, Any]:
    """取り消しを依頼する。これだけでは何も動かない。元の是正と同じ承認がそろうと、executor が OCS に送る。"""
    enforce(principal, "adjustment.reverse", object_type="adjustment", object_id=adjustment_id)
    row = _lock(conn, adjustment_id)
    if "reversed" not in TRANSITIONS[row["status"]]:
        raise WorkflowError("illegal_transition", f"{row['status']} の是正は取り消せない", 409)
    if row["status"] == "executed":
        # 突き合わせが済んでいないもの。取り消せるのは、一部だけ実行できた補償(実行できた分)に限る
        _, done_total = _reversible_amounts(conn, row)
        if row["kind"] != "credit" or done_total <= 0:
            raise WorkflowError("illegal_transition", "executed の是正で取り消せるのは、実行できた分のある補償だけ", 409)
    params = dict(row["params"] or {})
    if params.get("_reversal"):
        raise WorkflowError("reversal_in_progress", "取り消しは既に依頼されている", 409)
    params["_reversal"] = {"state": "requested", "requested_by": principal.user_id, "reason": reason,
                           "trace_id": tracing.current_trace_id(), "approvals": []}
    params.pop("_reversal_failed", None)
    conn.execute("UPDATE adjustment SET params=%s, updated_at=now() WHERE adjustment_id=%s",
                 (Jsonb(params), adjustment_id))
    audit.write(conn, actor=principal.user_id, roles=principal.roles, event="reversal_requested",
                outcome="allowed", object_type="adjustment", object_id=adjustment_id, detail={"reason": reason})
    return get(conn, adjustment_id)


def _pending_reversal(row: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    params = dict(row["params"] or {})
    reversal = params.get("_reversal")
    if not reversal or reversal.get("state") != "requested":
        raise WorkflowError("illegal_transition", "承認を待っている取り消しの依頼が無い", 409)
    return params, dict(reversal)


def approve_reversal(conn, principal: Principal, adjustment_id: str, comment: str = "") -> dict[str, Any]:
    enforce(principal, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
    row = _lock(conn, adjustment_id)
    params, reversal = _pending_reversal(row)
    if reversal.get("requested_by") == principal.user_id:
        raise Denied("adjustment.approve", "self_approval", "adjustment", adjustment_id, {"what": "reversal"})
    approvals = list(reversal.get("approvals") or [])
    if any(a["approver"] == principal.user_id for a in approvals):
        raise Denied("adjustment.approve", "already_approved_by_same_person", "adjustment", adjustment_id,
                     {"what": "reversal"})
    per_sub, total = _reversible_amounts(conn, row)
    within = _check_limit(conn, principal, "approve", row["kind"], row["scope"], per_sub, total, adjustment_id)
    needed = required_roles(row["kind"], row["scope"])
    have = {a["role"] for a in approvals}
    if needed:
        usable = [r for r in needed if r in within and r not in have]
        if not usable:
            raise Denied("adjustment.approve", "role_already_covered", "adjustment", adjustment_id,
                         {"what": "reversal", "missing": [r for r in needed if r not in have]})
        role = usable[0]
    else:
        role = within[0]
    approvals.append({"approver": principal.user_id, "role": role, "comment": comment,
                      "decided_at": datetime.now(timezone.utc).isoformat()})
    have.add(role)
    missing = [r for r in needed if r not in have]
    reversal["approvals"] = approvals
    if not missing:
        reversal["state"] = "approved"
        reversal["trace_id"] = tracing.current_trace_id() or reversal.get("trace_id")
    params["_reversal"] = reversal
    conn.execute("UPDATE adjustment SET params=%s, updated_at=now() WHERE adjustment_id=%s",
                 (Jsonb(params), adjustment_id))
    audit.write(conn, actor=principal.user_id, roles=principal.roles, event="reversal_approved",
                outcome="allowed", object_type="adjustment", object_id=adjustment_id,
                detail={"as_role": role, "still_missing": missing, "amount": str(total)})
    if not missing:
        conn.execute("SELECT pg_notify(%s, %s)", (NOTIFY_CHANNEL, adjustment_id))
    return get(conn, adjustment_id)


def reject_reversal(conn, principal: Principal, adjustment_id: str, comment: str = "") -> dict[str, Any]:
    """取り消しの依頼を却下する。是正は元の状態のまま残る。"""
    enforce(principal, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
    row = _lock(conn, adjustment_id)
    params, reversal = _pending_reversal(row)
    per_sub, total = _reversible_amounts(conn, row)
    within = _check_limit(conn, principal, "approve", row["kind"], row["scope"], per_sub, total, adjustment_id)
    params.pop("_reversal", None)
    conn.execute("UPDATE adjustment SET params=%s, updated_at=now() WHERE adjustment_id=%s",
                 (Jsonb(params), adjustment_id))
    audit.write(conn, actor=principal.user_id, roles=principal.roles, event="reversal_rejected",
                outcome="allowed", object_type="adjustment", object_id=adjustment_id,
                detail={"as_role": within[0], "requested_by": reversal.get("requested_by"), "comment": comment})
    return get(conn, adjustment_id)


# --- やり直し(失敗した分を、もう一度送る) ---

def retry(conn, principal: Principal, adjustment_id: str, comment: str = "") -> dict[str, Any]:
    """失敗した補償の対象と、台帳で保留になった対象を、もう一度 executor に送らせる。承認の役割を持つ人が、明示して行う。

    OCS のキーは是正と加入者で決まるので、前に実は届いていた分が2回足されることは無い。
    実行が止まって人の確認を待っている是正(`needs_attention`)の再開にも使う。
    """
    enforce(principal, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
    row = _lock(conn, adjustment_id)
    params = dict(row["params"] or {})
    failed = conn.execute("SELECT count(*) AS n FROM adjustment_item WHERE adjustment_id=%s AND state IN ('failed','held')",
                          (adjustment_id,)).fetchone()["n"]
    if row["status"] not in ("approved", "executed") or not (failed or params.get("_attention")):
        raise WorkflowError("illegal_transition", "やり直す対象が無い", 409)
    if params.get("_reversal"):
        raise WorkflowError("reversal_in_progress", "取り消しの依頼がある間は、やり直せない", 409)
    _check_limit(conn, principal, "approve", row["kind"], row["scope"],
                 _max_item_amount(conn, adjustment_id, row["incident_id"]), Decimal(row["total_amount"]), adjustment_id)
    # 保留(held)も戻す。送る前に台帳でもう一度確かめるので、台帳が直っていれば送られ、そのままならまた保留になる
    conn.execute("UPDATE adjustment_item SET state='pending', held_reason=NULL, failure_reason=NULL,"
                 " failure_http_status=NULL"
                 " WHERE adjustment_id=%s AND state IN ('failed','held')",
                 (adjustment_id,))
    for key in ("_attention", "_attempts"):
        params.pop(key, None)
    params["_trace_id"] = tracing.current_trace_id() or params.get("_trace_id")
    conn.execute("UPDATE adjustment SET params=%s, updated_at=now() WHERE adjustment_id=%s",
                 (Jsonb(params), adjustment_id))
    audit.write(conn, actor=principal.user_id, roles=principal.roles, event="adjustment_retry_requested",
                outcome="allowed", object_type="adjustment", object_id=adjustment_id,
                detail={"failed_items": failed, "comment": comment})
    conn.execute("SELECT pg_notify(%s, %s)", (NOTIFY_CHANNEL, adjustment_id))
    return get(conn, adjustment_id)


# --- 読み出し ---

_ITEM_COLUMNS = "sub_token, amount, batch_no, state, held_reason, netted, failure_reason, failure_http_status"


def _item_view(r: dict[str, Any]) -> dict[str, Any]:
    """対象1件。`failure` は失敗した対象の理由({reason, http_status})、それ以外は null。"""
    return {"sub_token": r["sub_token"], "amount": float(r["amount"]), "batch_no": r["batch_no"], "state": r["state"],
            "held_reason": r["held_reason"], "netted": float(r["netted"]),
            "failure": ({"reason": r["failure_reason"] or "unknown", "http_status": r["failure_http_status"]}
                        if r["state"] == "failed" else None)}


def _item_issues(conn, adjustment_id: str) -> dict[str, dict[str, int]]:
    """失敗と保留の、理由ごとの件数。{"failed": {理由: 件数}, "held": {理由: 件数}}"""
    out: dict[str, dict[str, int]] = {"failed": {}, "held": {}}
    for r in conn.execute(
            """SELECT state, COALESCE(CASE WHEN state = 'failed' THEN failure_reason ELSE held_reason END, 'unknown') AS why,
                      count(*) AS n FROM adjustment_item WHERE adjustment_id = %s AND state IN ('failed','held')
               GROUP BY 1, 2 ORDER BY 1, 3 DESC, 2""", (adjustment_id,)):
        out[r["state"]][r["why"]] = r["n"]
    return out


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
    raw = row["params"] or {}
    reversal = raw.get("_reversal")
    reversal_view = None
    if reversal:
        got = {a["role"] for a in reversal.get("approvals") or []}
        reversal_view = {
            "state": reversal.get("state", "requested"), "requested_by": reversal.get("requested_by"),
            "reason": reversal.get("reason"), "approvals": reversal.get("approvals") or [],
            "required_approvals": list(needed) if needed else ["approver_ops|approver_finance"],
            "missing_approvals": [] if reversal.get("state") == "approved" else (
                [r for r in needed if r not in got] if needed else ["approver_ops|approver_finance"])}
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
        "item_states": {s: states.get(s, 0) for s in ("pending", "done", "failed", "held", "reversed")},
        "item_issues": _item_issues(conn, aid) if states.get("failed") or states.get("held") else {"failed": {}, "held": {}},
        "reversal_requested": bool(reversal),
        "reversal": reversal_view,
        "needs_attention": bool(raw.get("_attention")),      # 実行が止まり、人の確認(やり直しか取り消し)を待っている
        "failure": raw.get("_failure"),                      # status=failed のときの理由(操作と HTTP の状態だけ)
    }
    if with_items:
        out["items"] = [_item_view(r) for r in conn.execute(
            f"SELECT {_ITEM_COLUMNS} FROM adjustment_item WHERE adjustment_id=%s"  # noqa: S608 固定の列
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


def credits_of(conn, sub_token: str, limit: int = 50) -> list[dict[str, Any]]:
    """1加入者への補償(単発も一括も、新しい順)。請求の画面で「一括の補償に任せるか」を決めるのに使う。

    呼ぶ側が、その加入者を読めることを確かめてから呼ぶ。是正の中身(理由、根拠、ほかの対象)は返さない。"""
    rows = conn.execute(
        """SELECT a.adjustment_id::text AS adjustment_id, a.scope, a.incident_id, a.status, a.created_at,
                  i.amount, i.netted, i.state, COALESCE((a.params ->> 'separate')::boolean, false) AS separate
           FROM adjustment_item i JOIN adjustment a USING (adjustment_id)
           WHERE a.kind = 'credit' AND i.sub_token = %s ORDER BY a.created_at DESC, a.adjustment_id LIMIT %s""",
        (sub_token, limit)).fetchall()
    return [{**r, "amount": float(r["amount"]), "netted": float(r["netted"]),
             "live": r["status"] not in DEAD_STATUSES and r["state"] not in ("failed", "reversed")} for r in rows]


def items_for(conn, principal: Principal, adjustment_id: str, after: str | None, limit: int,
              state: str | None = None) -> dict[str, Any]:
    """是正の対象を、トークンの順に `after` の次から `limit` 人。読める人は `get_for` と同じ。"""
    head = get_for(conn, principal, adjustment_id)
    where, args = ["adjustment_id = %s"], [adjustment_id]
    if after:
        where.append("sub_token > %s"); args.append(after)                    # noqa: E702
    if state:
        where.append("state = %s"); args.append(state)                        # noqa: E702
    rows = conn.execute(
        f"SELECT {_ITEM_COLUMNS} FROM adjustment_item WHERE {' AND '.join(where)}"  # noqa: S608 固定の列と条件
        " ORDER BY sub_token LIMIT %s", (*args, limit)).fetchall()
    items = [_item_view(r) for r in rows]
    return {"adjustment_id": head["adjustment_id"], "subscriber_count": head["subscriber_count"],
            "item_states": head["item_states"], "item_issues": head["item_issues"], "items": items,
            "next_after": items[-1]["sub_token"] if len(items) == limit else None}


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
