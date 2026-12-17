"""PostgreSQL への接続の補助。業務のストアと保管庫の両方で使う。

- `connect` / `open_pool`: psycopg3 の接続と接続プール。行は dict で返す。
- `apply_migrations`: 空のデータベースに、版のファイル(store/postgres/migrations)を番号の順に流す。試験のひな型を作る用。
  動いている DB の形は Flyway(compose の migrate)が当てる。決まりは store/postgres/README.md。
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
MIGRATIONS = REPO_ROOT / "store" / "postgres" / "migrations"
RA_MIGRATIONS = MIGRATIONS / "ra"        # 業務のストア
VAULT_MIGRATIONS = MIGRATIONS / "vault"  # 保管庫

# Flyway のバージョン付きの版の名前: V<版>__<説明>.sql。版は 1、2、1.1、1_1 など
_VERSIONED = re.compile(r"V(\d+(?:[._]\d+)*)__\w[\w.-]*\.sql")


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


def migration_files(directory: str | Path) -> list[Path]:
    """版のファイルを、Flyway と同じ順(版の数を並べた順。V10 は V9 の後)で返す。

    Flyway の設定(validateMigrationNaming)と同じく、名前の合わない .sql と、同じ版の重なりは断る。
    """
    found: dict[tuple[int, ...], Path] = {}
    for path in Path(directory).glob("*.sql"):
        m = _VERSIONED.fullmatch(path.name)
        if not m:
            raise ValueError(f"版の名前が V<版>__<説明>.sql の形でない: {path.name}")
        version = tuple(int(x) for x in re.split(r"[._]", m.group(1)))
        while len(version) > 1 and version[-1] == 0:   # 1.0 と 1 は同じ版
            version = version[:-1]
        if version in found:
            raise ValueError(f"同じ版が2つある: {found[version].name}、{path.name}")
        found[version] = path
    return [found[v] for v in sorted(found)]


def apply_migrations(dsn: str, directory: str | Path) -> None:
    """空のデータベースに、版のファイルを順に1つずつ、それぞれ1つのトランザクションで流す。

    Flyway が PostgreSQL で版を流すのと同じ単位。Flyway の履歴の表(flyway_schema_history)は作らない
    (試験のひな型の DB は、毎回空から作るので要らない)。
    """
    with psycopg.connect(dsn, autocommit=True) as conn:
        for path in migration_files(directory):
            text = path.read_text(encoding="utf-8")
            with conn.transaction():
                # 引数なしの execute は simple query になり、複数の文($$ の関数定義を含む)をまとめて流せる。
                conn.execute(text)  # type: ignore[arg-type]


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
