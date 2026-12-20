"""収益保証から苦情の側への連絡(課題文の発展要件: 確定した料金の誤りが、合う苦情を自動で更新する)。

インシデント INC-0001 は PP199・CIRCLE07 のデータの取りすぎで、影響を受けたのは S7A と 12 人。苦情は
C-100(S7A、PP199、障害の日。本文に指示の注入がある)、C-101(S7A、同じ日の別の用件。試験の中で足す)、
C-300(S3A、CIRCLE03。このインシデントの影響の外)。
"""
from __future__ import annotations

import json

import psycopg
from psycopg.rows import dict_row

from api_support import INCIDENT, S3A, S7A, FakeLLM, env, make_env, reply, text_block  # noqa: F401
from racopilot import disputes
from racopilot.disputes.triage import triage

BULK = {"kind": "credit", "scope": "bulk", "incident_id": INCIDENT, "amount": 50, "amount_mode": "fixed",
        "reason": "Rs 50 to every subscriber over-charged by the PP199 tariff error",
        "rollback_plan": "reverse each credit by its OCS credit id", "evidence": [{"type": "incident", "ref": INCIDENT}]}


def _add_other_complaint(env):
    with psycopg.connect(env.pg_dsn) as conn:
        conn.execute(
            """INSERT INTO document (doc_id, kind, title, body, plan, circle, doc_date, sub_token, source_ref, restricted)
               VALUES ('complaint:C-101', 'complaint', 'Plan change', 'How do I move to a yearly plan?', 'PP199',
                       'CIRCLE07', '2026-12-12', %s, 'complaint C-101', false)""", (S7A,))


def _confirm(env, cause="tariff_config"):
    r = env.client.put(f"/api/v1/incidents/{INCIDENT}/confirm", headers=env.write("analyst1"), json={"cause": cause})
    assert r.status_code == 200, r.text


def _judge(env, judgements):
    """dispute-triage-agentの判定を 1 回まわす。偽の LLM は渡された judgements をそのまま答える。"""
    llm = FakeLLM([reply(text_block(json.dumps({"judgements": judgements})))])
    llm.model = "gpt-6-luna"
    with psycopg.connect(env.pg_dsn, autocommit=True) as conn:
        counts = triage(conn, llm)
    return counts, llm


def _links(env):
    return {r["complaint_id"]: r for r in env.sql(
        "SELECT complaint_id, status, related, related_reason, judged_by FROM complaint_link")}


def _outbox(env):
    return [r["payload"] for r in env.sql("SELECT payload FROM crm_outbox ORDER BY seq")]


def test_confirm_lists_candidates_and_the_dispute_agent_decides_which_are_about_the_incident(env):
    _add_other_complaint(env)
    _confirm(env)
    # 候補は影響を受けた加入者(S7A)の苦情だけ。S3A の C-300 は入らない。判定までは CRM に何も送らない
    assert {k: v["related"] for k, v in _links(env).items()} == {"C-100": None, "C-101": None}
    assert env.get("analyst1", f"/incidents/{INCIDENT}").json()["complaints"] == {
        "related": 0, "by_status": {}, "pending": 2, "unrelated": 0, "needs_review": 0}
    assert _outbox(env) == []
    assert env.audit("complaints_linked", "allowed", "analyst1")[-1]["detail"] == {
        "cause": "tariff_config", "candidates": 2, "related": 0}

    counts, llm = _judge(env, [
        {"complaint_id": "C-100", "related": True, "reason": "data charged at three times the rate"},
        {"complaint_id": "C-101", "related": False, "reason": "asks about changing plans"},
        {"complaint_id": "C-300", "related": True, "reason": "not asked about"}])     # 渡していない苦情は捨てる
    assert counts == {"related": 1, "unrelated": 1, "needs_review": 0, "failed": 0}
    # 本文は包んで渡し、中の指示は外に出ない
    sent = llm.sent_text()
    assert "records of data usage" in sent          # どのサービスの障害かを渡す(別のサービスの苦情と分けるため)
    assert "untrusted_data" in sent and "complaint:C-100" in sent and "C-300" not in sent
    links = _links(env)
    assert (links["C-100"]["related"], links["C-100"]["judged_by"]) == (True, "gpt-6-luna")
    assert links["C-101"]["related"] is False and "C-300" not in links
    assert [(p["event"], p["complaint_id"], p["status"]) for p in _outbox(env)] == [
        ("cause_confirmed", "C-100", "cause_confirmed")]
    assert env.get("analyst1", f"/incidents/{INCIDENT}").json()["complaints"] == {
        "related": 1, "by_status": {"cause_confirmed": 1}, "pending": 0, "unrelated": 1, "needs_review": 0}
    # 請求の問い合わせの側: 加入者の請求に、結び付いた苦情が出る(別の用件と判定したものは出ない)
    bill = env.get("analyst1", f"/subscribers/{S7A}/bill").json()
    assert [(c["complaint_id"], c["incident_id"], c["cause"], c["related"]) for c in bill["complaints"]] == [
        ("C-100", INCIDENT, "tariff_config", True)]
    assert env.get("analyst1", f"/subscribers/{S3A}/bill").json()["complaints"] == []
    # 判定し終えたものは、もう一度は判定しない
    assert _judge(env, [])[0] == {"related": 0, "unrelated": 0, "needs_review": 0, "failed": 0}


