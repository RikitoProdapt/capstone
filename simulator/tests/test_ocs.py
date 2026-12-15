"""OCS の代役。生成物の初期状態を読み込んだ実物の SQLite で確かめる。"""

from __future__ import annotations

import csv

import pytest
from fastapi.testclient import TestClient

from opsim.ocs import create_app


@pytest.fixture()
def ocs(small, tmp_path):
    db = tmp_path / "ocs.sqlite"
    app = create_app(db, small.out / "ocs_seed.json")
    with TestClient(app) as client:
        client.db_path = db
        client.seed_path = small.out / "ocs_seed.json"
        yield client


def _credit(client, key, msisdn, amount=25.5, reason="refund for double charge"):
    return client.post("/credits", json={"idempotency_key": key, "msisdn": msisdn, "amount": amount, "reason": reason})


def test_balances_come_from_generated_data(ocs, small):
    with open(small.out / "ocs_subscribers.csv", newline="", encoding="utf-8") as f:
        seed = {m: bal for m, bal, _ in list(csv.reader(f))[1:]}
    assert ocs.get("/health").json()["subscribers"] == len(small.subscribers) == len(seed)
    for s in small.subscribers[:50]:
        got = ocs.get(f"/balances/{s['msisdn']}").json()
        assert f"{got['balance']:.2f}" == seed[s["msisdn"]] and got["tariff_id"] == s["tariff_id"]
    # 番号の書き方が違っても同じ加入者
    m = small.subscribers[0]["msisdn"]
    assert ocs.get(f"/balances/+91{m}").json()["msisdn"] == m and ocs.get(f"/balances/0{m}").json()["msisdn"] == m
    assert ocs.get("/balances/5000000000").status_code == 404
    # 最後のチャージのあと利用がなければ、残高は最後の balance_after と同じ
    last = {}
    for rc in small.recharges:
        last[rc["msisdn"]] = rc
    usage_after = {r["msisdn10"] for r in small.records if r["rated_amount"] and r["msisdn10"] in last and r["start_time"] > last[r["msisdn10"]]["timestamp"]}
    quiet = [m for m in last if m not in usage_after][:20]
    assert quiet
    for m in quiet:
        assert f"{ocs.get(f'/balances/{m}').json()['balance']:.2f}" == str(last[m]["balance_after"])


def test_credit_is_idempotent(ocs, small):
    m = small.subscribers[3]["msisdn"]
    before = ocs.get(f"/balances/{m}").json()["balance"]
    a = _credit(ocs, "k-1", m)
    assert a.status_code == 201 and a.json()["status"] == "applied"
    b = _credit(ocs, "k-1", "+91" + m)
    assert b.status_code == 200 and b.json() == a.json() and b.headers["Idempotent-Replay"] == "true"
    assert ocs.get(f"/balances/{m}").json()["balance"] == round(before + 25.5, 2) == a.json()["balance_after"]
    # 同じキーで中身が違えば断る
    assert _credit(ocs, "k-1", m, amount=99).status_code == 409
    assert ocs.get(f"/balances/{m}").json()["balance"] == round(before + 25.5, 2)
    # 入力の検証
    assert _credit(ocs, "k-2", m, amount=-1).status_code == 422
    assert _credit(ocs, "k-3", m, amount=1.005).status_code == 422
    assert _credit(ocs, "k-4", "5000000000").status_code == 404
    assert ocs.post("/credits", json={"msisdn": m, "amount": 1, "reason": "x"}).status_code == 422


def test_reverse_is_idempotent(ocs, small):
    m = small.subscribers[4]["msisdn"]
    before = ocs.get(f"/balances/{m}").json()["balance"]
    cid = _credit(ocs, "k-rev", m, amount=199).json()["credit_id"]
    r1 = ocs.post(f"/credits/{cid}/reverse")
    r2 = ocs.post(f"/credits/{cid}/reverse")
    assert r1.status_code == 200 and r1.json()["status"] == "reversed" and r1.json() == r2.json()
    assert ocs.get(f"/balances/{m}").json()["balance"] == before
    assert ocs.get(f"/credits/{cid}").json()["status"] == "reversed"
    # 取り消したあとに同じキーをもう一度送っても、新しい補償にはならない
    assert _credit(ocs, "k-rev", m, amount=199).json()["status"] == "reversed"
    assert ocs.get(f"/balances/{m}").json()["balance"] == before
    assert ocs.post("/credits/CR-nope/reverse").status_code == 404


