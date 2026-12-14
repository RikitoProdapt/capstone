"""FastAPI のアプリを組み立てる。

    uv run python -m racopilot.api          # 環境変数から設定を読んで起動する

- 入口でリクエストごとに trace id を決める(`traceparent` を受け取り、応答にも付ける)。
- ログに出すのは、メソッド、経路のひな型、状態、時間、trace id だけ。本文、クエリ文字列、例外の文は出さない。
- エラーの形は1つ(`{"error": {"code", "message", "trace_id", "fields"?}}`)。入力の値は返さない。
- 拒否(Denied)は 403 で返し、対象の中身は入れず、監査記録に残す。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import anyio
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

from racopilot import db, tracing
from racopilot.api.core import BodyTooLarge, FORBIDDEN_MESSAGE, ApiError, Deps, audit_denied, error_response
from racopilot.api.routes import build_router
from racopilot.auth.policy import Denied
from racopilot.config import Settings, read_key
from racopilot.copilot.engine import CopilotEngine
from racopilot.copilot.guard import OutboundGuard
from racopilot.copilot.llm import from_settings

log = logging.getLogger("racopilot.api")
MAX_BODY_BYTES = 64 * 1024
DEFAULT_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"
_AUTO: Any = object()


class RequestContextMiddleware:
    """trace id、本文の大きさの上限、入口の足跡、アクセスログ。"""

    def __init__(self, app, tracer: tracing.Tracer):
        self.app, self.tracer = app, tracer

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        trace_id, parent = tracing.parse_traceparent(headers.get("traceparent"))
        span_id = tracing.new_span_id()
        tracing.set_trace(trace_id, span_id)
        started_at, t0 = datetime.now(timezone.utc), time.monotonic()
        status = {"code": 500}
        over = {"hit": False, "answered": False}

        async def send_wrapper(message):
            if over["hit"] and not over.get("ours"):
                # 本文が上限を超えた。アプリの側の応答(本文を読めなかった、という 400)は捨て、413 を1回だけ返す
                if not over["answered"]:
                    over["answered"] = over["ours"] = True
                    try:
                        await error_response(413, "payload_too_large", "本文が大きすぎる")(scope, receive, send_wrapper)
                    finally:
                        over["ours"] = False
                return
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", [])
                message["headers"] += [
                    (b"traceparent", tracing.format_traceparent(trace_id, span_id).encode()),
                    (b"x-trace-id", trace_id.encode()),
                    (b"cache-control", b"no-store"),          # 応答を途中の機器やブラウザに残させない
                    (b"x-content-type-options", b"nosniff"),
                ]
            await send(message)

        try:
            length = headers.get("content-length")
            if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
                response = error_response(413, "payload_too_large", "本文が大きすぎる")
                await response(scope, receive, send_wrapper)
            else:
                received = 0

                async def limited_receive():
                    # 読みながら数える。Content-Length の無い(chunked の)本文にも上限が効く
                    nonlocal received
                    message = await receive()
                    if message["type"] == "http.request":
                        received += len(message.get("body") or b"")
                        if received > MAX_BODY_BYTES:
                            over["hit"] = True
                            raise BodyTooLarge()
                    return message

                await self.app(scope, limited_receive, send_wrapper)
        finally:
            route = scope.get("route")
            template = getattr(route, "path", None) or "(unmatched)"
            duration_ms = int((time.monotonic() - t0) * 1000)
            log.info("%s %s -> %s %dms trace=%s", scope["method"], template, status["code"], duration_ms, trace_id)
            if template != "(unmatched)" and scope["method"] != "OPTIONS":
                await anyio.to_thread.run_sync(
                    self.tracer.record, trace_id, span_id, parent, "http.request", started_at,
                    datetime.now(timezone.utc), {"method": scope["method"], "route": template,
                                                 "status": status["code"]})


def _default_search(settings: Settings, pool) -> Any:
    """`racopilot.search` の検索(キーワード+意味)。検索はこの1つだけ。

    ベクトルの索引(Qdrant)を開けないときは、同じ部品をキーワードだけで動かす(応答の `mode` が `keyword` になる)。
    埋め込みの模型(fastembed)が読めないときは起動しない(壊れた像を、キーワードだけの検索で隠さない)。
    """
    from racopilot.search import FastEmbedEmbedder, open_search
    embedder = FastEmbedEmbedder() if settings.qdrant_url else None
    try:
        return open_search(settings.pg_dsn, settings.qdrant_url, embedder)
    except Exception as exc:  # noqa: BLE001 索引が開けなくても API は起こす
        log.warning("ベクトルの索引を開けなかった。キーワードだけで検索する: %s", type(exc).__name__)
        return open_search(settings.pg_dsn, None)


def _default_vault(settings: Settings) -> Any | None:
    """保管庫への口。VAULT_URL があれば、保管庫のサービスを HTTP で呼ぶ(API は接続先も鍵も持たない)。

    無いときだけ、VAULT_PG_DSN と VAULT_KEY_FILE で保管庫を直接開く(1台の PC で全部を動かす構成)。
    """
    if settings.vault_url:
        from racopilot.vault.client import VaultClient, read_service_token
        return VaultClient(settings.vault_url, read_service_token(settings.vault_service_token_file))
    if not (settings.vault_pg_dsn and settings.vault_key_file):
        return None
    from racopilot.vault import Vault, load_vault_key
    return Vault(settings.vault_pg_dsn, load_vault_key(settings.vault_key_file))


def create_app(settings: Settings, *, analytics: Any = None, search: Any = None, vault: Any = _AUTO,
               llm: Any = _AUTO, executor: Any = _AUTO, guard: OutboundGuard | None = None,
               jwt_key: bytes | None = None, cors_origins: list[str] | None = None) -> FastAPI:
    """`settings` から部品を開く。引数で渡した部品は、それを使う(テストや、別の組み立て用)。

    - `llm`: 渡さなければ ANTHROPIC_API_KEY から作る。鍵が無ければ copilot は縮退モード。
    - `vault`: 渡さなければ `_default_vault`(VAULT_URL があれば HTTP、無ければ直接)。
    - `executor`: 渡さなければ、保管庫を直接開いていて OCS_URL があるときに、同じプロセスの中で動かす。
      保管庫を HTTP で呼ぶ構成では、EXECUTOR_MODE に関係なく動かさない。None を渡すと、
      承認の通知(NOTIFY)だけを出し、別プロセスの executor(`python -m racopilot.executor`)に任せる。
    """
    pool = db.open_pool(settings.pg_dsn, min_size=1, max_size=int(os.environ.get("API_PG_POOL", "16")))
    owned_analytics = analytics is None
    if analytics is None:
        from racopilot.analytics import open_store
        analytics = open_store(settings.analytics_url)
        analytics.ensure_schema()
    tracer = tracing.Tracer(pool)
    guard = guard or OutboundGuard()
    search = search or _default_search(settings, pool)
    vault = _default_vault(settings) if vault is _AUTO else vault
    llm = from_settings(settings.anthropic_api_key) if llm is _AUTO else llm
    if executor is _AUTO:
        executor = None
        if vault is not None and not hasattr(vault, "msisdns"):
            # 保管庫を HTTP で呼ぶ構成。API は平文の番号を扱えないので、是正の実行はここでは動かさない
            log.info("保管庫はサービス経由。是正の実行は別プロセスの executor に任せる(EXECUTOR_MODE=external と同じ)")
        elif vault is not None and settings.ocs_url and os.environ.get("EXECUTOR_MODE", "inline") == "inline":
            from racopilot.executor import Executor, OcsClient
            executor = Executor(settings.pg_dsn, vault.msisdns, OcsClient(settings.ocs_url), tracer)
    engine = CopilotEngine(pool, analytics, search, llm, guard, tracer)
    deps = Deps(pool=pool, pg_dsn=settings.pg_dsn, jwt_key=jwt_key or read_key(settings.jwt_key_file, "JWT"),
                analytics=analytics, search=search, vault=vault, guard=guard, tracer=tracer, engine=engine,
                executor=executor)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if executor is not None:      # 前に落ちたときのやり残しを、続きから進める
            threading.Thread(target=_resume, args=(executor,), daemon=True, name="executor-resume").start()
        try:
            yield
        finally:
            pool.close()
            if owned_analytics and hasattr(analytics, "close"):
                analytics.close()

    app = FastAPI(title="racopilot API", version="1", lifespan=lifespan)
    app.state.deps = deps
    app.include_router(build_router(deps))

    @app.get("/health", include_in_schema=False)
    def _health() -> dict[str, str]:      # 生きているかだけを返す。認証なし。中身は何も返さない
        return {"status": "ok"}
    _install_error_handlers(app, deps)
    origins = cors_origins or [o.strip() for o in os.environ.get("CONSOLE_ORIGINS", DEFAULT_ORIGINS).split(",")
                               if o.strip()]
    app.add_middleware(RequestContextMiddleware, tracer=tracer)
    app.add_middleware(
        CORSMiddleware, allow_origins=origins, allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "traceparent"],
        expose_headers=["traceparent", "X-Trace-Id", "Idempotency-Replayed"], max_age=600)
    return app


def _resume(executor: Any) -> None:
    try:
        executor.resume_all()
    except Exception as exc:  # noqa: BLE001
        log.warning("是正のやり残しを進められなかった: %s", type(exc).__name__)


def _install_error_handlers(app: FastAPI, deps: Deps) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return error_response(exc.status, exc.code, exc.message, exc.fields)

    @app.exception_handler(BodyTooLarge)
    async def _too_large(_: Request, __: BodyTooLarge):
        return error_response(413, "payload_too_large", "本文が大きすぎる")

    @app.exception_handler(Denied)
    async def _denied(request: Request, exc: Denied):
        principal = getattr(request.state, "principal", None)
        await anyio.to_thread.run_sync(audit_denied, deps, request, principal, exc)
        return error_response(403, "forbidden", FORBIDDEN_MESSAGE)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        # どの項目が、なぜだめかだけを返す。入力の値は返さない(平文が混じっているかもしれない)
        fields = [{"path": ".".join(str(p) for p in e.get("loc", ())), "reason": str(e.get("type", "invalid"))}
                  for e in exc.errors()][:20]
        return error_response(422, "validation_error", "入力の形か範囲が正しくない", fields)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return error_response(exc.status_code, code, "リクエストを処理できない")

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception):
        # 例外の文は記録しない(値が混じりうる)。型と trace id だけ
        log.error("unhandled %s trace=%s", type(exc).__name__, tracing.current_trace_id())
        return error_response(500, "internal_error", "内部でエラーが起きた")


def create_app_from_env() -> FastAPI:
    return create_app(Settings.from_env())
