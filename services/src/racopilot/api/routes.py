"""API の経路。docs/contracts.md 8章。形は docs/api.md に書いてある。

どの経路も、最初に利用者を確かめ(`P`)、権限を判定してから動く。書き込みは `idempotent` を通す。
"""

import hmac
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal

import anyio
from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from psycopg.types.json import Jsonb

from racopilot import audit
from racopilot.adjust import service as adjust
from racopilot.adjust.scopes import incident_scopes
from racopilot.api import metrics
from racopilot.api.core import ApiError, Deps, audit_unauthenticated, current_principal, idempotent, request_source
from racopilot.api.ports import search_for
from racopilot.api.schemas import (ID_PATTERN, SUB_TOKEN_PATTERN, USER_PATTERN, AdjustmentIn, AssignIn, CloseIn, ConfirmIn,
                                   CopilotMessageIn, CopilotSessionIn, DecisionIn, DemoLoginIn, ExplainIn, LoginIn, ReverseIn,
                                   MergeIn, NoteIn, RoleIn, SplitIn, UnmaskIn, WithdrawIn)
from racopilot import disputes
from racopilot.auth import service as auth_service
from racopilot.search import incidents as incident_docs
from racopilot.auth.policy import (PERMISSIONS, ROLES, SUB_TOKEN_RE, Denied, Principal, enforce,
                                   enforce_subscriber)
from racopilot.copilot import tools as T
from racopilot.vault.client import VaultUnavailable

