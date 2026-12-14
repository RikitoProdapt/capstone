"""API の土台。依存する部品の束、エラーの形、認証、冪等キー。"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb

from racopilot import audit, tracing
from racopilot.api.schemas import IDEMPOTENCY_KEY_PATTERN
from racopilot.auth import service as auth_service
from racopilot.auth.policy import Denied, Principal
from racopilot.copilot.guard import OutboundGuard

log = logging.getLogger("racopilot.api")
_KEY_RE = re.compile(IDEMPOTENCY_KEY_PATTERN)
STALE_RESERVATION_S = 120


@dataclass
class Deps:
    """API が使う部品。テストでは差し替える。"""
    pool: Any
    pg_dsn: str
    jwt_key: bytes
    analytics: Any
    search: Any
    vault: Any | None
    guard: OutboundGuard
    tracer: tracing.Tracer
    engine: Any
    executor: Any | None


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, fields: list[dict[str, str]] | None = None):
        super().__init__(code)
        self.status, self.code, self.message, self.fields = status, code, message, fields


def error_body(code: str, message: str, fields: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """エラーの形は1つ。対象の中身や入力の値は入れない。"""
    err: dict[str, Any] = {"code": code, "message": message, "trace_id": tracing.current_trace_id()}
    if fields:
        err["fields"] = fields
    return {"error": err}


def error_response(status: int, code: str, message: str, fields: list[dict[str, str]] | None = None,
                   headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(error_body(code, message, fields), status_code=status, headers=headers)


FORBIDDEN_MESSAGE = "この操作は許可されていない"


def audit_denied(deps: Deps, request: Request, principal: Principal | None, exc: Denied) -> None:
    """拒否を監査記録に残す。本体の処理とは別の接続で、すぐ確定する。"""
    extra = dict(exc.extra)
    event = extra.pop("event", "access_denied")
    route = request.scope.get("route")
    audit.write_now(
        deps.pool, actor=principal.user_id if principal else "anonymous",
        roles=principal.roles if principal else (), event=event, outcome="denied",
        object_type=exc.object_type, object_id=exc.object_id,
        detail={"permission": exc.permission, "reason": exc.reason, "method": request.method,
                "route": getattr(route, "path", None), **extra})


# --- 認証 ---

def current_principal(deps: Deps, request: Request) -> Principal:
    """リクエストごとに、セッション、利用者、役割を PostgreSQL で確かめ直す。結果は覚えておかない。"""
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    try:
        if scheme.lower() != "bearer" or not token.strip():
            raise auth_service.AuthError("missing_token")
        with deps.pool.connection() as conn:
            principal = auth_service.authenticate(conn, deps.jwt_key, token.strip())
    except auth_service.AuthError as exc:
        route = request.scope.get("route")
        audit.write_now(deps.pool, actor=exc.user_id or "anonymous", event="access_denied", outcome="denied",
                        detail={"reason": exc.reason, "method": request.method,
                                "route": getattr(route, "path", None)})
        raise ApiError(401, "unauthenticated", "ログインが必要") from None
    request.state.principal = principal
    return principal


# --- 冪等キー ---

def body_hash(method: str, body: Any) -> str:
    canonical = json.dumps(jsonable_encoder(body), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(f"{method}\n{canonical}".encode()).hexdigest()


def idempotency_key(request: Request) -> str:
    key = request.headers.get("idempotency-key")
    if not key:
        raise ApiError(400, "idempotency_key_required", "書き込みには Idempotency-Key ヘッダが要る")
    if not _KEY_RE.match(key):
        raise ApiError(400, "idempotency_key_invalid", "Idempotency-Key は英数字と ._:- の 8〜128 文字")
    return key


def idempotent(deps: Deps, request: Request, principal: Principal, body: Any,
               fn: Callable[[], tuple[int, Any]], *, store_response: bool = True) -> JSONResponse:
    """同じキー・同じ利用者・同じ経路・同じ本文なら、前の応答を返す。本文が違えば 409。

    呼ぶのは、認証と権限の判定が済んだあと(役割を外された利用者に、前の応答を返さないため)。
    `store_response=False` は、応答を置き場に残してはいけないもの(平文を返す unmask)。そのときは、
    同じキーでも毎回処理をやり直す(監査記録も毎回残る)。
    """
    key = idempotency_key(request)
    route = f"{request.method} {request.url.path}"
    digest = body_hash(request.method, body)
    with deps.pool.connection() as conn:
        inserted = conn.execute(
            """INSERT INTO idempotency_key (key, user_id, route, request_hash) VALUES (%s,%s,%s,%s)
               ON CONFLICT DO NOTHING RETURNING key""", (key, principal.user_id, route, digest)).fetchone()
        if not inserted:
            row = conn.execute(
                """SELECT request_hash, status_code, response, now() - created_at AS age FROM idempotency_key
                   WHERE key=%s AND user_id=%s AND route=%s FOR UPDATE""", (key, principal.user_id, route)).fetchone()
            if row is None:        # ちょうど消されたところ。もう一度送ってもらう
                raise ApiError(409, "idempotency_in_progress", "同じキーのリクエストを処理している")
            if row["request_hash"] != digest:
                raise ApiError(409, "idempotency_key_reused", "同じ Idempotency-Key が、別の内容で使われている")
            if row["status_code"] is not None and store_response:
                return JSONResponse(row["response"], status_code=row["status_code"],
                                    headers={"Idempotency-Replayed": "true"})
            if row["status_code"] is None and row["age"].total_seconds() < STALE_RESERVATION_S and store_response:
                raise ApiError(409, "idempotency_in_progress", "同じキーのリクエストを処理している")
            conn.execute("UPDATE idempotency_key SET created_at = now() WHERE key=%s AND user_id=%s AND route=%s",
                         (key, principal.user_id, route))
    try:
        status, payload = fn()
    except BaseException:
        # 失敗した処理は覚えない。同じキーでやり直せる
        with deps.pool.connection() as conn:
            conn.execute("DELETE FROM idempotency_key WHERE key=%s AND user_id=%s AND route=%s"
                         " AND status_code IS NULL", (key, principal.user_id, route))
        raise
    encoded = jsonable_encoder(payload)
    with deps.pool.connection() as conn:
        conn.execute(
            "UPDATE idempotency_key SET status_code=%s, response=%s WHERE key=%s AND user_id=%s AND route=%s",
            (status, Jsonb(encoded) if store_response else None, key, principal.user_id, route))
    return JSONResponse(encoded, status_code=status)