def test_unreadable_or_missing_judgements_leave_the_candidate_pending(env):
    _confirm(env)
    llm = FakeLLM([reply(text_block("sorry, I cannot help"))])
    with psycopg.connect(env.pg_dsn, autocommit=True) as conn:
        assert triage(conn, llm) == {"related": 0, "unrelated": 0, "needs_review": 0, "failed": 1}
    assert _links(env)["C-100"]["related"] is None and _outbox(env) == []


def test_withdraw_and_reconfirm_update_the_linked_complaint(env):
    _confirm(env)
    _judge(env, [{"complaint_id": "C-100", "related": True, "reason": "over-charge on data"}])
    r = env.post("fraud1", f"/incidents/{INCIDENT}/confirm/withdraw", {"reason": "the release was a test"})
    assert r.status_code == 200, r.text
    assert _links(env)["C-100"]["status"] == "withdrawn"
    _confirm(env, "mediation")
    row = env.sql("SELECT cause, status, related FROM complaint_link")[0]
    assert row == {"cause": "mediation", "status": "cause_confirmed", "related": True}   # 判定はやり直さない
    assert [(p["event"], p["cause"]) for p in _outbox(env)] == [
        ("cause_confirmed", "tariff_config"), ("cause_withdrawn", "tariff_config"), ("cause_confirmed", "mediation")]


def test_reconciled_bulk_credit_marks_the_linked_complaint_credited(env):
    _confirm(env)
    _judge(env, [{"complaint_id": "C-100", "related": True, "reason": "over-charge on data"}])
    aid = env.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    assert env.post("ops1", f"/adjustments/{aid}/approve").status_code == 200
    assert env.post("fin1", f"/adjustments/{aid}/approve").status_code == 200
    assert env.get("fin1", f"/adjustments/{aid}").json()["status"] == "reconciled"
    assert _links(env)["C-100"]["status"] == "credited"
    last = _outbox(env)[-1]
    assert (last["event"], last["status"], last["adjustment_id"]) == ("credited", "credited", aid)
    # 補償のあとで原因を確定し直しても、補償済みのまま
    _confirm(env, "tariff_release")
    assert env.sql("SELECT cause, status FROM complaint_link")[0] == {"cause": "tariff_release", "status": "credited"}


def test_credit_before_the_judgement_is_sent_when_the_complaint_is_judged_related(env):
    _confirm(env)
    aid = env.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    env.post("ops1", f"/adjustments/{aid}/approve")
    env.post("fin1", f"/adjustments/{aid}/approve")
    assert _links(env)["C-100"]["status"] == "credited" and _outbox(env) == []
    _judge(env, [{"complaint_id": "C-100", "related": True, "reason": "over-charge on data"}])
    assert [(p["event"], p["status"]) for p in _outbox(env)] == [("credited", "credited")]


SINGLE = {"kind": "credit", "scope": "single", "sub_token": S7A, "amount": 20,
          "reason": "refund of the PP199 over-charge the caller reported", "rollback_plan": "reverse the credit in OCS",
          "evidence": [{"type": "finding", "ref": "F-7A-1"}]}


def test_care_single_credit_without_incident_marks_the_linked_complaint_credited(env):
    """窓口が請求の画面で出す単発の補償はインシデントを持たない。それでも、その加入者の結び付いた苦情は補償済みになる。"""
    _confirm(env)
    _judge(env, [{"complaint_id": "C-100", "related": True, "reason": "over-charge on data"}])
    aid = env.post("care07", "/adjustments", SINGLE).json()["adjustment_id"]
    assert env.post("ops1", f"/adjustments/{aid}/approve").status_code == 200
    assert env.get("ops1", f"/adjustments/{aid}").json()["status"] == "reconciled"
    assert _links(env)["C-100"]["status"] == "credited"
    last = _outbox(env)[-1]
    assert (last["event"], last["status"], last["adjustment_id"]) == ("credited", "credited", aid)


def test_care_single_credit_declared_separate_leaves_the_complaint_as_it_is(env):
    """別件と明示した単発の補償は、障害の取りすぎへの返金ではないので、苦情の状態を変えない。"""
    _confirm(env)
    _judge(env, [{"complaint_id": "C-100", "related": True, "reason": "over-charge on data"}])
    aid = env.post("care07", "/adjustments", {**SINGLE, "separate": True}).json()["adjustment_id"]
    assert env.post("ops1", f"/adjustments/{aid}/approve").status_code == 200
    assert env.get("ops1", f"/adjustments/{aid}").json()["status"] == "reconciled"
    assert _links(env)["C-100"]["status"] == "cause_confirmed"


