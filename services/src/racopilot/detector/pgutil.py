"""業務の置き場への接続の受け方。DSN の文字列、接続プール、開いた接続のどれでも受ける。"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row


@contextmanager
def pg_conn(pg: Any) -> Iterator[psycopg.Connection]:
    """1トランザクション分の接続を返す。正常に抜けたら確定する。"""
    if isinstance(pg, str):
        with psycopg.connect(pg) as conn:
            yield conn
    elif hasattr(pg, "connection"):                # psycopg_pool.ConnectionPool
        with pg.connection() as conn:
            yield conn
    else:                                          # 開いた接続。呼んだ側のものなので閉じない
        yield pg
        if not pg.autocommit:
            pg.commit()


def rows(conn: psycopg.Connection, sql: str, params: Any = None) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
