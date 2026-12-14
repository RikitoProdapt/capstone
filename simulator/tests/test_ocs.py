"""OCS の代役。生成物の初期状態を読み込んだ実物の SQLite で確かめる。"""

from __future__ import annotations

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from opsim.drill import DRILL_LABEL, bad_tariff_release
from opsim.emit import JsonlSink
from opsim.formats import parse_csv_line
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
    seed = json.loads((small.out / "ocs_seed.json").read_text(encoding="utf-8"))
    assert ocs.get("/health").json()["subscribers"] == len(small.subscribers)
    for s in small.subscribers[:50]:
        got = ocs.get(f"/balances/{s['msisdn']}").json()
        assert f"{got['balance']:.2f}" == seed["subscribers"][s["msisdn"]]["balance"] and got["tariff_id"] == s["tariff_id"]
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


def test_drill_bad_release_until_rollback(ocs, small, tmp_path):
    """訓練: 悪いリリース → 取りすぎの利用 → 巻き戻し → 正しい料金に戻る。"""
    data = tmp_path / "generated"
    shutil.copytree(small.out, data, ignore=shutil.ignore_patterns("usage"))
    out = tmp_path / "drill.jsonl"
    seen = {}

    def on_file(result):
        if result["files_over_charged"] == 3 and "rolled" not in seen:
            seen["rolled"] = True
            r = ocs.post(f"/tariff-config/{result['tariff_id']}/rollback", json={"to_version": result["good_version"]})
            assert r.status_code == 200

    result = bad_tariff_release(
        ocs, JsonlSink(out), data, small.landing, interval=0, records_per_file=15, max_files=50,
        after_rollback_files=4, seed=1, on_file=on_file, sleep=lambda s: None,
    )
    tid = result["tariff_id"]
    assert tid != small.incident(1)["dims"]["tariff_id"]
    assert result["files_over_charged"] == 3 and result["files_correct_after_rollback"] == 4
    assert result["rollback_seen_at"] and result["active_version_at_end"] == result["good_version"]
    assert ocs.get(f"/tariff-config/{tid}").json()["history"][-1]["action"] == "rollback"

    msgs = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
    rel = [m for m in msgs if m["topic"] == "op.log" and "event=TARIFF_RELEASE" in m["value"]]
    assert len(rel) == 1 and msgs[0] is rel[0] and f"tariff={tid} config_version={result['bad_version']}" in rel[0]["value"]
    doc = {r["rating_group"]: r for r in small.tariffs[tid]["rates"]}
    files = {}
    for m in msgs:
        if m["topic"] == "op.usage.csv":
            files.setdefault(m["key"], []).append(m)
    assert len(files) == 7
    seqs, over_flags, over_total = [], [], 0.0
    for name, lines in files.items():
        assert [int(m["headers"]["line_no"]) for m in lines] == list(range(1, len(lines) + 1))
        parsed = [parse_csv_line(m["value"]) for m in lines]
        assert parsed[0][0] == "HEADER" and parsed[-1] == ("TRAILER", {"file": name, "record_count": 15})
        seqs.append(parsed[0][1]["seq"])
        flags = []
        for _, r in parsed[1:-1]:
            rate = doc[r["rating_group"]]
            expect = -(-int(r["quantity"]) // rate["unit_size"]) * rate["price_per_unit"]
            wrong = abs(float(r["rated_amount"]) - expect) > 0.004
            assert wrong == (r["gt_incident_id"] == DRILL_LABEL)
            assert not wrong or r["rating_group"] == "roam-data"
            over_total += float(r["rated_amount"]) - expect
            flags.append(wrong)
        over_flags.append(any(flags))
    assert over_flags == [True, True, True, False, False, False, False]  # 巻き戻しのあとは正しい料金
    assert abs(over_total - result["over_amount"]) < 0.01 and result["over_amount"] > 0
    last = small.manifest["elements"]["med-roam-01"]["last_seq"]
    assert seqs == list(range(last + 1, last + 8))  # 連番は作ったデータの続き

    # すでに文書と違う設定のタリフでは始めない
    with pytest.raises(SystemExit):
        bad_tariff_release(ocs, JsonlSink(tmp_path / "x.jsonl"), data, small.landing, tariff_id=small.incident(1)["dims"]["tariff_id"], sleep=lambda s: None)
