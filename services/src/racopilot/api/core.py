"""API の土台。依存するコンポーネントの束、エラーの形、認証、冪等キー。"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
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
# 処理中の予約を「古い」とみなすまでの時間。いちばん長いリクエスト(copilot の1回の発言: 締め切り 90 秒 +
# LLM の1回の呼び出しの時間切れと再試行 + ツール)より十分に長くする。短いと、処理中の同じキーの再送が、
# 前の処理が終わる前にもう一度走ってしまう(提案が2つできる)。それまでの再送は 409 で待たせる。
STALE_RESERVATION_S = 900
UNAUTH_AUDIT_PER_WINDOW = 5
UNAUTH_AUDIT_WINDOW_S = 60.0


class BodyTooLarge(Exception):
    """本文が上限を超えた(読みながら数える。Content-Length が無い・うそでも効く)。"""


class DenialLimiter:
    """認証前の失敗(ログインの失敗、壊れたトークン)の監査記録を、送り元ごとに絞る。

    監査記録の書き込みは1本に並ぶので、認証なしで無制限に書かせると、記録をあふれさせ、ほかの書き込みを待たせられる。
    送り元ごとに、窓(60 秒)の中の最初の数件は1件ずつ書き、それを超えた分は数だけ数える。
    数えた分は、窓が変わって次に書く行の `suppressed_before` に入れる(消えるのは、プロセスが落ちたときの端数だけ)。
    """

    def __init__(self, per_window: int = UNAUTH_AUDIT_PER_WINDOW, window_s: float = UNAUTH_AUDIT_WINDOW_S,
                 max_keys: int = 10000):
        self._per, self._window, self._max = per_window, window_s, max_keys
        self._state: dict[str, list[float]] = {}      # 送り元 -> [窓の始まり, 窓の中の件数, 書かなかった件数]
        self._lock = threading.Lock()

    def admit(self, source: str) -> tuple[bool, int]:
        """(書いてよいか, 一緒に報告する「書かなかった件数」)"""
        now = time.monotonic()
        with self._lock:
            st = self._state.get(source)
            if st is None:
                if len(self._state) >= self._max:          # 覚える送り元の数にも上限を置く
                    self._state.pop(next(iter(self._state)))
                st = self._state[source] = [now, 0, 0]
            if now - st[0] >= self._window:
                st[0], st[1] = now, 0
            st[1] += 1
            if st[1] > self._per:
                st[2] += 1
                return False, 0
            suppressed, st[2] = int(st[2]), 0
            return True, suppressed


def request_source(request: Request) -> str:
    """送り元の印。アドレスそのものは記録に書かない(ハッシュの頭だけ)。"""
    host = request.client.host if request.client else "unknown"
    return "src_" + hashlib.sha256(host.encode()).hexdigest()[:12]


def audit_unauthenticated(deps: "Deps", request: Request, *, actor: str, event: str, detail: dict[str, Any]) -> None:
    source = request_source(request)
    # 種類(出来事と理由)ごとに別の枠。壊れたトークンを大量に送っても、ログインの失敗の記録は押し出されない
    write, suppressed = deps.denials.admit(f"{source}|{event}|{detail.get('reason')}")
    if not write:
        return
    if suppressed:
        detail = {**detail, "suppressed_before": suppressed}
    audit.write_now(deps.pool, actor=actor, event=event, outcome="denied", detail={**detail, "source": source})


class AttemptLimiter:
    """送り元ごとに、窓(`window_s`)の中で間違えてよい回数を絞る。クイックログインの合言葉は数文字なので、
    総当たりを止める(通常のログインのパスワードは長く、照合も遅いので使わない)。"""

    def __init__(self, failures: int = 5, window_s: float = 600.0, max_keys: int = 10000):
        self._failures, self._window, self._max = failures, window_s, max_keys
        self._state: dict[str, list[float]] = {}      # 送り元 -> [窓の始まり, 間違えた回数]
        self._lock = threading.Lock()

    def blocked(self, source: str) -> bool:
        with self._lock:
            st = self._state.get(source)
            return bool(st and time.monotonic() - st[0] < self._window and st[1] >= self._failures)

    def failed(self, source: str) -> None:
        now = time.monotonic()
        with self._lock:
            st = self._state.get(source)
            if st is None or now - st[0] >= self._window:
                if st is None and len(self._state) >= self._max:
                    self._state.pop(next(iter(self._state)))
                st = self._state[source] = [now, 0]
            st[1] += 1


@dataclass
class Deps:
    """API が使うコンポーネント。テストでは差し替える。"""
    pool: Any
    pg_dsn: str
    jwt_key: bytes
    analytics: Any
    search: Any
    vault: Any | None
    guard: OutboundGuard
    tracer: tracing.Tracer
    engine: Any
    denials: DenialLimiter = field(default_factory=lambda: DenialLimiter())
    # クイックログインの全員共通の合言葉(無ければ閉じる)と、送り元ごとの間違いの回数
    demo_passphrase: str | None = None
    demo_attempts: AttemptLimiter = field(default_factory=AttemptLimiter)
    # ライブの画面の出来事(racopilot.api.live.Hub)。無ければ /live/stream は 503
    live: Any = None


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, fields: list[dict[str, str]] | None = None):
        super().__init__(code)
        self.status, self.code, self.message, self.fields = status, code, message, fields


def error_body(code: str, message: str, fields: list[dict[str, str]] | None = None,
               reason: str | None = None) -> dict[str, Any]:
    """エラーの形は1つ。対象の中身や入力の値は入れない。"""
    err: dict[str, Any] = {"code": code, "message": message, "trace_id": tracing.current_trace_id()}
    if fields:
        err["fields"] = fields
    if reason:
        err["reason"] = reason
    return {"error": err}


def error_response(status: int, code: str, message: str, fields: list[dict[str, str]] | None = None,
                   headers: dict[str, str] | None = None, reason: str | None = None) -> JSONResponse:
    return JSONResponse(error_body(code, message, fields, reason), status_code=status, headers=headers)


# 403 の本文で利用者に返してよい拒否の理由。どれも、役割の判定を通った後の、本人の権限の範囲(上限、本人の承認、
# 同じ役割の2人目)についての理由で、対象の中身も、読めない対象があるかどうかも表さない。
# ここに無い理由(役割が無い、担当の circle の外、本人の分でない、など)は返さない(監査記録にだけ書く)。
EXPLAINED_DENIALS = frozenset({"limit_exceeded", "no_limit_for_role", "self_approval",
                               "already_approved_by_same_person", "role_already_covered"})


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
        audit_unauthenticated(deps, request, actor=exc.user_id or "anonymous", event="access_denied",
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
    `store_response=False` は、応答をストアに残してはいけないもの(平文を返す unmask)。そのときは、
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