def test_tariff_rollback(ocs, small):
    i = small.incident(1)
    tid = i["dims"]["tariff_id"]
    cfg = ocs.get(f"/tariff-config/{tid}").json()
    doc = {r["rating_group"]: r for r in small.tariffs[tid]["rates"]}
    price = lambda c: {r["rating_group"]: r["price_per_unit"] for r in c["rates"]}  # noqa: E731
    # 初期状態は、問題のリリースが有効なまま
    assert cfg["active_version"] == i["detail"]["config_version_bad"]
    assert price(cfg)["roam-data"] == i["detail"]["charged_price_per_unit"] != doc["roam-data"]["price_per_unit"]
    assert [v["config_version"] for v in cfg["versions"]][-2:] == [i["detail"]["config_version_good"], i["detail"]["config_version_bad"]]
    good = i["detail"]["config_version_good"]
    r = ocs.post(f"/tariff-config/{tid}/rollback", json={"to_version": good})
    assert r.status_code == 200 and r.json()["active_version"] == good and r.json()["changed"] is True
    after = ocs.get(f"/tariff-config/{tid}").json()
    assert price(after) == {k: v["price_per_unit"] for k, v in doc.items()}
    assert after["history"][-1]["action"] == "rollback" and after["history"][-1]["to_version"] == good
    # もう一度同じ版へ: 何も変わらない
    again = ocs.post(f"/tariff-config/{tid}/rollback", json={"to_version": good})
    assert again.json()["changed"] is False and len(ocs.get(f"/tariff-config/{tid}").json()["history"]) == len(after["history"])
    assert ocs.post(f"/tariff-config/{tid}/rollback", json={"to_version": 999}).status_code == 404
    assert ocs.post("/tariff-config/TRF-999/rollback", json={"to_version": 1}).status_code == 404
    assert ocs.get("/tariff-config/TRF-999").status_code == 404
    # ほかのタリフの設定は、タリフ文書と同じ
    for other in list(small.tariffs)[:10]:
        if other != tid:
            c = ocs.get(f"/tariff-config/{other}").json()
            assert price(c) == {r["rating_group"]: r["price_per_unit"] for r in small.tariffs[other]["rates"]}
            assert c["zero_rated_groups"] == small.tariffs[other]["zero_rated_groups"]


def test_settlement_hold_is_idempotent(ocs, small):
    pid = small.incident(4)["dims"]["partner_id"]
    a = ocs.post("/settlement-holds", json={"partner_id": pid, "usage_date": "2026-12-11"})
    b = ocs.post("/settlement-holds", json={"partner_id": pid, "usage_date": "2026-12-11"})
    assert a.status_code == 201 and b.status_code == 200 and a.json() == b.json()
    ocs.post("/settlement-holds", json={"partner_id": pid, "usage_date": "2026-12-12"})
    assert len(ocs.get("/settlement-holds").json()) == 2
    assert ocs.post("/settlement-holds", json={"partner_id": pid, "usage_date": "12/11"}).status_code == 422


def test_settlement_hold_can_be_released_and_held_again(ocs, small):
    pid = small.incident(4)["dims"]["partner_id"]
    hold = ocs.post("/settlement-holds", json={"partner_id": pid, "usage_date": "2026-12-11"}).json()
    r = ocs.post(f"/settlement-holds/{hold['hold_id']}/release")
    assert r.status_code == 200 and r.json()["status"] == "released"
    assert ocs.post(f"/settlement-holds/{hold['hold_id']}/release").json()["status"] == "released"     # 冪等
    assert ocs.post("/settlement-holds/HOLD-nope/release").status_code == 404
    again = ocs.post("/settlement-holds", json={"partner_id": pid, "usage_date": "2026-12-11"})
    assert again.status_code == 201 and again.json()["status"] == "held" and again.json()["hold_id"] == hold["hold_id"]


def test_fault_injection(ocs, small):
    m = small.subscribers[5]["msisdn"]
    before = ocs.get(f"/balances/{m}").json()["balance"]
    # 2回だけ失敗する
    ocs.post("/faults", json={"mode": "error", "path_prefix": "/credits", "status": 503, "count": 2})
    assert _credit(ocs, "f-1", m).status_code == 503
    assert ocs.get(f"/balances/{m}").json()["balance"] == before  # ほかのパスには効かない
    assert _credit(ocs, "f-1", m).status_code == 503
    ok = _credit(ocs, "f-1", m)
    assert ok.status_code == 201 and ocs.get("/faults").json() == []
    # 書き込みは済んだのに応答が失敗に見える。同じキーで送り直すと、同じ補償が返り、残高は1回分だけ増える
    ocs.post("/faults", json={"mode": "error_after_apply", "path_prefix": "/credits", "method": "POST", "status": 504, "count": 1})
    lost = _credit(ocs, "f-2", m, amount=10)
    assert lost.status_code == 504
    retry = _credit(ocs, "f-2", m, amount=10)
    assert retry.status_code == 200 and retry.json()["amount"] == 10
    assert ocs.get(f"/balances/{m}").json()["balance"] == round(before + 25.5 + 10, 2)
    # 消すまで効く障害と、その解除
    ocs.post("/faults", json={"mode": "error", "path_prefix": "/tariff-config", "status": 500})
    assert ocs.get("/tariff-config/TRF-001").status_code == 500 and ocs.get("/tariff-config/TRF-001").status_code == 500
    assert ocs.delete("/faults").json()["cleared"] == 1
    assert ocs.get("/tariff-config/TRF-001").status_code == 200
    ocs.post("/faults", json={"mode": "latency", "path_prefix": "/balances", "delay_ms": 50, "count": 1})
    assert ocs.get(f"/balances/{m}").status_code == 200
    assert ocs.post("/faults", json={"mode": "explode"}).status_code == 422


def test_state_survives_restart(ocs, small):
    m = small.subscribers[6]["msisdn"]
    tid = small.incident(1)["dims"]["tariff_id"]
    first = _credit(ocs, "p-1", m, amount=42).json()
    ocs.post(f"/tariff-config/{tid}/rollback", json={"to_version": small.incident(1)["detail"]["config_version_good"]})
    with TestClient(create_app(ocs.db_path, ocs.seed_path)) as again:  # 同じファイルで起動し直す
        assert again.get(f"/balances/{m}").json()["balance"] == first["balance_after"]
        assert _credit(again, "p-1", m, amount=42).json() == first
        assert again.get(f"/tariff-config/{tid}").json()["active_version"] == small.incident(1)["detail"]["config_version_good"]
