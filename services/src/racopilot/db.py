"""PostgreSQL への接続の補助。業務の置き場と保管庫の両方で使う。

- `connect` / `open_pool`: psycopg3 の接続と接続プール。行は dict で返す。
- `apply_schema`: SQL ファイルを流す。ファイルは IF NOT EXISTS で書いてあるので何度流してもよい。
- `start_local_postgres`: この PC とテスト用。pgserver で本物の PostgreSQL を起こす。
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_SQL = REPO_ROOT / "store" / "postgres" / "schema.sql"
VAULT_SQL = REPO_ROOT / "store" / "postgres" / "vault.sql"


def connect(dsn: str, autocommit: bool = False) -> psycopg.Connection[dict[str, Any]]:
    """接続を1本開く。呼んだ側が閉じる。"""
    return psycopg.connect(dsn, autocommit=autocommit, row_factory=dict_row)


@contextmanager
def transaction(dsn: str) -> Iterator[psycopg.Connection[dict[str, Any]]]:
    """1トランザクション分の接続。正常に抜ければ確定、例外なら取り消す。"""
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        yield conn


def open_pool(dsn: str, min_size: int = 1, max_size: int = 8) -> ConnectionPool:
    """接続プールを開く。`with pool.connection() as conn:` で借りる。行は dict。"""
    pool = ConnectionPool(dsn, min_size=min_size, max_size=max_size, open=False,
                          kwargs={"row_factory": dict_row})
    pool.open(wait=True)
    return pool


def apply_schema(dsn: str, path: str | Path) -> None:
    """SQL ファイルを1回の送信で流す。何度流しても同じ結果になる(ファイル側が IF NOT EXISTS)。"""
    text = Path(path).read_text(encoding="utf-8")
    with psycopg.connect(dsn, autocommit=True) as conn:
        # 引数なしの execute は simple query になり、複数の文($$ の関数定義を含む)をまとめて流せる。
        # 2つの接続が同時に流しても壊れないよう、流す間だけ勧告ロックを取る。
        conn.execute("SELECT pg_advisory_lock(727001)")
        try:
            conn.execute(text)  # type: ignore[arg-type]
        finally:
            conn.execute("SELECT pg_advisory_unlock(727001)")


# --- この PC とテスト用: pgserver ---

def start_local_postgres(data_dir: str | Path) -> Any:
    """pgserver で PostgreSQL を起こす。返り値の `.get_uri(database=…)` で DSN、`.cleanup()` で止める。"""
    import pgserver  # 開発用の依存。本番のコンテナでは使わない

    return pgserver.get_server(Path(data_dir), cleanup_mode="stop")


def _valid_name(name: str) -> str:
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name):
        raise ValueError("データベース名は英小文字、数字、下線だけ")
    return name


def create_database(admin_dsn: str, name: str, template: str | None = None) -> None:
    """データベースを作る。既にあれば何もしない。"""
    _valid_name(name)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            return
        stmt = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))
        if template:
            stmt += sql.SQL(" TEMPLATE {}").format(sql.Identifier(_valid_name(template)))
        conn.execute(stmt)


def drop_database(admin_dsn: str, name: str) -> None:
    _valid_name(name)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def dsn_for_database(dsn: str, name: str) -> str:
    """同じサーバの別のデータベースを指す DSN を作る(URI 形式の DSN 用)。"""
    head, sep, query = dsn.partition("?")
    base = head.rsplit("/", 1)[0]
    return f"{base}/{name}{sep}{query}"
