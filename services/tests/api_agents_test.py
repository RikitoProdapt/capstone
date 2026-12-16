"""copilot の2つのエージェント(ADR 0013)。会話の範囲で、指示・道具・モデルが決まる。請求の問い合わせの答えが引用の
確かめに落ちたら、強いモデルで最初から答え直す。"""
from __future__ import annotations

import json

from api_support import INCIDENT, S7A, FakeLLM, env, make_env, reply, text_block, tool_results  # noqa: F401
from racopilot.copilot.agents import INQUIRY_PROMPT, INQUIRY_TOOLS, RA_PROMPT, RA_TOOLS, Agent


def _session(e, user, scope_type, scope_id):
    r = e.post(user, "/copilot/sessions", {"scope_type": scope_type, "scope_id": scope_id})
    assert r.status_code == 201, r.text
    return r.json()


def _ask(e, user, session_id, message):
    r = e.post(user, f"/copilot/sessions/{session_id}/messages", {"message": message})
    assert r.status_code == 200, r.text
    return r.json()


def _named(llm, model):
    llm.model = model
    return llm


def _cite_usage(messages):
    usage = tool_results(messages)[0]
    return reply(text_block(f"The usage for the period is summarised here [cite:{usage['cite']}]."))


def _bad(_messages):
    return reply(text_block("The charge was wrong [cite:finding:NOPE]."))


def test_subscriber_cases_go_to_the_dispute_agent_and_escalate_on_failed_citations(make_env):
    luna = _named(FakeLLM([_bad, _bad]), "gpt-6-luna")
    sol = _named(FakeLLM([_cite_usage]), "gpt-6.1-sol")
    e = make_env(luna)
    engine = e.app.state.deps.engine
    engine._agents["subscriber"] = Agent("billing_inquiry", INQUIRY_PROMPT, INQUIRY_TOOLS, luna, sol)
    sess = _session(e, "care07", "subscriber", S7A)
    assert sess["agent"] == "billing_inquiry"
    out = _ask(e, "care07", sess["session_id"], "Why was I charged so much?")
    assert (out["agent"], out["model"], out["escalated"], out["degraded"]) == (
        "billing_inquiry", "gpt-6.1-sol", True, False)
    assert out["citations"] and out["citations"][0]["type"] == "usage_summary"
    # 速いモデルには、請求の問い合わせの指示と、加入者の道具だけを渡す
    assert luna.requests[0]["system"][0]["text"] == INQUIRY_PROMPT
    assert {t["name"] for t in luna.requests[0]["tools"]} == set(INQUIRY_TOOLS)
    # 答え直しは、サーバが集めた材料から始める(速いモデルの答えとやり直しの指示は渡さない)
    assert "finding:NOPE" not in sol.sent_text() and "finding:NOPE" in luna.sent_text()
    assert len(sol.requests[0]["messages"]) == len(luna.requests[0]["messages"])
    # 会話の記録にも、どのエージェント・モデルが答えたかが残る
    last = e.get("care07", f"/copilot/sessions/{sess['session_id']}").json()["messages"][-1]
    assert (last["agent"], last["model"], last["escalated"]) == ("billing_inquiry", "gpt-6.1-sol", True)


def test_without_a_stronger_model_a_failed_answer_falls_back_to_the_records(make_env):
    luna = _named(FakeLLM([_bad, _bad]), "gpt-6-luna")
    e = make_env(luna)
    out = _ask(e, "care07", _session(e, "care07", "subscriber", S7A)["session_id"], "Why was I charged so much?")
    assert out["degraded"] and out["degraded_reason"] == "citation_validation_failed" and not out["escalated"]


def test_incident_cases_go_to_the_revenue_assurance_agent(make_env):
    def answer(messages):
        status = tool_results(messages)[0]
        return reply(text_block(f"The leading cause is the tariff release [cite:{status['cite']}]."))

    sol = _named(FakeLLM([answer]), "gpt-6.1-sol")
    e = make_env(sol)
    sess = _session(e, "analyst1", "incident", INCIDENT)
    assert sess["agent"] == "revenue_assurance"
    out = _ask(e, "analyst1", sess["session_id"], "What is the root cause?")
    assert (out["agent"], out["model"], out["escalated"]) == ("revenue_assurance", "gpt-6.1-sol", False)
    assert sol.requests[0]["system"][0]["text"] == RA_PROMPT
    assert {t["name"] for t in sol.requests[0]["tools"]} == set(RA_TOOLS)