SubToken = Annotated[str, Path(pattern=SUB_TOKEN_PATTERN)]
IncidentId = Annotated[str, Path(pattern=ID_PATTERN)]
Uuid = Annotated[str, Path(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")]
UserId = Annotated[str, Path(pattern=USER_PATTERN)]
INCIDENT_STATUSES = Literal["open", "confirmed", "mitigated", "closed", "merged", "cleared", "all"]
ADJ_STATUSES = Literal["proposed", "approved", "rejected", "executed", "reconciled", "reversed", "failed"]


# インシデントの影響の額。detector が書く `impact.measured`(検査結果から数えた分)があればそれ、無ければ、
# 見積もりでないインシデントの上の階層の値。見積もりの分は `impact.estimate.amount_under`。
_IMPACT_MEASURED = """COALESCE(
    (impact #>> '{measured,amount_under}')::numeric + (impact #>> '{measured,amount_over}')::numeric,
    CASE WHEN COALESCE((impact ->> 'estimated')::boolean, false) THEN 0
         ELSE COALESCE((impact ->> 'amount_under')::numeric, 0) + COALESCE((impact ->> 'amount_over')::numeric, 0) END,
    0)"""
_IMPACT_ESTIMATED = """COALESCE((impact #>> '{estimate,amount_under}')::numeric
                                + COALESCE((impact #>> '{estimate,amount_over}')::numeric, 0),
    CASE WHEN COALESCE((impact ->> 'estimated')::boolean, false)
         THEN COALESCE((impact ->> 'amount_under')::numeric, 0) + COALESCE((impact ->> 'amount_over')::numeric, 0)
         ELSE 0 END, 0)"""


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def build_router(deps: Deps) -> APIRouter:
    r = APIRouter(prefix="/api/v1")
    # copilot の答えを作る専用のスレッドの枠(下の copilot_message)
    copilot_limiter = anyio.CapacityLimiter(int(os.environ.get("COPILOT_CONCURRENCY", "32")))

    def principal_dep(request: Request) -> Principal:
        return current_principal(deps, request)

    P = Annotated[Principal, Depends(principal_dep)]

    # ------------------------------------------------------------------ 認証

    @r.post("/auth/login")
    def login(request: Request, body: LoginIn) -> dict[str, Any]:
        try:
            with deps.pool.connection() as conn:
                token, expires, principal = auth_service.login(conn, deps.jwt_key, body.user_id, body.password)
        except auth_service.AuthError as exc:
            audit_unauthenticated(deps, request, actor=body.user_id, event="login", detail={"reason": exc.reason})
            raise ApiError(401, "invalid_credentials", "利用者 ID かパスワードが違う") from None
        return {"access_token": token, "token_type": "Bearer", "expires_at": expires,
                "user": auth_service.user_view(principal)}

    # クイックログイン: 利用者を選び、全員共通の合言葉で入る口(データは合成。本番の水準ではない。入ったことは監査記録に残る)。
    # 合言葉が設定されていない環境では閉じる(利用者の一覧は空、入る口は 404)。合言葉は数文字なので、送り元ごとに
    # 間違えてよい回数を絞る(core.AttemptLimiter)
    @r.get("/auth/demo-users")
    def demo_users() -> dict[str, Any]:
        if deps.demo_passphrase is None:
            return {"users": []}
        with deps.pool.connection() as conn:
            return {"users": auth_service.demo_users(conn)}

    @r.post("/auth/demo-login")
    def demo_login(request: Request, body: DemoLoginIn) -> dict[str, Any]:
        if deps.demo_passphrase is None:
            raise ApiError(404, "not_found", "クイックログインは閉じている")
        source = request_source(request)
        if deps.demo_attempts.blocked(source):
            audit_unauthenticated(deps, request, actor=body.user_id, event="login",
                                  detail={"reason": "too_many_attempts", "method": "demo"})
            raise ApiError(429, "too_many_attempts", "合言葉を間違えすぎた。しばらくしてからやり直す")
        if not hmac.compare_digest(body.passphrase.encode(), deps.demo_passphrase.encode()):
            deps.demo_attempts.failed(source)
            audit_unauthenticated(deps, request, actor=body.user_id, event="login",
                                  detail={"reason": "bad_passphrase", "method": "demo"})
            raise ApiError(401, "invalid_credentials", "合言葉が違う")
        try:
            with deps.pool.connection() as conn:
                token, expires, principal = auth_service.demo_login(conn, deps.jwt_key, body.user_id)
        except auth_service.AuthError as exc:
            audit_unauthenticated(deps, request, actor=body.user_id, event="login", detail={"reason": exc.reason, "method": "demo"})
            raise ApiError(401, "invalid_credentials", "この利用者では入れない") from None
        return {"access_token": token, "token_type": "Bearer", "expires_at": expires,
                "user": auth_service.user_view(principal)}

    @r.post("/auth/logout")
    def logout(p: P) -> dict[str, Any]:
        with deps.pool.connection() as conn:
            auth_service.logout(conn, p)
        return {"ok": True}

    @r.get("/me")
    def me(p: P) -> dict[str, Any]:
        """利用者と、その役割の是正の上限(`limits`)。画面が、提案や承認の前に上限を示すのに使う。"""
        with deps.pool.connection() as conn:
            return {**auth_service.user_view(p), "limits": adjust.limits_for(conn, p)}

    # ------------------------------------------------------------------ インシデント

    def _incident_summary(row: dict[str, Any]) -> dict[str, Any]:
        causes = row["causes"] or []
        impact = row["impact"] or {}
        return {"incident_id": row["incident_id"], "status": row["status"], "merged_into": row["merged_into"],
                "title": row["title"], "signature": row["signature"], "opened_at": row["opened_at"],
                "first_alarm_at": row["first_alarm_at"], "updated_at": row["updated_at"],
                "alarm_count": row["alarm_count"],
                "top_cause": ({"cause": causes[0].get("cause"), "score": causes[0].get("score")} if causes else None),
                "confirmed_cause": row["confirmed_cause"], "assigned_to": row["assigned_to"],
                "impact": {k: impact.get(k) for k in ("subscribers", "amount_over", "amount_under", "estimated")}}

    # 是正ごとの「人の手がどれだけ要るか」。手のかかる順。却下・取り消し済みは数えない
    REMEDIATION_ORDER = ("needs_attention", "failed", "reversal_pending", "proposed", "running", "done")
    _REMEDIATION_STATE = """CASE
        WHEN params ? '_attention' THEN 'needs_attention'
        WHEN status = 'failed' THEN 'failed'
        WHEN params #>> '{_reversal,state}' IN ('requested','approved') THEN 'reversal_pending'
        WHEN status = 'proposed' THEN 'proposed'
        WHEN status IN ('approved','executed') THEN 'running'
        WHEN status = 'reconciled' THEN 'done' END"""

    def _remediation(conn, incident_ids: list[str]) -> dict[str, dict[str, Any]]:
        """インシデント -> {"counts": {状態: 件数}, "top": いちばん手のかかる状態}。是正の無いものは入らない。"""
        out: dict[str, dict[str, Any]] = {}
        for r in conn.execute(
                f"""SELECT incident_id, {_REMEDIATION_STATE} AS state, count(*) AS n FROM adjustment
                    WHERE incident_id = ANY(%s) AND status NOT IN ('rejected','reversed') GROUP BY 1, 2""",  # noqa: S608
                (incident_ids,)):
            if r["state"] is None:
                continue
            out.setdefault(r["incident_id"], {"counts": {}})["counts"][r["state"]] = r["n"]
        for v in out.values():
            v["top"] = next(s for s in REMEDIATION_ORDER if s in v["counts"])
        return out

    @r.get("/incidents")
    def incidents(p: P, status: list[INCIDENT_STATUSES] | None = Query(None, max_length=7),
                  limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=100000),
                  assignee: str | None = Query(None, pattern=USER_PATTERN), unassigned: bool = False) -> dict[str, Any]:
        """`status` は繰り返して複数指定できる(画面のタブ: Closed = closed と merged)。`counts` は状態ごとの件数
        (担当の絞り込みは効き、状態の絞り込みは効かない。タブの件数に使う)。"""
        enforce(p, "incident.read")
        # 担当の絞り込み(状態の絞り込みとは別に組み、counts にも効かせる)
        who, who_args = "true", []
        if unassigned:
            who = "assigned_to IS NULL"
        elif assignee:
            who, who_args = "assigned_to = %s", [assignee]
        # 既定は、手を付けるもの(merged と cleared を除く)。cleared は、アラームが上流で全部消えたもの
        if status and "all" in status:
            where, args = who, who_args
        elif status:
            where, args = f"status = ANY(%s) AND {who}", [sorted(set(status)), *who_args]
        else:
            where, args = f"status NOT IN ('merged','cleared') AND {who}", who_args
        with deps.pool.connection() as conn:
            # 不正調査のメモ(restricted_notes)は一覧では読まない。
            # 並びは影響の大きい順: まず数えた額(取り漏れ+取りすぎ)、次に見積もりの額、同じなら新しい順
            rows = conn.execute(
                f"""SELECT incident_id, status, merged_into, signature, title, opened_at, first_alarm_at, updated_at,
                           alarm_count, causes, impact, confirmed_cause, assigned_to FROM incident WHERE {where}
                    ORDER BY {_IMPACT_MEASURED} DESC, {_IMPACT_ESTIMATED} DESC, first_alarm_at DESC, incident_id
                    LIMIT %s OFFSET %s""",   # noqa: S608 条件と並びの語は固定
                (*args, limit, offset)).fetchall()
            total = conn.execute(f"SELECT count(*) AS n FROM incident WHERE {where}", args).fetchone()["n"]  # noqa: S608
            counts = {r["status"]: r["n"] for r in conn.execute(
                f"SELECT status, count(*) AS n FROM incident WHERE {who} GROUP BY status", who_args)}  # noqa: S608
            remediation = _remediation(conn, [x["incident_id"] for x in rows])
        return {"items": [{**_incident_summary(x), "remediation": remediation.get(x["incident_id"])} for x in rows],
                "total": total, "limit": limit, "offset": offset, "counts": counts}

    _ASSIGNABLE_ROLES = sorted(PERMISSIONS["incident.confirm"])

    @r.get("/incidents/assignees")
    def assignees(p: P) -> dict[str, Any]:
        """担当にできる人(分析の役割を持つ有効な利用者)と、それぞれが持っている、閉じていないインシデントの数。"""
        enforce(p, "incident.assign")
        with deps.pool.connection() as conn:
            rows = conn.execute(
                """SELECT u.user_id, u.display_name,
                          (SELECT count(*) FROM incident i WHERE i.assigned_to = u.user_id
                             AND i.status IN ('open','confirmed','mitigated')) AS open_incidents
                   FROM app_user u WHERE u.active AND EXISTS (
                       SELECT 1 FROM user_role r WHERE r.user_id = u.user_id AND r.role = ANY(%s))
                   ORDER BY u.user_id""", (_ASSIGNABLE_ROLES,)).fetchall()
        return {"items": rows}

    @r.put("/incidents/{incident_id}/assignee")
    def assign(request: Request, p: P, incident_id: IncidentId, body: AssignIn) -> JSONResponse:
        """担当を決める(`user_id: null` で外す)。担当にできるのは、分析の役割を持つ有効な利用者だけ。"""
        enforce(p, "incident.assign", object_type="incident", object_id=incident_id)

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                row = conn.execute("SELECT status, assigned_to FROM incident WHERE incident_id=%s FOR UPDATE",
                                   (incident_id,)).fetchone()
                if not row:
                    raise ApiError(404, "not_found", "このインシデントは無い")
                if row["status"] == "merged":
                    raise ApiError(409, "incident_merged", "このインシデントは別のインシデントにまとめられている")
                if row["status"] == "closed":
                    raise ApiError(409, "illegal_transition", "閉じたインシデントの担当は変えられない")
                if body.user_id is not None and not conn.execute(
                        """SELECT 1 FROM app_user u JOIN user_role r USING (user_id)
                           WHERE u.user_id = %s AND u.active AND r.role = ANY(%s)""",
                        (body.user_id, _ASSIGNABLE_ROLES)).fetchone():
                    raise ApiError(422, "not_assignable", "この利用者は担当にできない(分析の役割を持つ有効な利用者だけ)")
                assigned = body.user_id is not None
                conn.execute(
                    """UPDATE incident SET assigned_to=%s, assigned_by=%s, updated_at=now(),
                              assigned_at = CASE WHEN %s THEN now() END WHERE incident_id=%s""",
                    (body.user_id, p.user_id if assigned else None, assigned, incident_id))
                audit.write(conn, actor=p.user_id, roles=p.roles, event="incident_assigned", outcome="allowed",
                            object_type="incident", object_id=incident_id,
                            detail={"from": row["assigned_to"], "to": body.user_id})
                return 200, T.incident_view(conn, p, incident_id)

        return idempotent(deps, request, p, body.model_dump(), run)

    @r.get("/incidents/{incident_id}")
    def incident(p: P, incident_id: IncidentId) -> dict[str, Any]:
        enforce(p, "incident.read", object_type="incident", object_id=incident_id)
        with deps.pool.connection() as conn:
            out = T.incident_view(conn, p, incident_id)
        if out is None:
            raise ApiError(404, "not_found", "このインシデントは無い")
        return out

    @r.get("/incidents/{incident_id}/alarms")
    def incident_alarms(p: P, incident_id: IncidentId, after: str | None = Query(None, pattern=ID_PATTERN),
                        limit: int = Query(200, ge=1, le=1000)) -> dict[str, Any]:
        """インシデントのアラームの全部を、アラーム ID の順にページ送りでたどる(`next_after` が null になるまで)。

        詳細(`GET /incidents/{id}`)の `alarms` は時刻の順の 500 件まで。それより多い件でも全部を見るのはこちら。"""
        enforce(p, "incident.read", object_type="incident", object_id=incident_id)
        with deps.pool.connection() as conn:
            if not conn.execute("SELECT 1 FROM incident WHERE incident_id=%s", (incident_id,)).fetchone():
                raise ApiError(404, "not_found", "このインシデントは無い")
            total = conn.execute("SELECT count(*) AS n FROM alarm WHERE incident_id=%s", (incident_id,)).fetchone()["n"]
            rows = conn.execute(
                """SELECT alarm_id, control, dims, bucket_start, count, amount_over, amount_under, subscribers,
                          first_event_time, last_event_time, first_detected_at, updated_at, status, sample_refs
                   FROM alarm WHERE incident_id=%s AND (%s::text IS NULL OR alarm_id > %s)
                   ORDER BY alarm_id LIMIT %s""", (incident_id, after, after, limit)).fetchall()
        items = [T.alarm_out(a) for a in rows]
        return {"incident_id": incident_id, "total": total, "items": items,
                "next_after": items[-1]["alarm_id"] if len(items) == limit else None}

    @r.put("/incidents/{incident_id}/confirm")
    def confirm(request: Request, p: P, incident_id: IncidentId, body: ConfirmIn) -> JSONResponse:
        enforce(p, "incident.confirm", object_type="incident", object_id=incident_id)

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                row = conn.execute("SELECT status, signature, causes, confirmed_cause FROM incident"
                                   " WHERE incident_id=%s FOR UPDATE", (incident_id,)).fetchone()
                if not row:
                    raise ApiError(404, "not_found", "このインシデントは無い")
                if row["status"] == "merged":
                    raise ApiError(409, "incident_merged", "このインシデントは別のインシデントにまとめられている")
                causes = row["causes"] or []
                # 確定し直しなら、前の確認は順位づけに戻さない(同じインシデントの古い答えと新しい答えを両方数えない)
                conn.execute("UPDATE cause_feedback SET superseded_at = now() WHERE incident_id=%s"
                             " AND superseded_at IS NULL", (incident_id,))
                proposed_top = str(causes[0].get("cause")) if causes else ""
                conn.execute(
                    """UPDATE incident SET confirmed_cause=%s, confirmed_by=%s, updated_at=now(),
                              status = CASE WHEN status = 'open' THEN 'confirmed' ELSE status END
                       WHERE incident_id=%s""", (body.cause, p.user_id, incident_id))
                incident_docs.sync(conn, [incident_id])
                # 苦情の側への連絡: 合いそうな苦情を候補に並べる(dispute-triage-agentが本文で判定し、合うものを CRM へ)
                linked = disputes.link_confirmed(conn, deps.analytics, incident_id, body.cause)
                if linked["candidates"]:
                    audit.write(conn, actor=p.user_id, roles=p.roles, event="complaints_linked", outcome="allowed",
                                object_type="incident", object_id=incident_id, detail={"cause": body.cause, **linked})
                # 分析担当の確認を、原因の順位づけに戻す材料として残す
                conn.execute(
                    """INSERT INTO cause_feedback (incident_id, signature, proposed_top, confirmed, by_user)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (incident_id, Jsonb(row["signature"]), proposed_top, body.cause, p.user_id))
                audit.write(conn, actor=p.user_id, roles=p.roles, event="incident_confirmed", outcome="allowed",
                            object_type="incident", object_id=incident_id,
                            detail={"confirmed": body.cause, "previous": row["confirmed_cause"],
                                    "proposed_top": proposed_top, "matched_top": proposed_top == body.cause})
                return 200, T.incident_view(conn, p, incident_id)

        return idempotent(deps, request, p, body.model_dump(), run)

    @r.post("/incidents/{incident_id}/confirm/withdraw")
    def withdraw_confirm(request: Request, p: P, incident_id: IncidentId, body: WithdrawIn) -> JSONResponse:
        """原因の確定を取り消す(確定が誤りだった。別の原因が分かったときは PUT /confirm で確定し直す)。

        確認は順位づけに戻さなくなる。confirmed は open に戻る。是正済み(mitigated)はそのまま(是正は済んでいる)。"""
        enforce(p, "incident.confirm", object_type="incident", object_id=incident_id)

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                row = conn.execute("SELECT status, confirmed_cause FROM incident WHERE incident_id=%s FOR UPDATE",
                                   (incident_id,)).fetchone()
                if not row:
                    raise ApiError(404, "not_found", "このインシデントは無い")
                if row["status"] == "merged":
                    raise ApiError(409, "incident_merged", "このインシデントは別のインシデントにまとめられている")
                if row["status"] == "closed":
                    raise ApiError(409, "illegal_transition", "閉じたインシデントの確定は取り消せない")
                if row["confirmed_cause"] is None:
                    raise ApiError(409, "not_confirmed", "このインシデントの原因は確定していない")
                conn.execute(
                    """UPDATE incident SET confirmed_cause=NULL, confirmed_by=NULL, updated_at=now(),
                              status = CASE WHEN status = 'confirmed' THEN 'open' ELSE status END
                       WHERE incident_id=%s""", (incident_id,))
                conn.execute("UPDATE cause_feedback SET superseded_at = now() WHERE incident_id=%s"
                             " AND superseded_at IS NULL", (incident_id,))
                incident_docs.sync(conn, [incident_id])
                disputes.withdraw(conn, incident_id)
                audit.write(conn, actor=p.user_id, roles=p.roles, event="incident_confirm_withdrawn",
                            outcome="allowed", object_type="incident", object_id=incident_id,
                            detail={"withdrawn": row["confirmed_cause"], "reason": body.reason})
                return 200, T.incident_view(conn, p, incident_id)

        return idempotent(deps, request, p, body.model_dump(), run)

    @r.post("/incidents/{incident_id}/close")
    def close(request: Request, p: P, incident_id: IncidentId, body: CloseIn) -> JSONResponse:
        """人がインシデントを閉じる。是正済み(mitigated)からは `remediated`、是正せずに(open / confirmed / cleared
        から)閉じるのは `no_action`(誤検知、対処の要らないもの)。動いている是正があるうちは閉じない。"""
        enforce(p, "incident.close", object_type="incident", object_id=incident_id)

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                row = conn.execute("SELECT status FROM incident WHERE incident_id=%s FOR UPDATE",
                                   (incident_id,)).fetchone()
                if not row:
                    raise ApiError(404, "not_found", "このインシデントは無い")
                if row["status"] == "merged":
                    raise ApiError(409, "incident_merged", "このインシデントは別のインシデントにまとめられている")
                if row["status"] == "closed":
                    raise ApiError(409, "illegal_transition", "このインシデントは既に閉じている")
                busy = conn.execute(
                    """SELECT count(*) AS n FROM adjustment WHERE incident_id=%s
                         AND (status IN ('proposed','approved','executed')
                              OR params #>> '{_reversal,state}' IN ('requested','approved'))""",
                    (incident_id,)).fetchone()["n"]
                if busy:
                    raise ApiError(409, "adjustment_in_progress", "このインシデントには、終わっていない是正がある")
                resolution = "remediated" if row["status"] == "mitigated" else "no_action"
                note = deps.guard.redact(body.note)
                conn.execute(
                    """UPDATE incident SET status='closed', closed_at=now(), closed_by=%s, close_resolution=%s,
                              close_note=%s, updated_at=now() WHERE incident_id=%s""",
                    (p.user_id, resolution, note, incident_id))
                incident_docs.sync(conn, [incident_id])
                audit.write(conn, actor=p.user_id, roles=p.roles, event="incident_closed", outcome="allowed",
                            object_type="incident", object_id=incident_id,
                            detail={"from_status": row["status"], "resolution": resolution, "note": note})
                return 200, T.incident_view(conn, p, incident_id)

        return idempotent(deps, request, p, body.model_dump(), run)

    @r.post("/incidents/{incident_id}/merge")
    def merge(request: Request, p: P, incident_id: IncidentId, body: MergeIn) -> JSONResponse:
        """このインシデントを `into` にまとめる(同じ件だと人が判断した)。検知はこの判断を次のまとめ直しでも守る。"""
        from racopilot.detector.bundling import BUNDLE_LOCK_KEY, merge_incidents

        enforce(p, "incident.merge", object_type="incident", object_id=incident_id)
        if body.into == incident_id:
            raise ApiError(422, "validation_error", "まとめ先が同じインシデント")

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                # 検知のまとめ直しと同時に動かさない。まとめ直しは1〜2分かかることがあるので、待たずに断る
                if not conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (BUNDLE_LOCK_KEY,)).fetchone()["ok"]:
                    raise ApiError(409, "bundling_in_progress", "検知がまとめ直しをしている。少し待って送り直す")
                found = {r["incident_id"]: r["status"] for r in conn.execute(
                    "SELECT incident_id, status FROM incident WHERE incident_id = ANY(%s) ORDER BY incident_id FOR UPDATE",
                    ([incident_id, body.into],))}
                if len(found) < 2:
                    raise ApiError(404, "not_found", "このインシデントか、まとめ先が無い")
                for iid in (incident_id, body.into):
                    if found[iid] not in ("open", "confirmed", "cleared"):
                        raise ApiError(409, "illegal_transition",
                                       f"{found[iid]} のインシデントはまとめられない(open・confirmed・cleared だけ)")
                busy = conn.execute(
                    """SELECT count(*) AS n FROM adjustment WHERE incident_id=%s
                         AND (status IN ('proposed','approved','executed')
                              OR params #>> '{_reversal,state}' IN ('requested','approved'))""",
                    (incident_id,)).fetchone()["n"]
                if busy:
                    raise ApiError(409, "adjustment_in_progress", "このインシデントには、終わっていない是正がある")
                moved = merge_incidents(conn, deps.analytics, incident_id, body.into, by=p.user_id,
                                        reason=deps.guard.redact(body.reason))
                audit.write(conn, actor=p.user_id, roles=p.roles, event="incident_merged", outcome="allowed",
                            object_type="incident", object_id=incident_id,
                            detail={"into": body.into, "alarms_moved": moved, "reason": body.reason})
                return 200, T.incident_view(conn, p, body.into)

        return idempotent(deps, request, p, body.model_dump(), run)

    @r.post("/incidents/{incident_id}/split")
    def split(request: Request, p: P, incident_id: IncidentId, body: SplitIn) -> JSONResponse:
        """このインシデントから、条件(検査、場所の値)に合うアラームを別のインシデントに分ける。検知はこの判断を守る。"""
        from racopilot.detector.bundling import BUNDLE_LOCK_KEY, split_incident

        enforce(p, "incident.merge", object_type="incident", object_id=incident_id)
        match = {k: v for k, v in (("control", body.control), ("dims", body.dims)) if v}

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                if not conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (BUNDLE_LOCK_KEY,)).fetchone()["ok"]:
                    raise ApiError(409, "bundling_in_progress", "検知がまとめ直しをしている。少し待って送り直す")
                row = conn.execute("SELECT status FROM incident WHERE incident_id=%s FOR UPDATE",
                                   (incident_id,)).fetchone()
                if not row:
                    raise ApiError(404, "not_found", "このインシデントは無い")
                if row["status"] not in ("open", "confirmed"):
                    raise ApiError(409, "illegal_transition",
                                   f"{row['status']} のインシデントは分けられない(open・confirmed だけ)")
                busy = conn.execute(
                    """SELECT count(*) AS n FROM adjustment WHERE incident_id=%s
                         AND (status IN ('proposed','approved','executed')
                              OR params #>> '{_reversal,state}' IN ('requested','approved'))""",
                    (incident_id,)).fetchone()["n"]
                if busy:
                    raise ApiError(409, "adjustment_in_progress", "このインシデントには、終わっていない是正がある")
                try:
                    new_id, moved = split_incident(conn, deps.analytics, incident_id, match, by=p.user_id,
                                                   reason=deps.guard.redact(body.reason))
                except ValueError as exc:
                    code = str(exc)
                    raise ApiError(422, code, "条件に合う開いたアラームが無い" if code == "no_matching_alarms"
                                   else "全部のアラームが条件に合う(分けると元が空になる)") from None
                audit.write(conn, actor=p.user_id, roles=p.roles, event="incident_split", outcome="allowed",
                            object_type="incident", object_id=incident_id,
                            detail={"into": new_id, "match": match, "alarms_moved": moved, "reason": body.reason})
                return 200, {"from": T.incident_view(conn, p, incident_id), "into": T.incident_view(conn, p, new_id)}

        return idempotent(deps, request, p, body.model_dump(), run)

    @r.post("/incidents/{incident_id}/restricted-notes")
    def add_restricted_note(request: Request, p: P, incident_id: IncidentId, body: NoteIn) -> JSONResponse:
        """不正調査のメモに1件足す(追記だけ。ほかの人の書いた分は書き換えない)。`fraud_investigator` だけ。

        検索の文書(`fraud:<incident_id>`、restricted)も書き直し、索引に入れ直させる。"""
        enforce(p, "incident.restricted_notes", object_type="incident", object_id=incident_id)

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                row = conn.execute("SELECT status, title, signature, restricted_notes FROM incident"
                                   " WHERE incident_id=%s FOR UPDATE", (incident_id,)).fetchone()
                if not row:
                    raise ApiError(404, "not_found", "このインシデントは無い")
                if row["status"] == "merged":
                    raise ApiError(409, "incident_merged", "このインシデントは別のインシデントにまとめられている")
                now = datetime.now(timezone.utc)
                entry = f"[{now:%Y-%m-%dT%H:%MZ} {p.user_id}] {deps.guard.redact(body.text)}"
                notes = f"{row['restricted_notes']}\n\n{entry}" if row["restricted_notes"] else entry
                conn.execute("UPDATE incident SET restricted_notes=%s, updated_at=now() WHERE incident_id=%s",
                             (notes, incident_id))
                sig = {x.get("column"): x.get("value") for x in row["signature"] or []}
                conn.execute(
                    """INSERT INTO document (doc_id, kind, title, body, plan, circle, doc_date, source_ref, restricted)
                       VALUES (%s, 'fraud_note', %s, %s, %s, %s, %s, %s, true)
                       ON CONFLICT (doc_id) DO UPDATE SET kind = 'fraud_note', title = EXCLUDED.title,
                           body = EXCLUDED.body, doc_date = EXCLUDED.doc_date, restricted = true, indexed_at = NULL""",
                    (f"fraud:{incident_id}", f"Investigation note {incident_id}: {row['title']}"[:200], notes,
                     sig.get("tariff_id"), sig.get("circle"), now.date(), f"fraud note {incident_id}"))
                # 中身は監査記録に書かない(監査記録を読む人は、不正調査のメモを読む権限を持たない)
                audit.write(conn, actor=p.user_id, roles=p.roles, event="restricted_note_added", outcome="allowed",
                            object_type="incident", object_id=incident_id, detail={"length": len(entry)})
                return 200, {"incident_id": incident_id, "restricted_notes": notes}

        return idempotent(deps, request, p, body.model_dump(), run)

    @r.get("/incidents/{incident_id}/impact")
    def impact(p: P, incident_id: IncidentId, top: int = Query(20, ge=0, le=200)) -> dict[str, Any]:
        enforce(p, "impact.read", object_type="incident", object_id=incident_id)
        with deps.pool.connection() as conn:
            row = conn.execute("SELECT impact, status FROM incident WHERE incident_id=%s", (incident_id,)).fetchone()
            if not row:
                raise ApiError(404, "not_found", "このインシデントは無い")
            scopes = incident_scopes(conn, incident_id)
        live = deps.analytics.impact(scopes) if scopes else None
        affected = deps.analytics.affected_subscribers(scopes) if scopes and top else []
        return {"incident_id": incident_id, "status": row["status"], "stored": row["impact"] or {}, "live": live,
                "affected_total": len(affected), "top_subscribers": affected[:top],
                "computed_at": datetime.now(timezone.utc)}

    @r.get("/incidents/{incident_id}/affected")
    def affected(p: P, incident_id: IncidentId, after: str | None = Query(None, pattern=SUB_TOKEN_PATTERN),
                 limit: int = Query(500, ge=1, le=5000), order: Literal["token", "amount"] = "token",
                 after_amount: Decimal | None = Query(None, ge=0, max_digits=16, decimal_places=2)) -> dict[str, Any]:
        """影響を受けた加入者の全員を、ページ送りでたどる(`next_after` が null になるまで)。

        `/impact` の `top_subscribers` は取りすぎの大きい順の上位だけ。全員を特定するのはこちら。
        `order=token`(既定)はトークンの順で、書き出しのための読み方(読む間に額が変わっても抜けも重なりも無い)。
        `order=amount` は取りすぎの大きい順で、続きは `after` と `after_amount`(どちらも前のページの最後の人)。"""
        enforce(p, "impact.read", object_type="incident", object_id=incident_id)
        with deps.pool.connection() as conn:
            row = conn.execute("SELECT status FROM incident WHERE incident_id=%s", (incident_id,)).fetchone()
            if not row:
                raise ApiError(404, "not_found", "このインシデントは無い")
            scopes = incident_scopes(conn, incident_id)
        if order == "amount" and (after is None) != (after_amount is None):
            raise ApiError(422, "invalid_cursor", "額の順の続きは after と after_amount の両方で指す")
        by_amount = order == "amount"
        items = (deps.analytics.affected_page(scopes, after, limit, by_amount=by_amount, after_amount=after_amount)
                 if scopes else [])
        total = deps.analytics.impact(scopes)["subscribers"] if scopes else 0
        more = len(items) == limit
        return {"incident_id": incident_id, "status": row["status"], "total": total, "items": items,
                "order": order, "next_after": items[-1]["sub_token"] if more else None,
                "next_after_amount": items[-1]["amount_over"] if more and by_amount else None}

    @r.get("/degree/watches")
    def degree_watches(p: P) -> dict[str, Any]:
        """程度側で見るものの一覧(見るもの、軸、物差し)。"""
        from racopilot.degree import tables as degree

        enforce(p, "degree.read")
        return {"watches": degree.watches(), "bases": list(degree.BASES)}

    @r.get("/degree/tables")
    def degree_tables(p: P, end: datetime | None = None, width_minutes: int = Query(60, ge=1, le=7 * 24 * 60),
                      as_of: datetime | None = None, watch: str | None = Query(None, pattern=r"^[a-z_]{1,32}$"),
                      measure: str | None = Query(None, pattern=r"^[a-z_]{1,32}$"),
                      axis: str | None = Query(None, pattern=r"^[a-z_]{1,32}$"),
                      rank_by: Literal["day", "week"] | None = None,
                      limit: int = Query(20, ge=1, le=500)) -> dict[str, Any]:
        """見るもの × 軸 ごとに、指定した幅で過去と比べて並べた表。線は引かない。

        `end` の既定はいま。`as_of`(いつの時点で分かっていた分で比べるか)の既定は `end`。
        見張りのエージェントも同じ入口を使う。"""
        enforce(p, "degree.read")
        now = datetime.now(timezone.utc)
        end = _utc(end) if end else now
        try:
            return deps.analytics.degree_tables(end=end, width=timedelta(minutes=width_minutes),
                                                as_of=_utc(as_of) if as_of else end, watch=watch, measure=measure,
                                                axis=axis, rank_by=rank_by, limit=limit)
        except ValueError as exc:
            raise ApiError(422, "validation_error", str(exc)) from None

    # ------------------------------------------------------------------ 加入者

    def _period(date_from: date | None, date_to: date | None) -> tuple[datetime, datetime]:
        try:
            return T.period(deps.analytics, date_from, date_to)
        except T.ToolInputError as exc:
            raise ApiError(422, "validation_error", str(exc)) from None

    @r.get("/subscribers/{sub_token}/bill")
    def bill(p: P, sub_token: SubToken, date_from: date | None = None, date_to: date | None = None,
             rows: int = Query(200, ge=0, le=1000)) -> dict[str, Any]:
        stored = deps.analytics.subscriber_circle(sub_token)
        enforce_subscriber(p, "subscriber.bill", sub_token, stored)
        if stored is None:
            raise ApiError(404, "not_found", "この加入者の記録が無い")
        start, end = _period(date_from, date_to)
        facts = T.bill_facts(p, deps.analytics, sub_token, start, end, detail_rows=rows)
        facts.pop("_usage_by_id")
        facts["circle"] = stored
        with deps.pool.connection() as conn:
            facts["credits"] = adjust.credits_of(conn, sub_token)
            facts["complaints"] = disputes.for_subscriber(conn, sub_token)
        return facts

    @r.get("/subscribers/{sub_token}/recharges")
    def recharges(p: P, sub_token: SubToken, date_from: date | None = None,
                  date_to: date | None = None) -> dict[str, Any]:
        """チャージの状況だけ。partner / retail には、自分の経路の分だけを返す。"""
        enforce_subscriber(p, "subscriber.recharge", sub_token, deps.analytics.subscriber_circle(sub_token))
        start, end = _period(date_from, date_to)
        ctx = T.ToolContext(principal=p, pool=deps.pool, analytics=deps.analytics, search=deps.search,
                            scope_type="subscriber", scope_id=sub_token)
        out = T.recharge_facts(ctx, sub_token, start, end)
        for x in [*out["recharges"], *out.get("findings", [])]:
            x.pop("cite", None)
        return out

    @r.post("/subscribers/{sub_token}/explain")
    def explain(request: Request, p: P, sub_token: SubToken, body: ExplainIn) -> JSONResponse:
        stored = deps.analytics.subscriber_circle(sub_token)
        enforce_subscriber(p, "subscriber.bill", sub_token, stored)
        if stored is None:
            raise ApiError(404, "not_found", "この加入者の記録が無い")
        start, end = _period(body.date_from, body.date_to)

        def run() -> tuple[int, Any]:
            session_id = body.session_id
            if session_id is None:
                session_id = deps.engine.create_session(p, "subscriber", sub_token)["session_id"]
            else:
                sess = _session(p, session_id)
                if sess["scope_type"] != "subscriber" or sess["scope_id"] != sub_token:
                    raise ApiError(409, "session_scope_mismatch", "この会話は別の案件に結び付いている")
            last_day = (end - timedelta(seconds=1)).date()
            question = (
                f"Explain the charges of subscriber {sub_token} from {start.date()} to {last_day}: what was "
                "charged for which usage under which tariff, the recharges, and anything the reconciliation "
                "controls flagged. Cite the tariff (its rate card or clauses) and the record ids. Recommend a resolution "
                "if something was charged wrongly.")
            if body.question:
                question += "\nThe agent's question: " + body.question
            result = deps.engine.run_turn(p, session_id, question, purpose="bill_explain",
                                          period=(start.date(), last_day)).as_dict()
            facts = T.bill_facts(p, deps.analytics, sub_token, start, end)
            result["bill"] = {"period": facts["period"], "totals": facts["totals"],
                              "usage_summary": facts["usage_summary"], "findings": facts["findings"][:50]}
            return 200, result

        return idempotent(deps, request, p, body.model_dump(), run)

    # ------------------------------------------------------------------ 検索、料金

    @r.get("/search")
    def search(p: P, q: str = Query(min_length=2, max_length=300),
               kind: Literal["tariff_clause", "complaint", "incident", "fraud_note"] | None = None,
               plan: str | None = Query(None, pattern=r"^[A-Za-z0-9_.-]{1,32}$"),
               circle: str | None = Query(None, pattern=r"^CIRCLE\d{2}$"),
               date_from: date | None = None, date_to: date | None = None,
               limit: int = Query(10, ge=1, le=50)) -> dict[str, Any]:
        enforce(p, "search.read")
        hits = deps.guard.scan(q)
        if hits:      # 検索の語に平文の番号などを入れさせない(索引にも記録にも平文は無いので、当たらない)
            audit.write_now(deps.pool, actor=p.user_id, roles=p.roles, event="leakage_blocked", outcome="denied",
                            detail={"where": "search_query", "kinds": {h.kind: h.count for h in hits}})
            raise ApiError(422, "clear_identifier_in_query", "検索の語に、マスクされていない識別子らしいものがある。トークンで指定する")
        if date_from and date_to and date_from > date_to:
            raise ApiError(422, "validation_error", "date_from は date_to 以前にする")
        out = search_for(p, deps.search, deps.pool, q, kinds=[kind] if kind else None, plan=plan, circle=circle,
                         date_from=date_from, date_to=date_to, limit=limit)
        return {"mode": out["mode"], "results": [
            {"doc_id": x["doc_id"], "kind": x.get("kind"), "title": x.get("title"),
             "snippet": (x.get("body") or x.get("snippet") or "")[:400], "plan": x.get("plan"),
             "circle": x.get("circle"), "doc_date": x.get("doc_date"), "source_ref": x.get("source_ref"),
             "score": x.get("score")} for x in out["results"]]}

    @r.get("/tariffs/changes")
    def tariff_changes(p: P, days: int = Query(7, ge=1, le=90)) -> dict[str, Any]:
        enforce(p, "tariff.read")
        as_of = max(T.reference_time(deps.analytics), datetime.now(timezone.utc))
        with deps.pool.connection() as conn:
            rows = T.tariff_changes(conn, days, as_of)
        return {"days": days, "as_of": as_of, "changes": rows}

    @r.get("/tariffs/{tariff_id}/document")
    def tariff_document(p: P, tariff_id: Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,32}$")],
                        version: str | None = Query(None, pattern=r"^[A-Za-z0-9_.-]{1,32}$"),
                        at: date | None = None) -> dict[str, Any]:
        """タリフ文書の全文(料金表と条項を、取り込んだ文書の順に)。`version` か、`at` の日に効いていた版。省けば最新。"""
        enforce(p, "tariff.read", object_type="tariff", object_id=tariff_id)
        if version and at:
            raise ApiError(422, "validation_error", "version と at は片方だけ")
        with deps.pool.connection() as conn:
            versions = conn.execute(
                """SELECT c.version, t.doc_version, t.effective_from, t.name, t.source_doc, t.circles, t.pack_price,
                          t.rates, t.zero_rated_groups
                   FROM tariff_change c JOIN tariff t
                     ON t.tariff_id = c.tariff_id AND t.doc_version = COALESCE(c.detail ->> 'doc_version', c.version)
                   WHERE c.tariff_id = %s AND c.kind = 'document' ORDER BY t.effective_from, c.version""",
                (tariff_id,)).fetchall()
            if version:
                chosen = next((v for v in versions if v["version"] == version), None)
            elif at:
                end_of_day = datetime.combine(at + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
                chosen = next((v for v in reversed(versions) if v["effective_from"] < end_of_day), None)
            else:
                chosen = versions[-1] if versions else None
            if chosen is None:
                raise ApiError(404, "not_found", "このタリフの、その版の文書は無い")
            sections = conn.execute(
                """SELECT doc_id, title, body, source_ref FROM document
                   WHERE kind = 'tariff_clause' AND doc_id LIKE %s ORDER BY doc_id""",
                (f"tariff:{tariff_id}:v{chosen['version']}:%",)).fetchall()

        def order(s: dict[str, Any]) -> tuple:
            part = s["doc_id"].rsplit(":", 1)[1]           # rates が先、条項は番号の順
            if part == "rates":
                return (0, ())
            return (1, tuple(int(x) if x.isdigit() else x for x in part.lstrip("c").split(".")))

        return {"tariff_id": tariff_id, "version": chosen["version"], "doc_version": chosen["doc_version"],
                "name": chosen["name"], "effective_from": chosen["effective_from"], "source_doc": chosen["source_doc"],
                "circles": chosen["circles"], "pack_price": float(chosen["pack_price"])
                if chosen["pack_price"] is not None else None,
                "rates": chosen["rates"], "zero_rated_groups": chosen["zero_rated_groups"],
                "sections": sorted(sections, key=order),
                "versions": [{"version": v["version"], "effective_from": v["effective_from"]} for v in versions]}

    # ------------------------------------------------------------------ 是正

    def _workflow(fn) -> tuple[int, Any]:
        try:
            with deps.pool.connection() as conn:
                return fn(conn)
        except adjust.WorkflowError as exc:
            raise ApiError(exc.status, exc.code, exc.message) from None

    @r.post("/adjustments")
    def propose(request: Request, p: P, body: AdjustmentIn) -> JSONResponse:
        enforce(p, "adjustment.propose")
        proposal = adjust.Proposal(
            kind=body.kind, scope=body.scope, reason=body.reason, rollback_plan=body.rollback_plan,
            evidence=[e.model_dump() for e in body.evidence], sub_token=body.sub_token,
            incident_id=body.incident_id, amount=body.amount, amount_mode=body.amount_mode,
            tariff_id=body.tariff_id, to_version=body.to_version, partner_id=body.partner_id,
            usage_date=body.usage_date, separate=body.separate)
        return idempotent(deps, request, p, body.model_dump(),
                          lambda: _workflow(lambda conn: (201, adjust.propose(conn, p, proposal, deps.analytics))))

    @r.get("/incidents/{incident_id}/credit-preview")
    def credit_preview(p: P, incident_id: IncidentId, amount_mode: Literal["fixed", "overcharged"] = "fixed",
                       amount: Decimal | None = Query(None, gt=0, le=100000, decimal_places=2)) -> dict[str, Any]:
        """一括の補償を提案する前に、実際の対象(取りすぎた加入者)の人数と合計を、提案と同じ計算で数える。"""
        return _workflow(lambda conn: (200, adjust.preview_bulk_credit(conn, p, deps.analytics, incident_id,
                                                                       amount_mode, amount)))[1]

    @r.get("/adjustments")
    def adjustments(p: P, status: ADJ_STATUSES | None = None,
                    incident_id: str | None = Query(None, pattern=ID_PATTERN),
                    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=100000)) -> dict[str, Any]:
        with deps.pool.connection() as conn:
            return {"items": adjust.list_for(conn, p, status, incident_id, limit, offset),
                    "limit": limit, "offset": offset}

    @r.get("/adjustments/{adjustment_id}")
    def adjustment(p: P, adjustment_id: Uuid, items: int = Query(100, ge=0, le=1000)) -> dict[str, Any]:
        return _workflow(lambda conn: (200, adjust.get_for(conn, p, adjustment_id, with_items=items)))[1]

    @r.get("/adjustments/{adjustment_id}/items")
    def adjustment_items(p: P, adjustment_id: Uuid, after: str | None = Query(None, pattern=SUB_TOKEN_PATTERN),
                         limit: int = Query(1000, ge=1, le=5000),
                         state: Literal["pending", "done", "failed", "held", "reversed"] | None = None) -> dict[str, Any]:
        """是正の対象の全員を、トークンの順にページ送りでたどる(`next_after` が null になるまで)。"""
        return _workflow(lambda conn: (200, adjust.items_for(conn, p, adjustment_id, after, limit, state)))[1]

    @r.post("/adjustments/{adjustment_id}/approve")
    def approve(request: Request, p: P, adjustment_id: Uuid, body: DecisionIn) -> JSONResponse:
        """承認がそろうと `approved` になる。実行は、ストアの通知を受けた executor がする。"""
        enforce(p, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
        return idempotent(deps, request, p, body.model_dump(), lambda: _workflow(
            lambda conn: (200, adjust.approve(conn, p, adjustment_id, body.comment))))

    @r.post("/adjustments/{adjustment_id}/reject")
    def reject(request: Request, p: P, adjustment_id: Uuid, body: DecisionIn) -> JSONResponse:
        enforce(p, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
        return idempotent(deps, request, p, body.model_dump(), lambda: _workflow(
            lambda conn: (200, adjust.reject(conn, p, adjustment_id, body.comment))))

    def _workflow_action(request: Request, p: Principal, body: Any, status: int, fn) -> JSONResponse:
        return idempotent(deps, request, p, body.model_dump(), lambda: _workflow(lambda conn: (status, fn(conn))))

    @r.post("/adjustments/{adjustment_id}/reverse")
    def reverse(request: Request, p: P, adjustment_id: Uuid,
                body: ReverseIn) -> JSONResponse:
        """取り消しの依頼。これだけでは何も動かない(承認は /reverse/approve)。"""
        enforce(p, "adjustment.reverse", object_type="adjustment", object_id=adjustment_id)
        return _workflow_action(request, p, body, 202,
                                lambda conn: adjust.request_reversal(conn, p, adjustment_id, body.reason))

    @r.post("/adjustments/{adjustment_id}/reverse/approve")
    def reverse_approve(request: Request, p: P, adjustment_id: Uuid,
                        body: DecisionIn) -> JSONResponse:
        enforce(p, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
        return _workflow_action(request, p, body, 200,
                                lambda conn: adjust.approve_reversal(conn, p, adjustment_id, body.comment))

    @r.post("/adjustments/{adjustment_id}/reverse/reject")
    def reverse_reject(request: Request, p: P, adjustment_id: Uuid,
                       body: DecisionIn) -> JSONResponse:
        enforce(p, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
        return _workflow_action(request, p, body, 200,
                                lambda conn: adjust.reject_reversal(conn, p, adjustment_id, body.comment))

    @r.post("/adjustments/{adjustment_id}/retry")
    def retry(request: Request, p: P, adjustment_id: Uuid,
              body: DecisionIn) -> JSONResponse:
        """失敗した対象を、もう一度 executor に送らせる(承認の役割を持つ人だけ)。"""
        enforce(p, "adjustment.approve", object_type="adjustment", object_id=adjustment_id)
        return _workflow_action(request, p, body, 202,
                                lambda conn: adjust.retry(conn, p, adjustment_id, body.comment))

    # ------------------------------------------------------------------ マスクの解除

    @r.post("/unmask")
    def unmask(request: Request, p: P, body: UnmaskIn) -> JSONResponse:
        """権限(unmask)と理由が要る。成功も失敗も、毎回、監査記録に残す。応答はストアに残さない。"""
        deny = {"event": "unmask"}
        if not p.has("unmask"):
            raise Denied("unmask", "entitlement_missing", "token", body.token, deny)
        if SUB_TOKEN_RE.match(body.token):
            # 解除できるのは、請求を読める相手だけ(partner / retail は、unmask を持っていても加入者を解除できない)
            if not p.has("subscriber.bill"):
                raise Denied("unmask", "outside_role_scope", "token", body.token, deny)
            try:
                enforce_subscriber(p, "unmask", body.token, deps.analytics.subscriber_circle(body.token))
            except Denied as exc:
                raise Denied("unmask", exc.reason, "token", body.token, deny) from None
        elif not p.has("incident.read"):       # 加入者でないトークン(装置、セル、IMSI など)は、インシデントを読める役割だけ
            raise Denied("unmask", "token_kind_not_allowed", "token", body.token, deny)
        if deps.vault is None:
            raise ApiError(503, "vault_unavailable", "保管庫につながっていない")

        def run() -> tuple[int, Any]:
            try:
                found = deps.vault.unmask(body.token)
            except VaultUnavailable as exc:      # 保管庫に届かない。試みたことは監査記録に残す
                audit.write_now(deps.pool, actor=p.user_id, roles=p.roles, event="unmask", outcome="error",
                                object_type="token", object_id=body.token,
                                detail={"reason": body.reason, "result": "vault_unavailable", "kind": exc.kind})
                raise ApiError(503, "vault_unavailable", "保管庫に届かない") from None
            if found is None:
                audit.write_now(deps.pool, actor=p.user_id, roles=p.roles, event="unmask", outcome="error",
                                object_type="token", object_id=body.token,
                                detail={"reason": body.reason, "result": "unknown_token"})
                raise ApiError(404, "not_found", "このトークンは保管庫に無い")
            # 監査記録を書けなければ、値は返さない
            audit.write_now(deps.pool, actor=p.user_id, roles=p.roles, event="unmask", outcome="allowed",
                            object_type="token", object_id=body.token,
                            detail={"reason": body.reason, "kind": found.get("kind")})
            return 200, {"token": body.token, "kind": found.get("kind"), "value": found.get("value")}

        return idempotent(deps, request, p, body.model_dump(), run, store_response=False)

    # ------------------------------------------------------------------ copilot

    def _session(p: Principal, session_id: str) -> dict[str, Any]:
        try:
            return deps.engine.load_session(p, session_id)
        except LookupError:
            raise ApiError(404, "not_found", "この会話は無い") from None

    @r.post("/copilot/sessions")
    def copilot_session(request: Request, p: P, body: CopilotSessionIn) -> JSONResponse:
        if body.scope_type == "subscriber" and not SUB_TOKEN_RE.match(body.scope_id):
            raise ApiError(422, "validation_error", "scope_id は加入者のトークンにする")
        deps.engine.authorize_scope(p, body.scope_type, body.scope_id)

        def run() -> tuple[int, Any]:
            try:
                return 201, deps.engine.create_session(p, body.scope_type, body.scope_id)
            except LookupError:
                raise ApiError(404, "not_found", "このインシデントは無い") from None

        return idempotent(deps, request, p, body.model_dump(), run)

    @r.get("/copilot/sessions/{session_id}")
    def copilot_history(p: P, session_id: Uuid, context: bool = False) -> dict[str, Any]:
        _session(p, session_id)
        return deps.engine.history(p, session_id, context=context)

    @r.post("/copilot/sessions/{session_id}/messages")
    async def copilot_message(request: Request, p: P, session_id: Uuid, body: CopilotMessageIn) -> JSONResponse:
        """1つの答えに LLM を何度か呼び、数秒〜十数秒かかる。画面のほかの要求と同じスレッドの枠(既定 40)で動かすと、
        copilot が同時に多く使われたときに、ほかの要求がスレッドを待つ(50 人の負荷試験で一覧が最大 4.3 秒待った)。
        専用の枠(`COPILOT_CONCURRENCY`、既定 32)で動かし、超えた分は copilot の中で順番を待たせる。"""
        def work() -> JSONResponse:
            _session(p, session_id)
            return idempotent(deps, request, p, body.model_dump(),
                              lambda: (200, deps.engine.run_turn(p, session_id, body.message).as_dict()))

        return await anyio.to_thread.run_sync(work, limiter=copilot_limiter)

    # ------------------------------------------------------------------ 監査、管理、運用

    @r.get("/audit")
    def audit_list(p: P, event: str | None = Query(None, pattern=r"^[a-z_]{1,40}$"),
                   actor: str | None = Query(None, pattern=r"^[A-Za-z0-9_.:-]{1,64}$"),
                   outcome: Literal["allowed", "denied", "error"] | None = None,
                   object_id: str | None = Query(None, max_length=100),
                   trace_id: str | None = Query(None, pattern=r"^[0-9a-f]{32}$"),
                   before_seq: int | None = Query(None, ge=1), limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
        enforce(p, "audit.read")
        where, args = ["true"], []
        for col, val in (("event", event), ("actor", actor), ("outcome", outcome), ("object_id", object_id),
                         ("trace_id", trace_id)):
            if val is not None:
                where.append(f"{col} = %s"); args.append(val)        # noqa: E702
        if before_seq is not None:
            where.append("seq < %s"); args.append(before_seq)        # noqa: E702
        with deps.pool.connection() as conn:
            rows = conn.execute(
                f"""SELECT seq, at, actor, actor_roles, event, outcome, object_type, object_id, detail, trace_id,
                           row_hash FROM audit_log WHERE {' AND '.join(where)} ORDER BY seq DESC LIMIT %s""",  # noqa: S608
                (*args, limit)).fetchall()
        audit.write_now(deps.pool, actor=p.user_id, roles=p.roles, event="audit_viewed", outcome="allowed",
                        object_type="audit_log", detail={"filters": {k: v for k, v in (
                            ("event", event), ("actor", actor), ("outcome", outcome), ("object_id", object_id),
                            ("trace_id", trace_id), ("before_seq", before_seq)) if v is not None}, "rows": len(rows)})
        return {"items": rows, "next_before_seq": rows[-1]["seq"] if len(rows) == limit else None}

    @r.get("/audit/verify")
    def audit_verify(p: P, anchor_seq: int | None = Query(None, ge=1),
                     anchor_hash: str | None = Query(None, pattern=r"^[0-9a-f]{64}$")) -> dict[str, Any]:
        """鎖を先頭から確かめる。`anchor_seq` と `anchor_hash`(ログに出ていた控え)を渡すと、その行が残っているかも見る。"""
        enforce(p, "audit.read")
        if (anchor_seq is None) != (anchor_hash is None):
            raise ApiError(422, "validation_error", "anchor_seq と anchor_hash は両方渡す")
        with deps.pool.connection() as conn:
            out = audit.verify_chain(conn, anchor_seq, anchor_hash)
        audit.write_now(deps.pool, actor=p.user_id, roles=p.roles, event="audit_viewed", outcome="allowed",
                        object_type="audit_log", detail={"action": "verify", "ok": out["ok"],
                                                         "head_seq": out["head_seq"], "anchor_ok": out["anchor_ok"]})
        return out

    @r.post("/admin/users/{user_id}/roles")
    def grant_role(request: Request, p: P, user_id: UserId, body: RoleIn) -> JSONResponse:
        enforce(p, "role.manage", object_type="user", object_id=user_id)

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                if not auth_service.grant_role(conn, p, user_id, body.role):
                    raise ApiError(404, "not_found", "この利用者はいない")
            return 200, {"user_id": user_id, "role": body.role, "granted": True}

        return idempotent(deps, request, p, body.model_dump(), run)

    @r.delete("/admin/users/{user_id}/roles/{role}")
    def revoke_role(request: Request, p: P, user_id: UserId,
                    role: Annotated[str, Path(pattern="^(" + "|".join(ROLES) + ")$")]) -> JSONResponse:
        enforce(p, "role.manage", object_type="user", object_id=user_id)

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                removed = auth_service.revoke_role(conn, p, user_id, role)
            return 200, {"user_id": user_id, "role": role, "revoked": removed}

        return idempotent(deps, request, p, {}, run)

    @r.post("/admin/users/{user_id}/revoke-sessions")
    def revoke_sessions(request: Request, p: P, user_id: UserId) -> JSONResponse:
        enforce(p, "role.manage", object_type="user", object_id=user_id)

        def run() -> tuple[int, Any]:
            with deps.pool.connection() as conn:
                return 200, {"user_id": user_id, "revoked_sessions": auth_service.revoke_sessions(conn, p, user_id)}

        return idempotent(deps, request, p, {}, run)

    @r.get("/ops/metrics")
    def ops_metrics(p: P, complaint_days: int = Query(7, ge=1, le=90)) -> dict[str, Any]:
        """運用の指標。苦情の量は、いま(届いている記録の最新の時刻と時計の遅いほう)までの `complaint_days` 日。"""
        enforce(p, "ops.metrics")
        as_of = max(T.reference_time(deps.analytics), datetime.now(timezone.utc))
        with deps.pool.connection() as conn:
            return metrics.collect(conn, complaint_days=complaint_days, as_of=as_of)

    @r.get("/live/stream")
    def live_stream(p: P, after: int | None = Query(None, ge=0)) -> StreamingResponse:
        """ライブの画面の出来事(1行1 JSON。racopilot.api.live、docs/contracts.md)。`after`: つなぎ直したときの続きの番号。"""
        enforce(p, "ops.metrics")
        if deps.live is None:
            raise ApiError(503, "live_unavailable", "ライブの出来事を読めない")
        feed = deps.live.start()
        # 途中の中継(nginx、caddy)に溜めさせない
        return StreamingResponse(feed.stream(after), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @r.get("/ops/traces/{trace_id}")
    def ops_trace(p: P, trace_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]) -> dict[str, Any]:
        """1つの trace id の足跡(API、copilot、LLM、executor)と、同じ trace id の監査記録・LLM の呼び出し。"""
        enforce(p, "ops.traces", object_type="trace", object_id=trace_id)
        with deps.pool.connection() as conn:
            spans = conn.execute(
                """SELECT span_id, parent, name, started_at, ended_at, attrs FROM trace_span
                   WHERE trace_id = %s ORDER BY started_at, span_id LIMIT 2000""", (trace_id,)).fetchall()
            # trace id は呼ぶ側が決められる値。監査記録の行は、監査記録を読める人(audit.read)にだけ返す
            may_see_audit = p.has("audit.read")
            events = conn.execute(
                """SELECT seq, at, actor, event, outcome, object_type, object_id FROM audit_log
                   WHERE trace_id = %s ORDER BY seq LIMIT 500""", (trace_id,)).fetchall() if may_see_audit else []
            calls = conn.execute(
                """SELECT call_id, at, purpose, model, input_tokens, output_tokens, cost_usd, latency_ms, outcome
                   FROM llm_call WHERE trace_id = %s ORDER BY call_id LIMIT 500""", (trace_id,)).fetchall()
        if not spans and not events and not calls:
            raise ApiError(404, "not_found", "この trace id の足跡は無い")
        out_spans = []
        for x in spans:
            attrs = dict(x["attrs"] or {})
            own_id = attrs.pop("span_id", None) or str(x["span_id"])
            duration = attrs.get("duration_ms")
            if duration is None and x["ended_at"] is not None:
                duration = int((x["ended_at"] - x["started_at"]).total_seconds() * 1000)
            out_spans.append({"span_id": own_id, "parent": x["parent"], "name": x["name"],
                              "started_at": x["started_at"], "ended_at": x["ended_at"], "duration_ms": duration,
                              "attrs": attrs})
        audit.write_now(deps.pool, actor=p.user_id, roles=p.roles, event="audit_viewed", outcome="allowed",
                        object_type="trace", object_id=trace_id,
                        detail={"spans": len(spans), "audit_rows": len(events) if may_see_audit else None})
        return {"trace_id": trace_id, "spans": out_spans, "audit": events if may_see_audit else None,
                "llm_calls": [{**c, "cost_usd": float(c["cost_usd"]) if c["cost_usd"] is not None else None}
                              for c in calls]}

    return r