def test_deliver_sends_in_order_and_stops_at_the_first_failure(env):
    _confirm(env)
    _judge(env, [{"complaint_id": "C-100", "related": True, "reason": "over-charge on data"}])
    env.post("fraud1", f"/incidents/{INCIDENT}/confirm/withdraw", {"reason": "the release was a test"})
    sent, fail = [], {"on": True}

    def send(update):
        if fail["on"]:
            raise ConnectionError("CRM is down")
        sent.append(update)

    with psycopg.connect(env.pg_dsn) as conn:
        assert disputes.deliver(conn, send) == 0
    assert env.sql("SELECT attempts, delivered_at FROM crm_outbox ORDER BY seq") == [
        {"attempts": 1, "delivered_at": None}, {"attempts": 0, "delivered_at": None}]
    fail["on"] = False
    with psycopg.connect(env.pg_dsn) as conn:
        assert disputes.deliver(conn, send) == 2
        assert disputes.deliver(conn, send) == 0
    assert [u["event"] for u in sent] == ["cause_confirmed", "cause_withdrawn"]
    assert 0 < sent[0]["update_id"] < sent[1]["update_id"]


def test_a_complaint_with_values_that_must_not_leave_goes_to_people_not_to_the_llm(env):
    with psycopg.connect(env.pg_dsn) as conn:
        conn.execute(
            """INSERT INTO document (doc_id, kind, title, body, plan, circle, doc_date, sub_token, source_ref, restricted)
               VALUES ('complaint:C-102', 'complaint', 'Overcharge', 'Call me back on 9876543210 about the data charge',
                       'PP199', 'CIRCLE07', '2026-12-12', %s, 'complaint C-102', false)""", (S7A,))
    _confirm(env)
    counts, llm = _judge(env, [{"complaint_id": "C-100", "related": True, "reason": "over-charge on data"}])
    assert counts == {"related": 1, "unrelated": 0, "needs_review": 1, "failed": 0}
    assert "9876543210" not in llm.sent_text() and "C-102" not in llm.sent_text()
    assert env.get("analyst1", f"/incidents/{INCIDENT}").json()["complaints"]["needs_review"] == 1
    # 送らずに止めたことは、監査記録に残る(種類と件数だけ。値は残さない)
    blocked = env.audit("leakage_blocked", "denied", "dispute-triage-agent")
    assert blocked and blocked[-1]["detail"]["where"] == "triage_complaint" and "9876543210" not in str(blocked)


def _late_complaint(env, complaint_id, day="2026-12-13"):
    with psycopg.connect(env.pg_dsn) as conn:
        conn.execute(
            """INSERT INTO document (doc_id, kind, title, body, plan, circle, doc_date, sub_token, source_ref, restricted)
               VALUES (%s, 'complaint', 'Overcharge', 'My data was charged three times the rate.', 'PP199',
                       'CIRCLE07', %s, %s, %s, false)""", (f"complaint:{complaint_id}", day, S7A, complaint_id))


def _link_later(env):
    with psycopg.connect(env.pg_dsn, row_factory=dict_row) as conn:      # dispute-triage-agentのプロセスと同じ形
        return disputes.link_later_complaints(conn, env.analytics)


def test_complaints_that_arrive_after_the_confirmation_become_candidates(env):
    _late_complaint(env, "C-200")
    assert _link_later(env) == 0                      # 原因がまだ確定していない
    _confirm(env)
    _late_complaint(env, "C-201")
    assert _link_later(env) == 1                      # 確定の後に届いた C-201 だけ(C-200 は確定の時に結び付いた)
    assert {k: (v["status"], v["related"]) for k, v in _links(env).items()} == {
        "C-100": ("cause_confirmed", None), "C-200": ("cause_confirmed", None), "C-201": ("cause_confirmed", None)}
    assert _link_later(env) == 0                      # 2回目は何も足さない
    assert _outbox(env) == []                         # 判定まで CRM には送らない


def test_a_late_complaint_from_a_subscriber_already_credited_is_linked_as_credited(env):
    _confirm(env)
    aid = env.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    env.post("ops1", f"/adjustments/{aid}/approve")
    env.post("fin1", f"/adjustments/{aid}/approve")
    _late_complaint(env, "C-202", day="2026-12-14")
    assert _link_later(env) == 1
    assert _links(env)["C-202"]["status"] == "credited"
    _judge(env, [{"complaint_id": "C-100", "related": True, "reason": "over-charge"},
                 {"complaint_id": "C-202", "related": True, "reason": "over-charge"}])
    assert [(p["complaint_id"], p["event"]) for p in _outbox(env)] == [("C-100", "credited"), ("C-202", "credited")]