def test_a_citation_marker_that_is_not_an_id_is_sent_back(make_env):
    """「[cite:recharge history not returned]」のような、ID でない引用の印も確かめる(評価で見つけた抜け道)。"""
    seen = {}

    def fake_cite(messages):
        seen["cite"] = tool_results(messages)[0]["cite"]
        return reply(text_block(f"Charged as summarised [cite:{seen['cite']}]; recharges unknown "
                                "[cite:recharge history not returned]."))

    def fixed(_messages):
        return reply(text_block(f"Charged as summarised [cite:{seen['cite']}]."))

    luna = _named(FakeLLM([fake_cite, fixed]), "gpt-6-luna")
    e = make_env(luna)
    out = _ask(e, "care07", _session(e, "care07", "subscriber", S7A)["session_id"], "Why was I charged so much?")
    assert not out["degraded"] and "not returned" not in out["answer"]
    assert "recharge history not returned" in json.dumps(luna.requests[1]["messages"][-1])


def test_the_usage_summary_carries_the_rate_card_so_the_tariff_needs_no_extra_round(make_env):
    """請求の説明に要る料金表の数字は、最初に渡す利用の集計に入っている(往復を1回省く)。条項の文は入れない
    (長い文は、要るときだけ lookup_tariff で取りに行く)。"""
    def answer(messages):
        card = tool_results(messages)[0]["rate_cards"][0]
        assert card["tariff_id"] == "PP199" and card["rates"][0]["price_per_unit"] == 5.0
        assert "clauses" not in card and "name" not in card
        assert not any(str(v).startswith("<untrusted_data") for v in card.values())   # 数字と区分の語だけ
        return reply(text_block(f"Data is charged Rs 5.00 per 1024 KB [cite:{card['cite']}]."))

    luna = _named(FakeLLM([answer]), "gpt-6-luna")
    e = make_env(luna)
    out = _ask(e, "care07", _session(e, "care07", "subscriber", S7A)["session_id"], "What does data cost on my plan?")
    assert not out["degraded"] and [c["type"] for c in out["citations"]] == ["tariff_rates"]
    assert out["citations"][0]["source_ref"] == "PP199_v2.pdf"
    assert [t["name"] for t in out["tool_calls"]] == ["get_usage_summary", "get_recharge_history"]


def test_bill_explain_fetches_the_asked_period_first_and_states_the_currency(make_env):
    """請求の説明の口は期間を指定して問う。サーバが先に引く利用の集計とチャージも、その期間にする(既定の7日の数を、
    問いの期間の数として答えさせない)。金額はルピーと結果にも書く(料金表の数字には通貨の記号が無い)。"""
    def answer(messages):
        usage, recharges = tool_results(messages)[:2]
        assert usage["period"]["from"].startswith("2026-12-12") and usage["period"]["to"].startswith("2026-12-13")
        assert recharges["period"]["from"].startswith("2026-12-12")
        assert usage["currency"] == "INR" and usage["rate_cards"][0]["currency"] == "INR"
        return reply(text_block(f"Rs 30 was charged on 12 December [cite:{usage['cite']}]."))

    luna = _named(FakeLLM([answer]), "gpt-6-luna")
    e = make_env(luna)
    r = e.post("care07", f"/subscribers/{S7A}/explain", {"date_from": "2026-12-12", "date_to": "2026-12-12"})
    assert r.status_code == 200, r.text
    assert not r.json()["degraded"]
    first = luna.requests[0]["messages"][-2]["content"]
    assert [b["input"] for b in first][0] == {"sub_token": S7A, "date_from": "2026-12-12", "date_to": "2026-12-12"}
    assert "never as dollars" in luna.requests[0]["system"][0]["text"]
