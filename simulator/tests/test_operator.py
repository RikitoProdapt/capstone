"""通信会社の側の操作ページ(opsim.operator): 合言葉、障害を起こす・止める、流量を変える。"""

from __future__ import annotations

import importlib
import json

import pytest
from fastapi.testclient import TestClient

PW = "correct-horse-battery-staple"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPSIM_LIVE_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("OPSIM_OPERATOR_PASSWORD", PW)
    monkeypatch.delenv("OPSIM_OPERATOR_PASSWORD_FILE", raising=False)
    monkeypatch.setenv("OPSIM_BACKGROUND", "0")
    import opsim.operator as op
    importlib.reload(op)
    return TestClient(op.app), tmp_path / "state"


def test_needs_password(client):
    c, _ = client
    assert c.get("/carrier/").status_code == 401
    assert c.get("/carrier/", auth=("x", "wrong")).status_code == 401
    assert c.get("/carrier/", auth=("x", PW)).status_code == 200
    assert c.get("/carrier/health").status_code == 200   # 生きているかだけは合言葉なし


def test_start_stop_and_rate(client):
    c, state = client
    a = ("operator", PW)
    r = c.post("/carrier/api/start", json={"scenario": "GT3", "minutes": 30}, auth=a)
    assert r.status_code == 200 and r.json()["kind"] == "duplicate" and r.json()["scenario"] == "GT3"
    assert c.post("/carrier/api/start", json={"scenario": "XX"}, auth=a).status_code == 400
    s = c.get("/carrier/api/state", auth=a).json()
    assert s["items"][0]["scenario"] == "GT3" and s["items"][0]["status"] == "waiting"   # 送り手がまだ読んでいない
    assert {x["name"] for x in s["scenarios"]} >= {"GT1", "GT5", "D7"}
    assert c.post("/carrier/api/stop", json={"id": r.json()["id"]}, auth=a).json() == {"stopped": [r.json()["id"]]}
    assert c.post("/carrier/api/rate", json={"peak_rate": 5000, "flat": True}, auth=a).status_code == 200
    assert c.post("/carrier/api/rate", json={"peak_rate": -1}, auth=a).status_code == 400
    ctl = json.loads((state / "injections.json").read_text(encoding="utf-8"))
    assert ctl["rate"]["peak_rate"] == 5000 and ctl["rate"]["flat"] is True
    assert ctl["items"][0]["stop_requested_at"]


def test_refuses_to_start_without_password(monkeypatch, tmp_path):
    monkeypatch.delenv("OPSIM_OPERATOR_PASSWORD", raising=False)
    monkeypatch.delenv("OPSIM_OPERATOR_PASSWORD_FILE", raising=False)
    monkeypatch.setenv("OPSIM_BACKGROUND", "0")
    import opsim.operator as op
    with pytest.raises(SystemExit):
        importlib.reload(op)


def test_background_failures(client):
    """背景の障害: 人が押さなくても、小さな障害を同時に 2 個まで、間を空けて起こす。止めれば新しくは起こさない。"""
    import random

    import opsim.operator as op
    from opsim import inject

    c, state = client
    a = ("operator", PW)
    rng = random.Random(1)
    nxt = op.background_tick(state, 1000.0, 0.0, rng)
    assert nxt > 1000.0 + 4 * 60                     # 起こしたら、間を空ける
    assert op.background_tick(state, 1001.0, nxt, rng) == nxt   # 間のうちは起こさない
    nxt = op.background_tick(state, nxt, nxt, rng)
    op.background_tick(state, nxt + 1e6, nxt, rng)   # 2 個起きていれば、3 個目は起こさない
    items = c.get("/carrier/api/state", auth=a).json()["items"]
    assert len(items) == 2 and all(i["origin"] == "background" for i in items)
    assert all(i["scenario"] in op.BACKGROUND_POOL for i in items) and items[0]["scenario"] != items[1]["scenario"]
    assert all(10 <= i["minutes"] <= 20 for i in items)
    # 人が起こしたものは数えず、見分けられる
    c.post("/carrier/api/start", json={"scenario": "GT1", "minutes": 10}, auth=a)
    assert c.get("/carrier/api/state", auth=a).json()["items"][0]["origin"] == "manual"
    # 止めると、終わっても次を起こさない
    assert c.post("/carrier/api/background", json={"enabled": False}, auth=a).status_code == 200
    assert c.get("/carrier/api/state", auth=a).json()["background"]["enabled"] is False
    inject.stop(state, "all")
    assert op.background_tick(state, 1e9, 0.0, rng) == 0.0
    assert len(c.get("/carrier/api/state", auth=a).json()["items"]) == 3
