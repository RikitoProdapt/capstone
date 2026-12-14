"""1プロセスで動かす構成(`racopilot.local`)。API と loader と detector が、同じ DuckDB のファイルを共有する。

Kafka だけは使わない。loader の本体(`apply_batch`)と検知の呼び出し(`after_batch`、既定の detector)は実物で、
束を Kafka から読む代わりに直接渡す。Kafka から読む輪(`kafka_loop.run`)そのものは、ここでは動かしていない。
"""
from __future__ import annotations

import threading
import time
from datetime import timedelta

import duckdb
import pytest
from fastapi.testclient import TestClient

from api_support import S7A, T0, _finding, _usage
from racopilot import db, local
from racopilot.auth import seed as auth_seed
from racopilot.config import Settings
from racopilot.loader import apply_batch, as_messages
from racopilot.loader.kafka_loop import after_batch, default_hooks
from racopilot.search import open_search


def _settings(pg_dsn, tmp_path) -> Settings:
    key = tmp_path / "jwt.key"
    key.write_bytes(b"jwt-test-key-0123456789abcdef-not-for-production")
    return Settings(kafka_bootstrap="", pg_dsn=pg_dsn, vault_pg_dsn=None,
                    analytics_url=f"duckdb:///{(tmp_path / 'ra.duckdb').as_posix()}", qdrant_url="",
                    mask_key_file=None, vault_key_file=None, jwt_key_file=str(key), landing_dir="", ref_dir="",
                    anthropic_api_key=None, ocs_url="")


def _wait(check, seconds: float = 20.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("時間内に条件を満たさなかった")


def test_api_local_runner_shares_one_duckdb_between_loader_detector_and_api(pg_dsn, tmp_path):
    settings = _settings(pg_dsn, tmp_path)
    with db.transaction(pg_dsn) as conn:
        passwords = auth_seed.seed_users(conn, tmp_path / ".secrets" / "demo-users.json")
    attempts = []

    def loader(store, dsn: str, stop: threading.Event) -> None:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("first start fails")          # 落ちても、起こし直される
        batch = [*as_messages("ra.usage", [_usage("U-L1", S7A, "CIRCLE07", T0, 2048, 30.0)]),
                 *as_messages("ra.finding", [_finding("F-L1", "RATING_MISMATCH", "usage", "U-L1", S7A, "CIRCLE07",
                                                      T0, 10.0, 30.0)])]
        result = apply_batch(batch, store, dsn)
        after_batch(result, store, dsn, *default_hooks())     # 実物の detector を、同じ置き場で呼ぶ
        stop.wait()

    app = local.build(settings, loader=loader, search=open_search(pg_dsn, None), vault=None, llm=None,
                      executor=None)
    app.state.loader._delay = 0.1
    with TestClient(app) as client:
        r = client.post("/api/v1/auth/login", json={"user_id": "analyst1", "password": passwords["analyst1"]})
        assert r.status_code == 200
        auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

        def bill():
            b = client.get(f"/api/v1/subscribers/{S7A}/bill", headers=auth)
            return b.json() if b.status_code == 200 and b.json()["totals"]["findings"] == 1 else None

        got = _wait(bill)                                    # loader が入れた記録を、API が同じ置き場から読む
        assert got["totals"]["usage_records"] == 1 and got["totals"]["overcharged"] == 20.0
        def progress():
            m = client.get("/api/v1/ops/metrics", headers=auth).json()
            return {p["component"] for p in m["pipeline"]} >= {"loader:ra.usage", "loader:ra.finding"}

        _wait(progress)                                      # 進み具合は loader が業務の置き場に書く
        assert app.state.loader.restarts == 1 and len(attempts) == 2
        # API が動いている間、別の接続からは同じファイルを書き込み用に開けない(だから1プロセスにまとめる)
        if duckdb.__version__:
            with pytest.raises(duckdb.Error):
                duckdb.connect(str(tmp_path / "ra.duckdb"), config={"access_mode": "READ_WRITE"}).execute(
                    "CREATE TABLE x AS SELECT 1")
    # 止めたあとは、loader のスレッドも止まり、置き場は閉じている
    assert app.state.loader.stop_event.is_set()
    con = duckdb.connect(str(tmp_path / "ra.duckdb"))
    assert con.execute("SELECT count(*) FROM usage").fetchone()[0] == 1
    con.close()


def test_api_local_runner_without_loader(pg_dsn, tmp_path):
    app = local.build(_settings(pg_dsn, tmp_path), loader=None, search=open_search(pg_dsn, None), vault=None,
                      llm=None, executor=None)
    with TestClient(app) as client:
        assert app.state.loader is None
        assert client.get("/api/v1/incidents").status_code == 401
