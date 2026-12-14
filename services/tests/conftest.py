"""テストで共有する fixture。実物で確かめる(PostgreSQL は pgserver、分析用の置き場は ClickHouse)。

- `pg_dsn`: schema.sql を流した、テストごとに新しいデータベースの DSN。
- `vault_dsn`: vault.sql を流した、別のデータベースの DSN。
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
def pg_server(tmp_path_factory):
    """テスト全体で1つの PostgreSQL。ひな型のデータベースを2つ作っておく。"""
    server = None
    for attempt in range(3):      # PC が混んでいると起動が pgserver の待ち時間(10秒)を超えることがある
        try:
            server = db.start_local_postgres(tmp_path_factory.mktemp("pgdata"))
            break
        except Exception:  # noqa: BLE001
            if attempt == 2:
                raise
    admin = server.get_uri(database="postgres")
    for name, path in (("tpl_ra", db.SCHEMA_SQL), ("tpl_vault", db.VAULT_SQL)):
        db.create_database(admin, name)
        db.apply_schema(db.dsn_for_database(admin, name), path)
    try:
        yield admin
    finally:
        server.cleanup()


def _fresh(admin: str, template: str):
    name = f"t_{template}_{os.getpid()}_{next(_counter)}"
    db.create_database(admin, name, template=template)
    return name, db.dsn_for_database(admin, name)


@pytest.fixture
def pg_dsn(pg_server):
    name, dsn = _fresh(pg_server, "tpl_ra")
    yield dsn
    db.drop_database(pg_server, name)


@pytest.fixture
def vault_dsn(pg_server):
    name, dsn = _fresh(pg_server, "tpl_vault")
    yield dsn
    db.drop_database(pg_server, name)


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
