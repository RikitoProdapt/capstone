"""是正の承認の流れ。単発と一括、上限、本人の承認、2人目の承認、状態の移り変わり、落ちたあとの続き、取り消し。

OCS は simulator/ の代役の実物(opsim.ocs)。保管庫、PostgreSQL、ClickHouse も実物。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

import pytest

from api_support import (BULK_MSISDNS, BULK_TOKENS, INCIDENT, MSISDN_7A, S3A, S7A, S7B, START_BALANCE, T0, env,  # noqa: F401
                         make_env)
from racopilot.adjust import service as adjust
from racopilot.executor import Executor, ExecutorError, OcsClient

SINGLE = {"kind": "credit", "scope": "single", "sub_token": S7A, "amount": 100,
          "reason": "refund of over-charge found by RATING_MISMATCH", "rollback_plan": "reverse the credit in OCS",
          "evidence": [{"type": "finding", "ref": "F-7A-1", "note": "expected 10.00, charged 30.00"}]}
BULK = {"kind": "credit", "scope": "bulk", "incident_id": INCIDENT, "amount": 50, "amount_mode": "fixed",
        "reason": "Rs 50 to every subscriber over-charged by the PP199 tariff error",
        "rollback_plan": "reverse each credit by its OCS credit id", "evidence": [{"type": "incident", "ref": INCIDENT}]}


def _events(e, adjustment_id):
    return [(r["event"], r["outcome"]) for r in e.audit() if r["object_id"] == adjustment_id]


def _ocs_credits(e) -> list[dict]:
    db_path = e.ocs.app.state.store.db_path
    with sqlite3.connect(db_path) as c:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute("SELECT * FROM credit")]


def test_api_adjust_single_credit_full_workflow(env):
    r = env.post("care07", "/adjustments", SINGLE)
    assert r.status_code == 201
    adj = r.json()
    aid = adj["adjustment_id"]
    assert adj["status"] == "proposed" and adj["subscriber_count"] == 1 and adj["total_amount"] == 100.0
    assert adj["requested_by"] == "care07" and adj["missing_approvals"] == ["approver_ops|approver_finance"]
    assert env.balance(MSISDN_7A) == START_BALANCE                      # 承認までは何も動かない

    assert env.post("care07", f"/adjustments/{aid}/approve").status_code == 403     # 承認の役割が無い
    assert env.post("analyst1", f"/adjustments/{aid}/approve").status_code == 403
    assert env.balance(MSISDN_7A) == START_BALANCE

    r = env.post("ops1", f"/adjustments/{aid}/approve", {"comment": "checked the finding"})
    assert r.status_code == 200 and r.json()["approved_by"] == ["ops1"]
    final = env.get("ops1", f"/adjustments/{aid}").json()       # 実行は応答のあとに走り、ここでは終わっている
    assert final["status"] == "reconciled" and final["item_states"]["done"] == 1
    assert final["reconciliation"]["clean"] is True and final["reconciliation"]["amount_credited"] == "100.00"
    assert env.balance(MSISDN_7A) == START_BALANCE + 100
    assert len(_ocs_credits(env)) == 1

    events = _events(env, aid)
    assert events == [("adjustment_proposed", "allowed"), ("access_denied", "denied"), ("access_denied", "denied"),
                      ("approval_granted", "allowed"), ("adjustment_batch_executed", "allowed"),
                      ("adjustment_executed", "allowed"), ("adjustment_reconciled", "allowed")]
    # 同じ trace id で、承認のリクエストから実行までつながる
    spans = env.sql("SELECT name FROM trace_span WHERE trace_id = "
                    "(SELECT trace_id FROM audit_log WHERE event='approval_granted' LIMIT 1)")
    assert {"http.request"} <= {s["name"] for s in spans}
    # 平文の番号は、業務のストアのどこにも残っていない
    assert MSISDN_7A not in env.everything_stored()
    # 提案した本人は自分の分を見られる。他の care agent には見えない
    assert env.get("care07", f"/adjustments/{aid}").status_code == 200
    assert env.get("care03", f"/adjustments/{aid}").status_code == 403
    assert env.get("care03", "/adjustments").json()["items"] == []
    assert len(env.get("ops1", "/adjustments", status="reconciled").json()["items"]) == 1


def test_api_adjust_limits_per_role(env):
    assert env.post("care07", "/adjustments", {**SINGLE, "amount": 500}).status_code == 201
    over = env.post("care07", "/adjustments", {**SINGLE, "amount": 500.01})
    assert over.status_code == 403
    assert env.audit("access_denied", "denied", "care07")[-1]["detail"]["reason"] == "limit_exceeded"
    # care agent は一括も、料金の巻き戻しも提案できない
    assert env.post("care07", "/adjustments", BULK).status_code == 403
    assert env.audit("access_denied", "denied", "care07")[-1]["detail"]["reason"] == "no_limit_for_role"
    assert env.post("analyst1", "/adjustments", {**SINGLE, "amount": 2000.01}).status_code == 403
    assert env.post("analyst1", "/adjustments", {**BULK, "amount": 5001}).status_code == 403
    for user in ("partner1", "retail1", "ops1", "secadmin"):
        assert env.post(user, "/adjustments", SINGLE).status_code == 403
    assert env.sql("SELECT count(*) AS n FROM adjustment")[0]["n"] == 1
    # 無いインシデントの ID を付けて、上限を分けてくぐることはできない
    assert env.post("care07", "/adjustments", {**SINGLE, "amount": 400, "incident_id": "INC-NOPE-1"}).status_code == 404
    assert env.sql("SELECT count(*) AS n FROM adjustment")[0]["n"] == 1

    # 承認する側の上限: ops は単発 2000 まで、finance は 5000 まで
    env.sql("UPDATE approval_limit SET max_per_subscriber = 5000, max_total = 5000"
            " WHERE role = 'ra_analyst' AND action = 'propose' AND kind = 'credit' AND scope = 'single'")
    aid = env.post("analyst1", "/adjustments", {**SINGLE, "amount": 3000}).json()["adjustment_id"]
    r = env.post("ops1", f"/adjustments/{aid}/approve")
    assert r.status_code == 403
    assert env.audit("access_denied", "denied", "ops1")[-1]["detail"]["reason"] == "limit_exceeded"
    assert env.get("ops1", f"/adjustments/{aid}").json()["status"] == "proposed"
    assert env.post("fin1", f"/adjustments/{aid}/approve").status_code == 200
    assert env.get("fin1", f"/adjustments/{aid}").json()["status"] == "reconciled"
    assert env.balance(MSISDN_7A) == START_BALANCE + 3000


def test_api_adjust_requester_cannot_self_approve(env):
    aid = env.post("dual", "/adjustments", SINGLE).json()["adjustment_id"]      # 提案と承認の両方の役割を持つ人
    r = env.post("dual", f"/adjustments/{aid}/approve")
    assert r.status_code == 403
    denied = env.audit("access_denied", "denied", "dual")[-1]
    assert denied["detail"]["reason"] == "self_approval" and denied["object_id"] == aid
    assert env.get("dual", f"/adjustments/{aid}").json()["status"] == "proposed"
    assert env.balance(MSISDN_7A) == START_BALANCE and _ocs_credits(env) == []
    assert env.post("ops1", f"/adjustments/{aid}/approve").status_code == 200


def test_api_adjust_bulk_needs_ops_and_finance_then_executes_in_batches(env, monkeypatch):
    monkeypatch.setattr(adjust, "BATCH_SIZE", 5)
    r = env.post("analyst1", "/adjustments", BULK)
    assert r.status_code == 201
    adj = r.json()
    aid = adj["adjustment_id"]
    # 対象は、インシデントで取りすぎになった加入者(S7A と 12 人)。分析用のストアから決まる
    assert adj["subscriber_count"] == 13 and adj["total_amount"] == 650.0
    assert adj["missing_approvals"] == ["approver_ops", "approver_finance"]
    detail = env.get("analyst1", f"/adjustments/{aid}", items=1000).json()
    assert len(detail["items"]) == 13 and {i["batch_no"] for i in detail["items"]} == {0, 1, 2}
    assert any(e["type"] == "incident" for e in detail["evidence"]) and detail["rollback_plan"]

    r = env.post("ops1", f"/adjustments/{aid}/approve")
    assert r.status_code == 200 and r.json()["status"] == "proposed"
    assert r.json()["missing_approvals"] == ["approver_finance"]
    # 2人目が同じ役割(ops)では足りない。finance が要る
    r = env.post("ops2", f"/adjustments/{aid}/approve")
    assert r.status_code == 403
    assert env.audit("access_denied", "denied", "ops2")[-1]["detail"]["reason"] == "role_already_covered"
    assert env.post("ops1", f"/adjustments/{aid}/approve").status_code == 403           # 同じ人が2回
    assert env.get("ops1", f"/adjustments/{aid}").json()["status"] == "proposed"
    assert _ocs_credits(env) == [] and env.balance(BULK_MSISDNS[0]) == START_BALANCE

    r = env.post("fin1", f"/adjustments/{aid}/approve")
    assert r.status_code == 200 and r.json()["approved_by"] == ["ops1", "fin1"]
    final = env.get("fin1", f"/adjustments/{aid}").json()
    assert final["status"] == "reconciled" and final["item_states"] == {"pending": 0, "done": 13, "failed": 0,
                                                                        "held": 0, "reversed": 0}
    rec = final["reconciliation"]
    assert rec["clean"] and rec["items_done"] == 13 and rec["amount_credited"] == "650.00" and rec["mismatched"] == 0
    for m in (MSISDN_7A, *BULK_MSISDNS):
        assert env.balance(m) == START_BALANCE + 50
    assert len(_ocs_credits(env)) == 13
    # インシデントも更新される
    assert env.get("analyst1", f"/incidents/{INCIDENT}").json()["status"] == "mitigated"
    assert [a["status"] for a in env.get("analyst1", f"/incidents/{INCIDENT}").json()["adjustments"]] == ["reconciled"]
    m = env.get("ops1", "/ops/metrics").json()
    assert m["revenue"]["leakage_recovered"]["credits_refunded"] == 650.0
    assert m["revenue"]["incidents_open"] == 0 and m["adjustments"]["by_status"] == {"reconciled": 1}
    stored = env.everything_stored()
    assert not any(msisdn in stored for msisdn in BULK_MSISDNS)


def test_api_adjust_overcharged_mode_credits_each_subscribers_own_amount(env):
    aid = env.post("analyst1", "/adjustments", {**BULK, "amount": None, "amount_mode": "overcharged"}).json()
    assert aid["total_amount"] == 260.0 and aid["subscriber_count"] == 13
    items = env.get("analyst1", f"/adjustments/{aid['adjustment_id']}", items=100).json()["items"]
    assert sorted({i["amount"] for i in items}) == [20.0]


def test_api_adjust_illegal_transitions_are_rejected(env):
    aid = env.post("analyst1", "/adjustments", SINGLE).json()["adjustment_id"]
    r = env.post("ops1", f"/adjustments/{aid}/reverse", {"reason": "reverse before anything ran"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "illegal_transition"
    assert env.post("ops1", f"/adjustments/{aid}/reject", {"comment": "not justified"}).status_code == 200
    assert env.audit("approval_rejected", "allowed", "ops1")
    for action, body in (("approve", {}), ("reject", {}), ("reverse", {"reason": "reverse a rejected one"})):
        r = env.post("ops2", f"/adjustments/{aid}/{action}", body)
        assert r.status_code == 409, action
    assert env.get("ops1", f"/adjustments/{aid}").json()["status"] == "rejected"
    assert _ocs_credits(env) == []
    # executor は、承認されていない是正を実行しない
    assert env.executor.run(aid) == "rejected" and _ocs_credits(env) == []
    assert env.post("ops1", "/adjustments/00000000-0000-4000-8000-000000000000/approve").status_code == 404
    assert env.post("ops1", "/adjustments/not-a-uuid/approve").status_code == 422

    done = env.post("analyst1", "/adjustments", SINGLE).json()["adjustment_id"]
    env.post("ops1", f"/adjustments/{done}/approve")
    for action in ("approve", "reject"):
        assert env.post("ops2", f"/adjustments/{done}/{action}").status_code == 409
    # 表に無い移り方は、内部の関数でも断る
    with pytest.raises(adjust.WorkflowError):
        adjust.transition(None, {"status": "proposed", "adjustment_id": done}, "executed")
    with pytest.raises(adjust.WorkflowError):
        adjust.transition(None, {"status": "reversed", "adjustment_id": done}, "approved")


class CrashingOcs:
    """n 回目の補償を送ったところで、プロセスが落ちたことにする(OCS には届いたが、こちらは結果を確定していない)。"""

    def __init__(self, real: OcsClient, crash_after: int):
        self._real, self._left = real, crash_after

    def credit(self, *args, **kwargs):
        out = self._real.credit(*args, **kwargs)
        self._left -= 1
        if self._left <= 0:
            raise KeyboardInterrupt("simulated crash")
        return out

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_api_adjust_crash_resume_does_not_double_credit(make_env, monkeypatch):
    monkeypatch.setattr(adjust, "BATCH_SIZE", 5)
    e = make_env(auto_execute=False)            # 通知を受ける executor を置かない。実行は下で手で動かす
    aid = e.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    e.post("ops1", f"/adjustments/{aid}/approve")
    assert e.post("fin1", f"/adjustments/{aid}/approve").json()["status"] == "approved"
    assert _ocs_credits(e) == []

    real = OcsClient(http=e.ocs, backoff=0.0)
    with pytest.raises(KeyboardInterrupt):
        Executor(e.pg_dsn, e.vault.msisdns, CrashingOcs(real, crash_after=7)).run(aid)
    # 1バッチ目(5件)は確定済み。2バッチ目は2件が OCS に届いたが、こちらでは確定していない
    mid = e.get("ops1", f"/adjustments/{aid}").json()
    assert mid["status"] == "approved" and mid["item_states"]["done"] == 5 and mid["item_states"]["pending"] == 8
    assert len(_ocs_credits(e)) == 7

    # OCS が「処理は済んだが、応答は失敗」を1回返しても、同じキーの送り直しで2回足されない
    assert e.ocs.post("/faults", json={"mode": "error_after_apply", "path_prefix": "/credits", "method": "POST",
                                       "status": 503, "count": 1}).status_code == 201
    assert Executor(e.pg_dsn, e.vault.msisdns, real).run(aid) == "reconciled"
    credits = _ocs_credits(e)
    assert len(credits) == 13 and len({c["idempotency_key"] for c in credits}) == 13
    for m in (MSISDN_7A, *BULK_MSISDNS):
        assert e.balance(m) == START_BALANCE + 50
    final = e.get("ops1", f"/adjustments/{aid}").json()
    assert final["item_states"]["done"] == 13 and final["reconciliation"]["clean"] is True
    # もう一度動かしても何も起きない
    assert Executor(e.pg_dsn, e.vault.msisdns, real).run(aid) == "reconciled"
    assert Executor(e.pg_dsn, e.vault.msisdns, real).resume_all() == []
    assert len(_ocs_credits(e)) == 13 and len(e.audit("adjustment_executed")) == 1


def test_api_adjust_ocs_outage_keeps_state_and_resumes(make_env):
    e = make_env(auto_execute=False)
    aid = e.post("analyst1", "/adjustments", SINGLE).json()["adjustment_id"]
    e.post("ops1", f"/adjustments/{aid}/approve")
    e.ocs.post("/faults", json={"mode": "error", "path_prefix": "/credits", "status": 503})
    with pytest.raises(ExecutorError):
        e.executor.run(aid)
    assert e.get("ops1", f"/adjustments/{aid}").json()["status"] == "approved"
    failed = e.audit("adjustment_execution_failed", "error")
    assert failed and failed[-1]["detail"]["resumable"] is True and MSISDN_7A not in json.dumps(failed[-1]["detail"])
    e.ocs.delete("/faults")
    assert e.executor.resume_all() == [(aid, "reconciled")]
    assert e.balance(MSISDN_7A) == START_BALANCE + 100


def test_api_adjust_reversal_needs_the_same_approvals_as_the_original(env):
    """取り消しは依頼だけでは動かない。元と同じ役割の、別々の人(依頼した本人を除く)の承認がそろって初めて動く。"""
    aid = env.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    env.post("ops1", f"/adjustments/{aid}/approve")
    env.post("fin1", f"/adjustments/{aid}/approve")
    assert env.balance(BULK_MSISDNS[3]) == START_BALANCE + 50

    assert env.post("care07", f"/adjustments/{aid}/reverse", {"reason": "care may not ask for this"}).status_code == 403
    assert env.post("ops1", f"/adjustments/{aid}/reverse", {"reason": "x"}).status_code == 422
    assert env.post("ops2", f"/adjustments/{aid}/reverse/approve").status_code == 409      # 依頼が無い
    r = env.post("ops1", f"/adjustments/{aid}/reverse", {"reason": "credit issued for the wrong incident"})
    assert r.status_code == 202
    asked = r.json()
    assert asked["status"] == "reconciled" and asked["reversal"]["state"] == "requested"
    assert asked["reversal"]["requested_by"] == "ops1"
    assert asked["reversal"]["missing_approvals"] == ["approver_ops", "approver_finance"]
    # 承認の役割を持つ1人が依頼しただけでは、何も戻らない(レビューで見つかった穴)
    assert env.balance(BULK_MSISDNS[3]) == START_BALANCE + 50
    assert all(c["status"] == "applied" for c in _ocs_credits(env))
    assert env.post("fin1", f"/adjustments/{aid}/reverse", {"reason": "ask a second time"}).status_code == 409

    assert env.post("ops1", f"/adjustments/{aid}/reverse/approve").status_code == 403      # 依頼した本人
    assert env.audit("access_denied", "denied", "ops1")[-1]["detail"]["reason"] == "self_approval"
    assert env.post("analyst1", f"/adjustments/{aid}/reverse/approve").status_code == 403  # 承認の役割が無い
    r = env.post("ops2", f"/adjustments/{aid}/reverse/approve", {"comment": "agree"})
    assert r.status_code == 200 and r.json()["reversal"]["missing_approvals"] == ["approver_finance"]
    assert env.post("ops2", f"/adjustments/{aid}/reverse/approve").status_code == 403      # 同じ人が2回
    assert env.post("dual", f"/adjustments/{aid}/reverse/approve").status_code == 403      # 同じ役割(ops)の2人目
    assert env.audit("access_denied", "denied", "dual")[-1]["detail"]["reason"] == "role_already_covered"
    assert env.balance(BULK_MSISDNS[3]) == START_BALANCE + 50                              # まだ動かない
    assert env.get("ops1", f"/adjustments/{aid}").json()["status"] == "reconciled"

    assert env.post("fin1", f"/adjustments/{aid}/reverse/approve").status_code == 200
    final = env.get("fin1", f"/adjustments/{aid}").json()
    assert final["status"] == "reversed" and final["item_states"]["reversed"] == 13
    assert final["reversal"]["state"] == "done"
    assert [a["approver"] for a in final["reversal"]["approvals"]] == ["ops2", "fin1"]
    for m in (MSISDN_7A, *BULK_MSISDNS):
        assert env.balance(m) == START_BALANCE
    assert all(c["status"] == "reversed" for c in _ocs_credits(env))
    assert env.get("analyst1", f"/incidents/{INCIDENT}").json()["status"] == "open"
    events = [e for e, o in _events(env, aid) if o == "allowed"]
    assert events[-4:] == ["reversal_requested", "reversal_approved", "reversal_approved", "adjustment_reversed"]
    assert env.post("fin1", f"/adjustments/{aid}/reverse", {"reason": "reverse it a second time"}).status_code == 409
    for m in BULK_MSISDNS:
        assert env.balance(m) == START_BALANCE


def test_api_adjust_reversal_limits_apply_and_request_can_be_rejected(env):
    # 単発 100: 取り消しも承認者1人。ただし依頼した本人ではない人
    aid = env.post("care07", "/adjustments", SINGLE).json()["adjustment_id"]
    env.post("ops1", f"/adjustments/{aid}/approve")
    assert env.balance(MSISDN_7A) == START_BALANCE + 100
    assert env.post("analyst1", f"/adjustments/{aid}/reverse", {"reason": "analyst asks to undo it"}).status_code == 202
    assert env.balance(MSISDN_7A) == START_BALANCE + 100
    assert env.post("ops2", f"/adjustments/{aid}/reverse/reject", {"comment": "the credit is right"}).status_code == 200
    after = env.get("ops1", f"/adjustments/{aid}").json()
    assert after["status"] == "reconciled" and after["reversal"] is None
    assert env.audit("reversal_rejected", "allowed", "ops2")
    assert env.post("ops2", f"/adjustments/{aid}/reverse", {"reason": "approver asks, another must approve"}).status_code == 202
    assert env.post("ops2", f"/adjustments/{aid}/reverse/approve").status_code == 403
    # 役割ごとの上限は、取り消す額にも効く
    env.sql("UPDATE approval_limit SET max_per_subscriber = 50 WHERE role = 'approver_ops' AND action = 'approve'"
            " AND kind = 'credit' AND scope = 'single'")
    assert env.post("ops1", f"/adjustments/{aid}/reverse/approve").status_code == 403
    assert env.audit("access_denied", "denied", "ops1")[-1]["detail"]["reason"] == "limit_exceeded"
    assert env.balance(MSISDN_7A) == START_BALANCE + 100
    assert env.post("fin1", f"/adjustments/{aid}/reverse/approve").status_code == 200
    assert env.get("ops1", f"/adjustments/{aid}").json()["status"] == "reversed"
    assert env.balance(MSISDN_7A) == START_BALANCE


def test_api_adjust_tariff_rollback_and_settlement_hold(env):
    rollback = {"kind": "tariff_rollback", "scope": "bulk", "tariff_id": "PP199", "to_version": "2",
                "incident_id": INCIDENT, "reason": "config_version 3 triples the data rate",
                "rollback_plan": "roll forward to version 3 again", "evidence": [{"type": "incident", "ref": INCIDENT}]}
    assert env.post("analyst1", "/adjustments", {**rollback, "tariff_id": "NOPE"}).status_code == 404
    assert env.post("analyst1", "/adjustments", {**rollback, "scope": "single"}).status_code == 422
    aid = env.post("analyst1", "/adjustments", rollback).json()["adjustment_id"]
    assert env.ocs.get("/tariff-config/PP199").json()["active_version"] == 3
    assert env.post("fin1", f"/adjustments/{aid}/approve").json()["missing_approvals"] == ["approver_ops"]
    assert env.ocs.get("/tariff-config/PP199").json()["active_version"] == 3       # 1人では動かない
    env.post("ops1", f"/adjustments/{aid}/approve")
    final = env.get("ops1", f"/adjustments/{aid}").json()
    assert final["status"] == "reconciled" and final["reconciliation"]["actual_version"] == "2"
    assert final["reconciliation"]["previous_version"] == "3"
    assert env.ocs.get("/tariff-config/PP199").json()["active_version"] == 2
    changes = env.get("analyst1", "/tariffs/changes").json()["changes"]
    assert changes[0]["kind"] == "rollback" and changes[0]["source"] == f"adjustment:{aid}"
    # 取り消すと、元の版に戻る
    env.post("analyst1", f"/adjustments/{aid}/reverse", {"reason": "rollback was applied to the wrong plan"})
    assert env.ocs.get("/tariff-config/PP199").json()["active_version"] == 2       # 依頼だけでは戻らない
    env.post("ops1", f"/adjustments/{aid}/reverse/approve")
    assert env.ocs.get("/tariff-config/PP199").json()["active_version"] == 2       # 1人でも戻らない
    env.post("fin1", f"/adjustments/{aid}/reverse/approve")
    assert env.get("ops1", f"/adjustments/{aid}").json()["status"] == "reversed"
    assert env.ocs.get("/tariff-config/PP199").json()["active_version"] == 3

    hold = {"kind": "settlement_hold", "scope": "single", "partner_id": "PRT01", "usage_date": "2026-12-11",
            "reason": "partner settlement count differs from our usage", "rollback_plan": "release the hold in OCS",
            "evidence": [{"type": "alarm", "ref": "AL-1"}]}
    hid = env.post("analyst1", "/adjustments", hold).json()["adjustment_id"]
    env.post("ops1", f"/adjustments/{hid}/approve")
    assert env.get("ops1", f"/adjustments/{hid}").json()["status"] == "reconciled"
    holds = env.ocs.get("/settlement-holds").json()
    assert [(h["partner_id"], h["usage_date"], h["status"]) for h in holds] == [("PRT01", "2026-12-11", "held")]
    # 保留の参照が失われていると解けない。取り消しは失敗として記録され、状態は reconciled のまま(解くのは次の試験)
    env.sql("UPDATE adjustment SET params = params - '_hold_ref' WHERE adjustment_id = %s", (hid,))
    env.post("ops1", f"/adjustments/{hid}/reverse", {"reason": "the hold is no longer needed"})
    assert env.post("ops2", f"/adjustments/{hid}/reverse/approve").status_code == 200
    assert env.get("ops1", f"/adjustments/{hid}").json()["status"] == "reconciled"
    assert env.audit("adjustment_reversed", "error")
    assert [h["status"] for h in env.ocs.get("/settlement-holds").json()] == ["held"]


def test_api_adjust_unknown_subscriber_in_vault_is_reported_not_hidden(make_env):
    """保管庫で平文に戻せない加入者がいたら、その分は failed になり、reconciled にはしない。"""
    e = make_env(auto_execute=False)
    aid = e.post("analyst1", "/adjustments", {**SINGLE, "sub_token": S3A}).json()["adjustment_id"]
    e.post("ops1", f"/adjustments/{aid}/approve")
    assert Executor(e.pg_dsn, lambda tokens: {}, OcsClient(http=e.ocs, backoff=0.0)).run(aid) == "executed"
    final = e.get("ops1", f"/adjustments/{aid}").json()
    assert final["item_states"]["failed"] == 1 and final["reconciliation"]["clean"] is False
    assert e.audit("adjustment_reconciled", "error") and _ocs_credits(e) == []


# --- 独立レビューで見つかった穴 ---

ROLLBACK = {"kind": "tariff_rollback", "scope": "bulk", "tariff_id": "PP199", "to_version": "2",
            "incident_id": INCIDENT, "reason": "config_version 3 triples the data rate",
            "rollback_plan": "roll forward to version 3 again", "evidence": [{"type": "incident", "ref": INCIDENT}]}


def test_api_adjust_unknown_tariff_version_is_refused_at_proposal(env):
    for bad in ("9.9.9", "7", "3x"):
        r = env.post("analyst1", "/adjustments", {**ROLLBACK, "to_version": bad})
        assert r.status_code == 422 and r.json()["error"]["code"] == "unknown_tariff_version", bad
    assert env.sql("SELECT count(*) AS n FROM adjustment")[0]["n"] == 0


def test_api_adjust_ocs_refusal_ends_in_failed_and_the_executor_keeps_working(env):
    """OCS が 4xx で断った是正は failed で終わり、監査記録に残る。executor はそのあとの是正も進める。"""
    # 記録にはあるが、OCS は知らない版(記録と OCS がずれた場合)
    env.sql("INSERT INTO tariff_change (tariff_id, kind, version, changed_at, source)"
            " VALUES ('PP199', 'config_release', '7', now(), 'NE_TEST')")
    aid = env.post("analyst1", "/adjustments", {**ROLLBACK, "to_version": "7"}).json()["adjustment_id"]
    env.post("ops1", f"/adjustments/{aid}/approve")
    assert env.post("fin1", f"/adjustments/{aid}/approve").status_code == 200       # 実行は応答のあと。API は落ちない
    final = env.get("ops1", f"/adjustments/{aid}").json()
    assert final["status"] == "failed"
    assert final["failure"]["operation"] == "rollback_tariff" and 400 <= final["failure"]["http_status"] < 500
    assert env.ocs.get("/tariff-config/PP199").json()["active_version"] == 3
    failed = [r for r in env.audit("adjustment_execution_failed", "error") if r["object_id"] == aid]
    assert len(failed) == 1 and failed[0]["detail"]["status"] == "failed" and failed[0]["detail"]["resumable"] is False
    # failed は終わりの状態。承認も取り消しもやり直しもできない
    for action, body in (("approve", {}), ("reverse", {"reason": "reverse a failed one"}), ("retry", {})):
        assert env.post("ops2", f"/adjustments/{aid}/{action}", body).status_code == 409, action
    assert env.get("ops1", "/adjustments", status="failed").json()["items"][0]["adjustment_id"] == aid
    # 続きの仕事: やり残しの一覧にも入らず、次の是正は普通に進む
    assert env.executor.resume_all() == []
    assert env.executor.run(aid) == "failed"
    nxt = env.post("care07", "/adjustments", SINGLE).json()["adjustment_id"]
    env.post("ops1", f"/adjustments/{nxt}/approve")
    assert env.get("ops1", f"/adjustments/{nxt}").json()["status"] == "reconciled"


def test_api_adjust_one_broken_adjustment_does_not_stop_the_resume_loop(make_env):
    e = make_env(auto_execute=False)
    first = e.post("analyst1", "/adjustments", SINGLE).json()["adjustment_id"]
    e.post("ops1", f"/adjustments/{first}/approve")
    second = e.post("analyst1", "/adjustments", {**SINGLE, "sub_token": S3A}).json()["adjustment_id"]
    e.post("ops1", f"/adjustments/{second}/approve")
    real = e.vault.msisdns

    def broken_for_first(tokens):
        if S7A in tokens:
            raise RuntimeError("vault lookup blew up with " + MSISDN_7A)     # 文に平文が入っていても、記録には出ない
        return real(tokens)

    ex = Executor(e.pg_dsn, broken_for_first, OcsClient(http=e.ocs, backoff=0.0))
    assert ex.resume_all() == [(first, "approved"), (second, "reconciled")]
    row = [r for r in e.audit("adjustment_execution_failed", "error") if r["object_id"] == first][-1]
    assert row["detail"]["error_type"] == "RuntimeError" and row["detail"]["resumable"] is True
    assert MSISDN_7A not in json.dumps(row["detail"])
    # 続けて失敗すると、人の確認待ちになり、自動では触らなくなる(監査記録も増えない)
    ex.resume_all()
    ex.resume_all()
    assert e.get("ops1", f"/adjustments/{first}").json()["needs_attention"] is True
    n = len(e.audit("adjustment_execution_failed"))
    assert ex.resume_all() == [] and len(e.audit("adjustment_execution_failed")) == n
    # 原因を直して、人がやり直しを指示する
    assert e.post("ops1", f"/adjustments/{first}/retry").status_code == 202
    assert e.executor.resume_all() == [(first, "reconciled")]
    assert e.balance(MSISDN_7A) == START_BALANCE + 100


def test_api_adjust_partly_failed_bulk_can_be_retried_or_reversed(make_env, monkeypatch):
    monkeypatch.setattr(adjust, "BATCH_SIZE", 5)
    e = make_env(auto_execute=False)
    aid = e.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    e.post("ops1", f"/adjustments/{aid}/approve")
    e.post("fin1", f"/adjustments/{aid}/approve")
    real = e.vault.msisdns
    missing = {S7A}
    partial = Executor(e.pg_dsn, lambda tokens: {t: m for t, m in real(tokens).items() if t not in missing},
                       OcsClient(http=e.ocs, backoff=0.0))
    assert partial.run(aid) == "executed"
    mid = e.get("ops1", f"/adjustments/{aid}").json()
    assert mid["item_states"] == {"pending": 0, "done": 12, "failed": 1, "held": 0, "reversed": 0}
    assert mid["needs_attention"] is True and mid["reconciliation"]["clean"] is False
    # バッチごとに、確定と同じトランザクションで監査記録が残る
    batches = [r["detail"] for r in e.audit("adjustment_batch_executed") if r["object_id"] == aid]
    assert [(b["batch_no"], b["items"]) for b in batches] == [(0, 5), (1, 5), (2, 3)]
    assert sum(b["done"] for b in batches) == 12 and sum(b["failed"] for b in batches) == 1
    # 再起動しても、同じ突き合わせを繰り返さず、監査記録も増えない
    n = len(e.audit())
    assert partial.resume_all() == [] and e.executor.resume_all() == []
    assert partial.run(aid) == "executed" and len(e.audit()) == n

    # やり直しは、承認の役割を持つ人の明示の操作
    assert e.post("analyst1", f"/adjustments/{aid}/retry").status_code == 403
    r = e.post("ops1", f"/adjustments/{aid}/retry", {"comment": "vault entry restored"})
    assert r.status_code == 202 and r.json()["item_states"]["pending"] == 1 and r.json()["needs_attention"] is False
    assert e.audit("adjustment_retry_requested", "allowed", "ops1")
    assert e.executor.resume_all() == [(aid, "reconciled")]
    done = e.get("ops1", f"/adjustments/{aid}").json()
    assert done["item_states"]["done"] == 13 and done["reconciliation"]["clean"] is True
    credits = _ocs_credits(e)
    assert len(credits) == 13 and len({c["idempotency_key"] for c in credits}) == 13
    for m in (MSISDN_7A, *BULK_MSISDNS):
        assert e.balance(m) == START_BALANCE + 50
    assert e.post("ops1", f"/adjustments/{aid}/retry").status_code == 409            # もう、やり直すものが無い


def test_api_adjust_credit_is_held_when_the_ledger_cannot_confirm_the_holder(make_env):
    """番号は解約のあと別の人に割り当て直される(sub_token は同じ)。取りすぎた時期の持ち主が今の持ち主だと
    台帳で確かめられない加入者には補償を送らず、保留にして人に回す。台帳が直れば、やり直しで送られる。"""
    e = make_env(auto_execute=False)
    gone, unknown = BULK_TOKENS[0], BULK_TOKENS[1]
    e.sql("UPDATE subscriber_profile SET holder_since = %s WHERE sub_token = %s",
          (T0 + timedelta(hours=6), S7A))                                     # 取りすぎの後に、別の人に割り当て直された
    e.sql("UPDATE subscriber_profile SET deactivated_at = %s WHERE sub_token = %s", (T0 + timedelta(days=1), gone))
    e.sql("DELETE FROM subscriber_profile WHERE sub_token = %s", (unknown,))
    aid = e.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    e.post("ops1", f"/adjustments/{aid}/approve")
    e.post("fin1", f"/adjustments/{aid}/approve")
    assert e.executor.run(aid) == "executed"
    mid = e.get("ops1", f"/adjustments/{aid}", items=100).json()
    assert mid["item_states"] == {"pending": 0, "done": 10, "failed": 0, "held": 3, "reversed": 0}
    assert {i["sub_token"]: i["held_reason"] for i in mid["items"] if i["state"] == "held"} == {
        S7A: "holder_changed", gone: "deactivated", unknown: "not_in_ledger"}
    assert mid["needs_attention"] is True and mid["reconciliation"]["clean"] is False
    assert mid["reconciliation"]["items_held"] == 3
    assert e.audit("adjustment_items_held", "denied")
    assert e.balance(MSISDN_7A) == START_BALANCE and e.balance(BULK_MSISDNS[0]) == START_BALANCE
    assert len(_ocs_credits(e)) == 10

    # 台帳を確かめ直したら、S7A は前から同じ持ち主だった。やり直すと S7A だけ送られ、残りはまた保留
    e.sql("UPDATE subscriber_profile SET holder_since = '2024-01-01T00:00:00Z' WHERE sub_token = %s", (S7A,))
    assert e.post("ops1", f"/adjustments/{aid}/retry").status_code == 202
    e.executor.resume_all()
    after = e.get("ops1", f"/adjustments/{aid}").json()
    assert after["item_states"] == {"pending": 0, "done": 11, "failed": 0, "held": 2, "reversed": 0}
    assert e.balance(MSISDN_7A) == START_BALANCE + 50 and len(_ocs_credits(e)) == 11


def test_api_adjust_partly_failed_bulk_can_reverse_what_was_applied(make_env):
    e = make_env(auto_execute=False)
    aid = e.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    e.post("ops1", f"/adjustments/{aid}/approve")
    e.post("fin1", f"/adjustments/{aid}/approve")
    real = e.vault.msisdns
    partial = Executor(e.pg_dsn, lambda tokens: {t: m for t, m in real(tokens).items() if t != S7A},
                       OcsClient(http=e.ocs, backoff=0.0))
    assert partial.run(aid) == "executed"
    assert e.balance(BULK_MSISDNS[0]) == START_BALANCE + 50 and e.balance(MSISDN_7A) == START_BALANCE
    # executed のままでも、実行できた分は取り消せる(承認は元と同じ)
    assert e.post("analyst1", f"/adjustments/{aid}/reverse", {"reason": "give up and undo the 12 applied"}).status_code == 202
    assert e.post("ops1", f"/adjustments/{aid}/retry").status_code == 409            # 取り消しの依頼がある間は、やり直せない
    e.post("ops1", f"/adjustments/{aid}/reverse/approve")
    assert e.executor.resume_all() == []                                              # 承認がそろうまで動かない
    assert e.post("fin1", f"/adjustments/{aid}/reverse/approve").status_code == 200
    assert e.executor.resume_all() == [(aid, "reversed")]
    final = e.get("ops1", f"/adjustments/{aid}").json()
    assert final["status"] == "reversed" and final["item_states"] == {"pending": 0, "done": 0, "failed": 1,
                                                                      "held": 0, "reversed": 12}
    for m in BULK_MSISDNS:
        assert e.balance(m) == START_BALANCE
    assert e.audit("adjustment_reversed", "allowed")[-1]["detail"]["from_status"] == "executed"


def test_api_adjust_same_compensation_cannot_be_split_or_repeated(env):
    """care_agent の1加入者あたりの上限(500)を、小分けの提案でくぐれない。一括は重なりを断る。"""
    limit = env.sql("SELECT max_per_subscriber AS m FROM approval_limit WHERE role='care_agent' AND action='propose'"
                    " AND kind='credit' AND scope='single'")[0]["m"]
    assert limit == 500
    made = []
    for i in range(4):
        r = env.post("care07", "/adjustments", {**SINGLE, "amount": 200, "reason": f"part {i} of the same refund"})
        made.append(r)
    assert [r.status_code for r in made] == [201, 201, 403, 403]                     # 200 + 200 までは通り、600 からは上限
    assert env.audit("access_denied", "denied", "care07")[-1]["detail"]["reason"] == "limit_exceeded"
    second = made[1].json()
    assert second["params"]["overlaps_with"] == [made[0].json()["adjustment_id"]]     # 重なりは見える
    # 却下されたものは数えない
    env.post("ops1", f"/adjustments/{made[0].json()['adjustment_id']}/reject", {"comment": "duplicate"})
    assert env.post("care07", "/adjustments", {**SINGLE, "amount": 200, "reason": "after one was rejected"}).status_code == 201
    # 承認の側の上限も、合計で見る(ops の単発の上限を、生きている合計が超える)
    env.sql("UPDATE approval_limit SET max_per_subscriber = 300 WHERE role = 'approver_ops' AND action = 'approve'"
            " AND kind = 'credit' AND scope = 'single'")
    assert env.post("ops1", f"/adjustments/{second['adjustment_id']}/approve").status_code == 403
    assert env.balance(MSISDN_7A) == START_BALANCE

    # 一括: 同じインシデントの同じ加入者に、生きている補償があれば断る
    first = env.post("analyst1", "/adjustments", BULK)
    assert first.status_code == 201
    again = env.post("analyst1", "/adjustments", {**BULK, "reason": "the same incident compensated a second time"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "overlapping_adjustment"
    env.post("ops1", f"/adjustments/{first.json()['adjustment_id']}/reject", {"comment": "wrong amount"})
    assert env.post("analyst1", "/adjustments", BULK).status_code == 201


def _approve_all(e, aid):
    assert e.post("ops1", f"/adjustments/{aid}/approve").status_code == 200
    if e.get("ops1", f"/adjustments/{aid}").json()["status"] == "proposed":
        assert e.post("fin1", f"/adjustments/{aid}/approve").status_code == 200


def test_api_adjust_single_is_stopped_by_a_live_bulk_unless_declared_separate(env):
    """一括が先: その加入者を含む生きている一括があると、単発は止まる。別件と明示すれば通る(B3)。"""
    bulk = env.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    r = env.post("care07", "/adjustments", SINGLE)
    assert r.status_code == 409 and r.json()["error"]["code"] == "covered_by_bulk_credit"
    assert bulk in r.json()["error"]["message"]
    # お客様対応は請求の画面で、その一括を見て「一括に任せる」と決められる
    credits = env.get("care07", f"/subscribers/{S7A}/bill").json()["credits"]
    assert [(c["adjustment_id"], c["scope"], c["incident_id"], c["amount"], c["live"]) for c in credits] == [
        (bulk, "bulk", INCIDENT, 50.0, True)]
    assert env.get("care07", f"/subscribers/{S7B}/bill").json()["credits"] == []
    # 別件だと明示すれば通り、承認もできる(承認者には重なりが見える)
    r = env.post("care07", "/adjustments", {**SINGLE, "separate": True, "reason": "goodwill for a dropped call"})
    assert r.status_code == 201 and r.json()["params"] == {"separate": True, "overlaps_bulk": [bulk]}
    assert env.post("ops1", f"/adjustments/{r.json()['adjustment_id']}/approve").status_code == 200
    assert env.post("analyst1", "/adjustments", {**BULK, "separate": True}).status_code == 422


def test_api_adjust_pending_single_cannot_be_approved_after_a_bulk_covers_the_subscriber(env):
    single = env.post("care07", "/adjustments", SINGLE).json()["adjustment_id"]
    bulk = env.post("analyst1", "/adjustments", BULK).json()
    assert bulk["subscriber_count"] == 13 and "netted" not in bulk["params"]   # 提案のままの単発は差し引かない
    r = env.post("ops1", f"/adjustments/{single}/approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "covered_by_bulk_credit"
    assert env.get("ops1", f"/adjustments/{single}").json()["status"] == "proposed"
    # 一括が却下されれば、単発は承認できる
    env.post("ops1", f"/adjustments/{bulk['adjustment_id']}/reject", {"comment": "wrong scope"})
    assert env.post("ops1", f"/adjustments/{single}/approve").status_code == 200


def test_api_adjust_bulk_nets_off_singles_already_paid(env):
    """単発が先: 一括は、既に払った単発の額を1人あたりの額から差し引き、差し引いた額を残す(B3)。"""
    small = env.post("care07", "/adjustments", {**SINGLE, "amount": 20}).json()["adjustment_id"]
    _approve_all(env, small)
    assert env.get("ops1", f"/adjustments/{small}").json()["status"] == "reconciled"
    r = env.post("analyst1", "/adjustments", BULK)
    assert r.status_code == 201, r.text
    adj = r.json()
    assert adj["subscriber_count"] == 13 and adj["total_amount"] == 650.0 - 20
    assert adj["params"]["netted"] == {"subscribers": 1, "amount": "20.00", "excluded": 0, "against": [small]}
    items = {i["sub_token"]: i for i in env.get("analyst1", f"/adjustments/{adj['adjustment_id']}", items=100).json()["items"]}
    assert (items[S7A]["amount"], items[S7A]["netted"]) == (30.0, 20.0)
    _approve_all(env, adj["adjustment_id"])
    assert env.balance(MSISDN_7A) == START_BALANCE + 50                       # 単発 20 + 一括 30
    assert env.balance(BULK_MSISDNS[0]) == START_BALANCE + 50


def test_api_adjust_bulk_excludes_subscribers_already_paid_in_full_and_keeps_declared_separate_singles(env):
    big = env.post("care07", "/adjustments", {**SINGLE, "amount": 60}).json()["adjustment_id"]
    _approve_all(env, big)
    adj = env.post("analyst1", "/adjustments", BULK).json()
    assert adj["subscriber_count"] == 12 and adj["params"]["netted"]["excluded"] == 1
    items = env.get("analyst1", f"/adjustments/{adj['adjustment_id']}", items=100).json()["items"]
    assert S7A not in {i["sub_token"] for i in items}
    env.post("ops1", f"/adjustments/{adj['adjustment_id']}/reject", {"comment": "retry with separate"})
    # 別件と明示した単発(一括が出る前でも)は差し引かない
    sep = env.post("care07", "/adjustments", {**SINGLE, "amount": 15, "reason": "goodwill for a dropped call",
                                              "separate": True}).json()["adjustment_id"]
    _approve_all(env, sep)
    bulk2 = env.post("analyst1", "/adjustments", {**BULK, "reason": "Rs 50 to every subscriber, second proposal"}).json()
    assert bulk2["params"]["netted"]["against"] == [big] and bulk2["subscriber_count"] == 12
    credits = env.get("care07", f"/subscribers/{S7A}/bill").json()["credits"]
    assert {c["adjustment_id"]: c["separate"] for c in credits if c["scope"] == "single"} == {big: False, sep: True}


def test_api_adjust_settlement_hold_can_be_released_through_the_reversal_flow(env):
    """止めた精算を解く(WORKFLOWS.md の P7): 取り消しの依頼と、別の承認者の承認で、executor が OCS に解かせる。"""
    hold = {"kind": "settlement_hold", "scope": "single", "incident_id": INCIDENT, "partner_id": "AREX1",
            "usage_date": "2026-12-11", "reason": "settlement file short against usage", "rollback_plan":
            "release the hold once the partner re-sends", "evidence": [{"type": "incident", "ref": INCIDENT}]}
    aid = env.post("analyst1", "/adjustments", hold).json()["adjustment_id"]
    assert env.post("ops1", f"/adjustments/{aid}/approve").status_code == 200
    done = env.get("ops1", f"/adjustments/{aid}").json()
    assert done["status"] == "reconciled"
    ref = done["reconciliation"]["hold_ref"]
    assert [h["status"] for h in env.ocs.get("/settlement-holds").json() if h["hold_id"] == ref] == ["held"]
    assert env.post("analyst1", f"/adjustments/{aid}/reverse", {"reason": "partner re-sent the settlement file"}).status_code == 202
    assert env.post("analyst1", f"/adjustments/{aid}/reverse/approve").status_code == 403          # 依頼した本人は承認できない
    assert env.post("ops2", f"/adjustments/{aid}/reverse/approve").status_code == 200          # 精算の保留は運用の承認者
    final = env.get("ops1", f"/adjustments/{aid}").json()
    assert final["status"] == "reversed" and final["reversal"]["state"] == "done"
    assert [h["status"] for h in env.ocs.get("/settlement-holds").json() if h["hold_id"] == ref] == ["released"]
    assert env.audit("adjustment_reversed", "allowed")[-1]["object_id"] == aid


def test_api_adjust_each_failed_item_says_why_and_the_reasons_are_counted(make_env):
    """対象ごとの失敗の理由(WORKFLOWS.md の P4): 承認者は、理由を見てやり直すか取り消すかを決める。"""
    e = make_env(auto_execute=False)
    aid = e.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    e.post("ops1", f"/adjustments/{aid}/approve")
    e.post("fin1", f"/adjustments/{aid}/approve")
    real = e.vault.msisdns
    gone = BULK_TOKENS[0]

    def resolve(tokens):
        out = {t: m for t, m in real(tokens).items() if t != gone}       # 1人は保管庫に無い
        if S7A in out:
            out[S7A] = "9999999999"                                        # 1人は OCS が知らない番号
        return out

    assert Executor(e.pg_dsn, resolve, OcsClient(http=e.ocs, backoff=0.0)).run(aid) == "executed"
    head = e.get("ops1", f"/adjustments/{aid}").json()
    assert head["item_states"]["failed"] == 2
    assert head["item_issues"] == {"failed": {"not_in_vault": 1, "ocs_not_found": 1}, "held": {}}
    failed = e.get("ops1", f"/adjustments/{aid}/items", state="failed").json()
    assert failed["item_issues"] == head["item_issues"]
    assert {i["sub_token"]: i["failure"] for i in failed["items"]} == {
        gone: {"reason": "not_in_vault", "http_status": None}, S7A: {"reason": "ocs_not_found", "http_status": 404}}
    done = e.get("ops1", f"/adjustments/{aid}/items", state="done").json()["items"]
    assert len(done) == 11 and all(i["failure"] is None for i in done)
    assert all(i["failure"] is None for i in e.get("ops1", f"/adjustments/{aid}", items=100).json()["items"]
               if i["state"] == "done")
    # やり直すと理由は消え、うまくいけば failed も無くなる
    assert e.post("ops1", f"/adjustments/{aid}/retry", {"comment": "vault and OCS fixed"}).status_code == 202
    e.executor.resume_all()
    after = e.get("ops1", f"/adjustments/{aid}").json()
    assert after["item_states"]["failed"] == 0 and after["item_issues"] == {"failed": {}, "held": {}}
    assert "9999999999" not in e.everything_stored()


def test_api_ops_metrics_net_off_credits_paid_against_open_incidents(env):
    """運用の指標: 取りすぎのうち、まだ返していない額は、払った補償を差し引く。払った額は突き合わせ前でも数える。"""
    before = env.get("ops1", "/ops/metrics").json()["revenue"]
    assert before["revenue_at_risk"]["overcharged_outstanding"] == before["revenue_at_risk"]["overcharged"] == 260.0
    aid = env.post("care07", "/adjustments", {**SINGLE, "incident_id": INCIDENT}).json()["adjustment_id"]
    assert env.post("ops1", f"/adjustments/{aid}/approve").status_code == 200
    m = env.get("ops1", "/ops/metrics").json()["revenue"]
    assert m["leakage_recovered"]["credits_paid"] == 100.0 and m["leakage_recovered"]["paid_items"] == 1
    # 補償が済むとインシデントは手当て済みになり、開いた件の取りすぎからは外れる
    assert env.get("analyst1", f"/incidents/{INCIDENT}").json()["status"] == "mitigated"
    assert m["revenue_at_risk"]["overcharged_outstanding"] == 0.0
    # 同じ件がまた開いたとき(新しいアラームが来た): 総額はそのまま、まだ返していない額は払った分を差し引く
    env.sql("UPDATE incident SET status = 'open' WHERE incident_id = %s", (INCIDENT,))
    m = env.get("ops1", "/ops/metrics").json()["revenue"]
    assert m["revenue_at_risk"]["overcharged"] == 260.0 and m["revenue_at_risk"]["overcharged_outstanding"] == 160.0
