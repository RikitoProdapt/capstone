"""テストで共有する fixture。実物で確かめる(PostgreSQL と、分析用のストアの ClickHouse)。

- PostgreSQL の場所は `TEST_POSTGRES_URL`(データベースを作れる利用者で、例 `postgresql://ra:…@localhost:5432/postgres`)。
  無ければ、使うテストは飛ばす。

- `pg_dsn`: 業務のストアの版(store/postgres/migrations/ra)を全部当てた、テストごとに新しいデータベースの DSN。
- `vault_dsn`: 保管庫の版(store/postgres/migrations/vault)を全部当てた、別のデータベースの DSN。
  版は compose の migrate(Flyway)が当てるのと同じファイルを、同じ順に流す(db.apply_migrations)。
- `analytics`: 表を作った、テストごとに新しいデータベースの ClickHouse の AnalyticsStore。
  ClickHouse の場所は `TEST_CLICKHOUSE_URL`(例 `clickhouse://default@localhost:8123`)。無ければ、使うテストは飛ばす。
"""
from __future__ import annotations

import itertools
import os

import pytest

from racopilot import db

_counter = itertools.count()


@pytest.fixture(scope="session")
def pg_server():
    """テスト全体で1つの PostgreSQL。この実行だけのひな型のデータベースを2つ作り、終わったら消す。"""
    admin = os.environ.get("TEST_POSTGRES_URL")
    if not admin:
        pytest.skip("TEST_POSTGRES_URL が無い(PostgreSQL の動く機械で回す)")
    templates = {"ra": f"tpl_ra_{os.getpid()}", "vault": f"tpl_vault_{os.getpid()}"}
    for key, path in (("ra", db.RA_MIGRATIONS), ("vault", db.VAULT_MIGRATIONS)):
        db.create_database(admin, templates[key])
        db.apply_migrations(db.dsn_for_database(admin, templates[key]), path)
    try:
        yield admin, templates
    finally:
        for name in templates.values():
            db.drop_database(admin, name)


def _fresh(pg_server, key: str):
    admin, templates = pg_server
    name = f"t_{key}_{os.getpid()}_{next(_counter)}"
    db.create_database(admin, name, template=templates[key])
    return name, db.dsn_for_database(admin, name)


@pytest.fixture
def pg_dsn(pg_server):
    name, dsn = _fresh(pg_server, "ra")
    yield dsn
    db.drop_database(pg_server[0], name)


@pytest.fixture
def vault_dsn(pg_server):
    name, dsn = _fresh(pg_server, "vault")
    yield dsn
    db.drop_database(pg_server[0], name)


@pytest.fixture
def analytics():
    from urllib.parse import urlparse

    import clickhouse_connect

    from racopilot.analytics import open_store

    base = os.environ.get("TEST_CLICKHOUSE_URL")
    if not base:
        pytest.skip("TEST_CLICKHOUSE_URL が無い(ClickHouse の動く機械で回す)")
    u = urlparse(base)
    admin = clickhouse_connect.get_client(host=u.hostname or "localhost", port=u.port or 8123,
                                          username=u.username or "default", password=u.password or "")
    name = f"t_ra_{os.getpid()}_{next(_counter)}"
    admin.command(f"CREATE DATABASE {name}")
    store = open_store(u._replace(path=f"/{name}").geturl())
    try:
        store.ensure_schema()
        yield store
    finally:
        store.close()
        admin.command(f"DROP DATABASE IF EXISTS {name}")
        admin.close()
