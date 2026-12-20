"""処理の足跡。trace_span に書く。API の入口で trace id を決め、ツールの呼び出し、LLM の呼び出し、是正まで同じ id でつなぐ。

- 入口は W3C の `traceparent` を受け取り、無ければ新しく作る。応答にも同じ形で返す。
- 属性に入れてよいのはマスク済みの値だけ。書く前に平文の形をしたものを [REMOVED] にする。
- 足跡が書けなくても、本体の処理は止めない。
"""
from __future__ import annotations

import logging
import re
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator

from psycopg.types.json import Jsonb

from racopilot.copilot.guard import DEFAULT_GUARD

log = logging.getLogger("racopilot.tracing")

_trace_id: ContextVar[str | None] = ContextVar("ra_trace_id", default=None)
_span_id: ContextVar[str | None] = ContextVar("ra_span_id", default=None)
_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")


def new_trace_id() -> str:
    return secrets.token_hex(16)


def new_span_id() -> str:
    return secrets.token_hex(8)


def parse_traceparent(header: str | None) -> tuple[str, str | None]:
    """(trace_id, 親の span id)。形が違えば新しい trace id を作る。"""
    m = _TRACEPARENT.match((header or "").strip().lower())
    # 数字が10桁以上続く trace id は受け取らない(監査記録と足跡に、番号をそのまま運び込めないように)
    if m and m.group(1) != "0" * 32 and not re.search(r"[0-9]{10,}", m.group(1)):
        return m.group(1), m.group(2)
    return new_trace_id(), None


def format_traceparent(trace_id: str, span_id: str) -> str:
    return f"00-{trace_id}-{span_id}-01"


def current_trace_id() -> str | None:
    return _trace_id.get()


def set_trace(trace_id: str, parent_span: str | None = None) -> None:
    _trace_id.set(trace_id)
    _span_id.set(parent_span)


class Tracer:
    def __init__(self, pool):
        self._pool = pool

    @contextmanager
    def span(self, name: str, **attrs: Any) -> Iterator[dict[str, Any]]:
        """`with tracer.span("tool.lookup_tariff", tool="…") as attrs:` 終わったときに1行書く。"""
        trace_id = _trace_id.get() or new_trace_id()
        parent = _span_id.get()
        span_id = new_span_id()
        t_token = _trace_id.set(trace_id)
        s_token = _span_id.set(span_id)
        started = datetime.now(timezone.utc)
        live: dict[str, Any] = dict(attrs)
        try:
            yield live
        except Exception as exc:
            live.setdefault("error", type(exc).__name__)   # 例外の文は書かない(値が混じりうる)
            raise
        finally:
            _span_id.reset(s_token)
            _trace_id.reset(t_token)
            self.record(trace_id, span_id, parent, name, started, datetime.now(timezone.utc), live)

    def record(self, trace_id: str, span_id: str, parent: str | None, name: str,
               started: datetime, ended: datetime, attrs: dict[str, Any]) -> None:
        try:
            clean = DEFAULT_GUARD.redact_obj({k: _plain(v) for k, v in attrs.items()})
            clean["span_id"] = span_id
            clean["duration_ms"] = int((ended - started).total_seconds() * 1000)
            with self._pool.connection() as conn:
                conn.execute(
                    "INSERT INTO trace_span (trace_id, parent, name, started_at, ended_at, attrs)"
                    " VALUES (%s,%s,%s,%s,%s,%s)",
                    (trace_id, parent, name, started, ended, Jsonb(clean)))
        except Exception as exc:  # noqa: BLE001 足跡のために本体を止めない
            log.warning("trace span を書けなかった: %s", type(exc).__name__)


def _plain(v: Any) -> Any:
    return v if isinstance(v, (str, int, float, bool)) or v is None else str(v)
