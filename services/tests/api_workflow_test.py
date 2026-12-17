"""画面の判断に要る API(`console/WORKFLOWS.md` の「3. 足りないもの」)。影響を受けた全員、インシデントを閉じる、
断られた理由と自分の上限、運用の指標(検知の失敗、苦情の量)。"""
from __future__ import annotations

from api_support import BULK_TOKENS, INCIDENT, S7A, env, make_env  # noqa: F401

BULK = {"kind": "credit", "scope": "bulk", "incident_id": INCIDENT, "amount": 50, "amount_mode": "fixed",
        "reason": "Rs 50 to every subscriber over-charged by the PP199 tariff error",
        "rollback_plan": "reverse each credit by its OCS credit id", "evidence": [{"type": "incident", "ref": INCIDENT}]}


def _walk(e, user, path, limit, **params):
    """next_after が null になるまでたどる。"""
    seen, after, pages = [], None, 0
    while True:
        r = e.get(user, path, limit=limit, **({"after": after} if after else {}), **params)
        assert r.status_code == 200, r.text
        body = r.json()
        seen += body["items"]
        pages += 1
        after = body["next_after"]
        if after is None:
            return seen, pages, body


# --- 影響を受けた全員(D3、P2、復旧の訓練) ---

def test_api_affected_subscribers_can_be_walked_to_the_last_one(env):
    everyone = sorted([S7A, *BULK_TOKENS])
    seen, pages, last = _walk(env, "analyst1", f"/incidents/{INCIDENT}/affected", 5)
    assert [x["sub_token"] for x in seen] == everyone and pages == 3
    assert last["total"] == 13 and seen[0].keys() == {"sub_token", "circle", "amount_over", "amount_under", "findings",
                                                 "first_over_at"}
    # ちょうど割り切れるときは、空のページで終わる
    seen, pages, _ = _walk(env, "analyst1", f"/incidents/{INCIDENT}/affected", 13)
    assert len(seen) == 13 and pages == 2
    assert env.get("ops1", f"/incidents/{INCIDENT}/affected").status_code == 200
    assert env.get("care07", f"/incidents/{INCIDENT}/affected").status_code == 403
    assert env.get("analyst1", "/incidents/INC-9999/affected").status_code == 404
    assert env.get("analyst1", f"/incidents/{INCIDENT}/affected", after="not-a-token").status_code == 422
    assert env.get("analyst1", f"/incidents/{INCIDENT}/affected", limit=5001).status_code == 422


def test_api_affected_subscribers_can_be_walked_by_amount(env):
    """画面は大きい額から見る。続きは(額, トークン)で指し、全員を1回ずつたどれる。"""
    path = f"/incidents/{INCIDENT}/affected"
    seen, cursor, pages = [], {}, 0
    while True:
        r = env.get("analyst1", path, limit=4, order="amount", **cursor)
        assert r.status_code == 200, r.text
        body = r.json()
        seen += body["items"]
        pages += 1
        if body["next_after"] is None:
            assert body["next_after_amount"] is None
            break
        cursor = {"after": body["next_after"], "after_amount": body["next_after_amount"]}
    assert sorted(x["sub_token"] for x in seen) == sorted([S7A, *BULK_TOKENS]) and len(seen) == 13
    keys = [(-x["amount_over"], x["sub_token"]) for x in seen]
    assert keys == sorted(keys) and pages == 4
    # 上位は /impact の top_subscribers と同じ並び
    top = env.get("analyst1", f"/incidents/{INCIDENT}/impact", top=3).json()["top_subscribers"]
    assert [x["sub_token"] for x in top] == [x["sub_token"] for x in seen[:3]]
    # 続きの片方だけは断る
    assert env.get("analyst1", path, order="amount", after=S7A).status_code == 422
    assert env.get("analyst1", path, order="sideways").status_code == 422


def test_api_incident_alarms_can_be_walked_to_the_last_one(env):
    """詳細の alarms は 500 件まで。全部はアラームの一覧でたどる。中身は詳細と同じ形。"""
    detail = env.get("analyst1", f"/incidents/{INCIDENT}").json()
    seen, pages, last = _walk(env, "analyst1", f"/incidents/{INCIDENT}/alarms", 1)
    assert sorted(a["alarm_id"] for a in detail["alarms"]) == [a["alarm_id"] for a in seen]
    assert last["total"] == len(seen) and pages == len(seen) + 1
    assert seen[0].keys() == detail["alarms"][0].keys()
    assert env.get("care07", f"/incidents/{INCIDENT}/alarms").status_code == 403
    assert env.get("analyst1", "/incidents/INC-9999/alarms").status_code == 404
    assert env.get("analyst1", f"/incidents/{INCIDENT}/alarms", after="bad id!").status_code == 422


def test_api_adjustment_items_can_be_walked_and_filtered_by_state(env):
    aid = env.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    seen, pages, last = _walk(env, "ops1", f"/adjustments/{aid}/items", 4)
    assert [x["sub_token"] for x in seen] == sorted([S7A, *BULK_TOKENS]) and pages == 4
    assert last["subscriber_count"] == 13 and last["item_states"]["pending"] == 13
    assert {x["amount"] for x in seen} == {50.0} and {x["state"] for x in seen} == {"pending"}
    assert env.get("ops1", f"/adjustments/{aid}/items", state="done").json()["items"] == []
    # 読める人は是正の詳細と同じ(提案した本人か、全部を読める役割)
    assert env.get("care07", f"/adjustments/{aid}/items").status_code == 403
    assert env.get("partner1", f"/adjustments/{aid}/items").status_code == 403


# --- インシデントを閉じる(D4) ---

NOTE = "credits reconciled, no new alarms for 24 hours"


def test_api_close_incident_after_remediation(env):
    close = f"/incidents/{INCIDENT}/close"
    assert env.post("care07", close, {"note": NOTE}).status_code == 403
    assert env.post("ops1", close, {"note": NOTE}).status_code == 403         # 承認者は読むだけ
    assert env.post("analyst1", close, {"note": "short"}).status_code == 422

    aid = env.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    r = env.post("analyst1", close, {"note": NOTE})                            # 是正が動いているうちは閉じない
    assert r.status_code == 409 and r.json()["error"]["code"] == "adjustment_in_progress"
    assert env.post("ops1", f"/adjustments/{aid}/approve").status_code == 200
    assert env.post("fin1", f"/adjustments/{aid}/approve").status_code == 200
    assert env.get("analyst1", f"/incidents/{INCIDENT}").json()["status"] == "mitigated"
    assert env.get("analyst1", f"/incidents/{INCIDENT}").json()["closure"] is None

    r = env.post("fraud1", close, {"note": NOTE + " (caller +91 98200 12345)"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "closed" and body["closure"]["closed_by"] == "fraud1"
    assert body["closure"]["resolution"] == "remediated" and "98200" not in body["closure"]["note"]
    row = env.audit("incident_closed", "allowed", "fraud1")[-1]
    assert row["object_id"] == INCIDENT and row["detail"]["from_status"] == "mitigated"
    assert "98200" not in str(row["detail"])
    assert [x["incident_id"] for x in env.get("ops1", "/incidents", status="closed").json()["items"]] == [INCIDENT]
    assert env.get("ops1", "/incidents").json()["items"][0]["status"] == "closed"
    again = env.post("analyst1", close, {"note": NOTE})
    assert again.status_code == 409 and again.json()["error"]["code"] == "illegal_transition"


def test_api_close_incident_without_remediation_is_no_action(env):
    r = env.post("analyst1", f"/incidents/{INCIDENT}/close", {"note": "false positive: test traffic from the lab"})
    assert r.status_code == 200 and r.json()["closure"]["resolution"] == "no_action"
    assert env.audit("incident_closed", "allowed", "analyst1")[-1]["detail"]["from_status"] == "open"


# --- 断られた理由と、自分の上限(B5、P2) ---

SINGLE = {"kind": "credit", "scope": "single", "sub_token": S7A, "amount": 100,
          "reason": "refund of over-charge found by RATING_MISMATCH", "rollback_plan": "reverse the credit in OCS",
          "evidence": [{"type": "finding", "ref": "F-7A-1", "note": "expected 10.00, charged 30.00"}]}


def _reason(r):
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden", r.text
    return r.json()["error"].get("reason")


def test_api_denial_reason_is_returned_only_for_the_callers_own_authority(env):
    assert _reason(env.post("care07", "/adjustments", {**SINGLE, "amount": 500.01})) == "limit_exceeded"
    assert _reason(env.post("care07", "/adjustments", BULK)) == "no_limit_for_role"
    aid = env.post("dual", "/adjustments", SINGLE).json()["adjustment_id"]
    assert _reason(env.post("dual", f"/adjustments/{aid}/approve")) == "self_approval"
    bulk = env.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    assert env.post("ops1", f"/adjustments/{bulk}/approve").status_code == 200
    assert _reason(env.post("ops1", f"/adjustments/{bulk}/approve")) == "already_approved_by_same_person"
    assert _reason(env.post("ops2", f"/adjustments/{bulk}/approve")) == "role_already_covered"

    # 役割が無い、担当の circle の外、本人の分でない: 理由は返さない(監査記録にだけ残る)
    for r in (env.get("partner1", f"/subscribers/{S7A}/bill"), env.get("care07", "/incidents"),
              env.get("care03", f"/adjustments/{aid}"), env.post("care03", "/adjustments", SINGLE)):
        assert _reason(r) is None
    assert env.audit("access_denied", "denied", "care03")[-1]["detail"]["reason"] == "other_circle"


def test_api_bulk_proposal_without_a_limit_row_is_refused_before_the_incident_is_looked_up(env):
    """上限の行が無い役割には、インシデントがあっても無くても同じ 403(404 との違いで、あるかどうかを教えない)。"""
    for incident in (INCIDENT, "INC-9999"):
        assert _reason(env.post("care07", "/adjustments", {**BULK, "incident_id": incident})) == "no_limit_for_role"
    assert env.post("analyst1", "/adjustments", {**BULK, "incident_id": "INC-9999"}).status_code == 404
    r = env.post("analyst1", "/adjustments", {**SINGLE, "scope": "bulk", "kind": "settlement_hold"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_proposal"


def test_api_me_returns_the_limits_of_the_users_roles(env):
    limits = env.get("care07", "/me").json()["limits"]
    assert limits == [{"role": "care_agent", "action": "propose", "kind": "credit", "scope": "single",
                       "max_per_subscriber": 500.0, "max_total": 500.0}]
    fin = {(x["action"], x["kind"], x["scope"]): x for x in env.get("fin1", "/me").json()["limits"]}
    assert fin[("approve", "credit", "single")]["max_total"] == 5000.0
    assert fin[("approve", "tariff_rollback", "bulk")]["max_per_subscriber"] is None
    assert env.get("partner1", "/me").json()["limits"] == []


# --- 苦情の量(O4、_scratch/plan.md 19.9) ---

def test_api_ops_metrics_counts_ingested_complaints_by_period_circle_and_plan(env):
    from datetime import date, timedelta

    import psycopg
    from psycopg.rows import dict_row

    from racopilot.api import metrics

    # 取り込み済みの苦情は 2026-12-12 の2件(CIRCLE07 と CIRCLE03、どちらも PP199)。前の週の分と、プランの無い分を足す
    for i, (day, circle, plan) in enumerate((("2026-12-05", "CIRCLE07", "PP199"), ("2026-12-11", "CIRCLE07", None),
                                             ("2026-11-20", "CIRCLE07", "PP199"))):
        env.sql("""INSERT INTO document (doc_id, kind, title, body, plan, circle, doc_date, source_ref)
                   VALUES (%s, 'complaint', 't', 'b', %s, %s, %s, %s)""",
                (f"complaint:X-{i}", plan, circle, day, f"complaint X-{i}"))
    with psycopg.connect(env.pg_dsn, row_factory=dict_row) as conn:
        c = metrics.complaints(conn, 7, date(2026, 12, 12))
    assert (c["from"], c["to"], c["total"], c["previous_total"]) == (date(2026, 12, 6), date(2026, 12, 12), 3, 1)
    assert [d["count"] for d in c["by_day"]] == [0, 0, 0, 0, 0, 1, 2] and c["by_day"][0]["day"] == date(2026, 12, 6)
    assert c["by_circle"] == [{"circle": "CIRCLE07", "count": 2, "previous": 1},
                              {"circle": "CIRCLE03", "count": 1, "previous": 0}]
    assert c["by_plan"] == [{"plan": "PP199", "count": 2, "previous": 1}, {"plan": None, "count": 1, "previous": 0}]

    m = env.get("ops1", "/ops/metrics", complaint_days=90).json()["complaints"]
    assert m["days"] == 90 and m["to"] >= "2026-12-12" and len(m["by_day"]) == 90
    assert m.keys() >= {"total", "previous_total", "by_circle", "by_plan"}      # 期間の端は、届いた記録と時計で決まる
    assert env.get("ops1", "/ops/metrics", complaint_days=91).status_code == 422
    assert date.fromisoformat(m["to"]) - date.fromisoformat(m["from"]) == timedelta(days=89)


# --- 原因の確定し直しと取り消し(D1) ---

def test_api_reconfirm_and_withdraw_keep_only_the_current_answer_in_the_feedback(env):
    def confirm(cause):
        return env.client.put(f"/api/v1/incidents/{INCIDENT}/confirm", headers=env.write("analyst1"), json={"cause": cause})

    def current():
        return [(r["confirmed"]) for r in env.sql("SELECT confirmed FROM cause_feedback WHERE superseded_at IS NULL")]

    withdraw = f"/incidents/{INCIDENT}/confirm/withdraw"
    r = env.post("analyst1", withdraw, {"reason": "nothing to withdraw yet"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_confirmed"
    assert confirm("tariff").status_code == 200
    assert confirm("mediation").json()["confirmed_cause"] == "mediation"          # 確定し直し
    assert current() == ["mediation"] and len(env.sql("SELECT * FROM cause_feedback")) == 2
    assert env.audit("incident_confirmed", "allowed", "analyst1")[-1]["detail"]["previous"] == "tariff"

    assert env.post("care07", withdraw, {"reason": "the evidence was wrong"}).status_code == 403
    assert env.post("ops1", withdraw, {"reason": "the evidence was wrong"}).status_code == 403
    r = env.post("fraud1", withdraw, {"reason": "the mediation gap was a test feed"})
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["confirmed_cause"], r.json()["confirmed_by"]) == ("open", None, None)
    assert current() == []
    row = env.audit("incident_confirm_withdrawn", "allowed", "fraud1")[-1]
    assert row["detail"]["withdrawn"] == "mediation" and row["object_id"] == INCIDENT


# --- 不正調査のメモを書く(D2) ---

def test_api_fraud_investigator_appends_restricted_notes_and_they_stay_restricted(env):
    from api_support import FRAUD_SECRET

    notes = f"/incidents/{INCIDENT}/restricted-notes"
    text = "dealer D-91 sold 40 SIMs to one buyer, caller +91 98200 12345"
    for user in ("analyst1", "ops1", "care07", "secadmin"):
        assert env.post(user, notes, {"text": text}).status_code == 403
    r = env.post("fraud1", notes, {"text": text})
    assert r.status_code == 200, r.text
    body = r.json()["restricted_notes"]
    assert body.startswith(f"Restricted: {FRAUD_SECRET}") and "fraud1] dealer D-91" in body   # 前のメモは残す
    assert "98200" not in body
    assert env.get("fraud1", f"/incidents/{INCIDENT}").json()["restricted_notes"] == body
    assert "D-91" not in env.get("analyst1", f"/incidents/{INCIDENT}").text
    # 検索: 不正調査には見え、ほかの役割には見えない
    assert any("D-91" in x["snippet"] for x in env.get("fraud1", "/search", q="dealer sold SIMs buyer").json()["results"])
    assert "D-91" not in env.get("analyst1", "/search", q="dealer sold SIMs buyer").text
    # 監査記録には中身を書かない
    row = env.audit("restricted_note_added", "allowed", "fraud1")[-1]
    assert row["object_id"] == INCIDENT and "D-91" not in str(row["detail"])


# --- 担当を決める(D5) ---

def test_api_assign_incident_to_an_analyst_and_filter_the_list(env):
    def assign(user, who):
        return env.client.put(f"/api/v1/incidents/{INCIDENT}/assignee", headers=env.write(user), json={"user_id": who})

    people = {x["user_id"]: x for x in env.get("analyst1", "/incidents/assignees").json()["items"]}
    assert {"analyst1", "fraud1"} <= people.keys() and not {"ops1", "care07", "secadmin"} & people.keys()
    assert people["fraud1"]["open_incidents"] == 0
    assert env.get("ops1", "/incidents/assignees").status_code == 403

    assert assign("ops1", "analyst1").status_code == 403                       # 承認者は読むだけ
    r = assign("analyst1", "ops1")                                             # 分析の役割の無い人は担当にできない
    assert r.status_code == 422 and r.json()["error"]["code"] == "not_assignable"
    assert assign("analyst1", "nobody").status_code == 422
    r = assign("analyst1", "fraud1")
    assert r.status_code == 200 and (r.json()["assigned_to"], r.json()["assigned_by"]) == ("fraud1", "analyst1")
    people = {x["user_id"]: x for x in env.get("analyst1", "/incidents/assignees").json()["items"]}
    assert people["fraud1"]["open_incidents"] == 1
    assert [x["assigned_to"] for x in env.get("ops1", "/incidents", assignee="fraud1").json()["items"]] == ["fraud1"]
    assert env.get("ops1", "/incidents", unassigned=True).json()["items"] == []
    assert env.audit("incident_assigned", "allowed", "analyst1")[-1]["detail"] == {"from": None, "to": "fraud1"}

    r = assign("fraud1", None)                                                 # 担当を外す
    assert r.status_code == 200 and (r.json()["assigned_to"], r.json()["assigned_at"]) == (None, None)
    assert env.get("ops1", "/incidents", unassigned=True).json()["total"] == 1


# --- 一括の補償の人数と合計を、提案の前に数える(D6) ---

def test_api_credit_preview_counts_the_real_targets_like_the_proposal(env):
    from decimal import Decimal  # noqa: F401

    path = f"/incidents/{INCIDENT}/credit-preview"
    r = env.get("analyst1", path, amount_mode="fixed", amount=50)
    assert r.status_code == 200, r.text
    pv = r.json()
    assert (pv["overcharged_subscribers"], pv["subscriber_count"], pv["total_amount"], pv["max_per_subscriber"]) == (
        13, 13, 650.0, 50.0)
    assert pv["netted"] is None and pv["overlapping_adjustments"] == [] and pv["within_my_limit"] is True
    assert env.get("analyst1", path, amount_mode="overcharged").json()["total_amount"] == 260.0
    over = env.get("analyst1", path, amount_mode="fixed", amount=5001).json()   # 分析担当の一括の上限は1人 5,000
    assert (over["within_my_limit"], over["limit_reason"]) == (False, "limit_exceeded")
    r = env.get("analyst1", path, amount_mode="fixed")
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_proposal"
    assert env.get("analyst1", "/incidents/INC-9999/credit-preview", amount=50).status_code == 404
    # 何も書かない
    assert env.sql("SELECT count(*) AS n FROM adjustment")[0]["n"] == 0
    # 提案と同じ数になる。単発で払った分の差し引きも同じ
    single = env.post("care07", "/adjustments", {**SINGLE, "amount": 20}).json()["adjustment_id"]
    assert env.post("ops1", f"/adjustments/{single}/approve").status_code == 200
    pv = env.get("analyst1", path, amount=50).json()
    made = env.post("analyst1", "/adjustments", BULK).json()
    assert (pv["subscriber_count"], pv["total_amount"]) == (made["subscriber_count"], made["total_amount"]) == (13, 630.0)
    assert pv["netted"] == made["params"]["netted"]
    assert env.get("analyst1", path, amount=50).json()["overlapping_adjustments"] == [made["adjustment_id"]]
    # 一括を提案できない役割には数えさせない(インシデントがあるかどうかも教えない)
    for inc in (INCIDENT, "INC-9999"):
        r = env.get("care07", f"/incidents/{inc}/credit-preview", amount=50)
        assert r.status_code == 403 and r.json()["error"]["reason"] == "no_limit_for_role"
    assert env.get("ops1", path, amount=50).status_code == 403


# --- 一覧の状態の絞り込み(L1) ---

def test_api_incident_list_takes_several_statuses_and_returns_counts_per_status(env):
    env.sql("""INSERT INTO incident (incident_id, status, merged_into, signature, title, opened_at, first_alarm_at,
                                     updated_at) SELECT 'INC-0002', 'merged', %s, signature, 'Merged part', opened_at,
                                     first_alarm_at, updated_at FROM incident WHERE incident_id = %s""",
            (INCIDENT, INCIDENT))
    default = env.get("analyst1", "/incidents").json()                  # 既定は手を付けるものだけ(変えない)
    assert [x["incident_id"] for x in default["items"]] == [INCIDENT]
    assert default["counts"] == {"open": 1, "merged": 1}
    r = env.client.get("/api/v1/incidents", headers=env.auth("analyst1"), params=[("status", "closed"),
                                                                              ("status", "merged")])
    assert r.status_code == 200 and [x["incident_id"] for x in r.json()["items"]] == ["INC-0002"]
    assert r.json()["items"][0]["merged_into"] == INCIDENT and r.json()["total"] == 1
    assert env.get("analyst1", "/incidents", status="all").json()["total"] == 2
    assert env.get("analyst1", "/incidents", status="nope").status_code == 422
    assert env.get("analyst1", "/incidents", status="merged", assignee="fraud1").json()["counts"] == {}


# --- タリフ文書の全文(B2、T1) ---

def test_api_tariff_document_full_text_by_version_or_date(env):
    doc = env.get("care07", "/tariffs/PP199/document")
    assert doc.status_code == 200, doc.text
    d = doc.json()
    assert (d["version"], d["name"], d["source_doc"]) == ("2", "Smart Pack 199", "PP199_v2.pdf")
    assert [s["doc_id"] for s in d["sections"]] == ["tariff:PP199:v2:c3", "tariff:PP199:v2:c4"]
    assert d["sections"][0]["source_ref"] == "PP199_v2.pdf p.2 §3" and "Rs 5.00 per 1024 KB" in d["sections"][0]["body"]
    assert d["rates"][0]["price_per_unit"] == 5.0 and d["versions"] == [{"version": "2", "effective_from": d["effective_from"]}]
    assert env.get("care07", "/tariffs/PP199/document", at="2026-12-12").json()["version"] == "2"
    assert env.get("care07", "/tariffs/PP199/document", at="2026-10-01").status_code == 404   # まだ効いていない
    assert env.get("care07", "/tariffs/PP199/document", version="9").status_code == 404
    assert env.get("care07", "/tariffs/NOPE/document").status_code == 404
    assert env.get("care07", "/tariffs/PP199/document", version="2", at="2026-12-12").status_code == 422
    assert env.get("partner1", "/tariffs/PP199/document").status_code == 200       # 公開文書。tariff.read の役割
    assert env.get("secadmin", "/tariffs/PP199/document").status_code == 403


# --- インシデントをまとめる(D9) ---

def _device_incident(env):
    """検知が別のインシデントにする、装置のファイルの欠け(INC-0002、AL-2)。"""
    from psycopg.types.json import Jsonb

    env.sql("""INSERT INTO incident (incident_id, status, signature, title, opened_at, first_alarm_at, updated_at,
                                     alarm_count, causes, impact)
               SELECT 'INC-0002', 'open', %s, 'File sequence gap on NE_X', opened_at, first_alarm_at, updated_at,
                      1, '[]', '{}' FROM incident WHERE incident_id = %s""",
            (Jsonb([{"column": "ne_token", "value": "NE_X"}]), INCIDENT))
    env.sql("""INSERT INTO alarm (alarm_id, control, dims, bucket_start, count, amount_over, amount_under, subscribers,
                                  first_event_time, last_event_time, first_detected_at, updated_at, status, incident_id)
               SELECT 'AL-2', 'FILE_SEQUENCE_GAP', %s, bucket_start, 3, 0, 0, 0,
                      first_event_time, last_event_time, first_detected_at, updated_at, 'open', 'INC-0002'
               FROM alarm WHERE alarm_id = 'AL-1'""", (Jsonb({"ne_token": "NE_X", "source_file": "f.csv"}),))


def test_api_merge_incidents_moves_alarms_and_survives_rebundling(env):
    from racopilot.detector import bundling

    _device_incident(env)
    bundling.bundle(env.pg_dsn, env.analytics)                         # 検知は別のインシデントにする
    assert env.sql("SELECT incident_id FROM alarm WHERE alarm_id = 'AL-2'") == [{"incident_id": "INC-0002"}]

    merge = "/incidents/INC-0002/merge"
    body = {"into": INCIDENT, "reason": "the file gap on NE_X caused the PP199 over-charges"}
    assert env.post("care07", merge, body).status_code == 403
    assert env.post("ops1", merge, body).status_code == 403
    assert env.post("analyst1", merge, {**body, "into": "INC-0002"}).status_code == 422
    assert env.post("analyst1", merge, {**body, "into": "INC-9999"}).status_code == 404
    r = env.post("analyst1", merge, body)
    assert r.status_code == 200, r.text
    into = r.json()
    assert into["incident_id"] == INCIDENT and into["alarm_count"] == 2
    assert {a["alarm_id"] for a in into["alarms"]} == {"AL-1", "AL-2"}
    assert into["signature"] == []                                      # 共通の場所は無い
    gone = env.get("analyst1", "/incidents/INC-0002").json()
    assert (gone["status"], gone["merged_into"]) == ("merged", INCIDENT)
    row = env.audit("incident_merged", "allowed", "analyst1")[-1]
    assert row["object_id"] == "INC-0002" and row["detail"]["into"] == INCIDENT and row["detail"]["alarms_moved"] == 1
    assert env.sql("SELECT into_id, merged_by FROM incident_merge") == [{"into_id": INCIDENT, "merged_by": "analyst1"}]
    again = env.post("analyst1", merge, body)
    assert again.status_code == 409 and again.json()["error"]["code"] == "illegal_transition"

    # 検知がまとめ直しても、人がまとめたものは分け直さない(決まりを消すと、検知はまた分ける)
    bundling.bundle(env.pg_dsn, env.analytics)
    assert {r["alarm_id"]: r["incident_id"] for r in env.sql("SELECT alarm_id, incident_id FROM alarm")} == {
        "AL-1": INCIDENT, "AL-2": INCIDENT}
    env.sql("DELETE FROM incident_merge")
    bundling.bundle(env.pg_dsn, env.analytics)
    assert env.sql("SELECT incident_id FROM alarm WHERE alarm_id = 'AL-2'")[0]["incident_id"] != INCIDENT


def test_api_merge_is_refused_while_remediation_runs_or_the_detector_is_bundling(env):
    import psycopg

    from racopilot.detector.bundling import BUNDLE_LOCK_KEY

    _device_incident(env)
    aid = env.post("analyst1", "/adjustments", {
        "kind": "settlement_hold", "scope": "single", "incident_id": "INC-0002", "partner_id": "AREX1",
        "usage_date": "2026-12-12", "reason": "hold the partner settlement for the gap",
        "rollback_plan": "release the hold in the settlement system", "evidence": [{"type": "incident", "ref": "INC-0002"}]
    }).json()
    body = {"into": INCIDENT, "reason": "the file gap on NE_X caused the PP199 over-charges"}
    r = env.post("analyst1", "/incidents/INC-0002/merge", body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "adjustment_in_progress", aid
    env.post("ops1", f"/adjustments/{aid['adjustment_id']}/reject", {"comment": "merge first"})
    with psycopg.connect(env.pg_dsn) as other:
        other.execute("SELECT pg_advisory_lock(%s)", (BUNDLE_LOCK_KEY,))
        r = env.post("analyst1", "/incidents/INC-0002/merge", body)
        assert r.status_code == 409 and r.json()["error"]["code"] == "bundling_in_progress"
        other.execute("SELECT pg_advisory_unlock(%s)", (BUNDLE_LOCK_KEY,))
    assert env.post("analyst1", "/incidents/INC-0002/merge", body).status_code == 200


def test_join_pinned_groups_keeps_a_human_merge_together():
    from racopilot.detector.bundling import _join_pinned

    a = {"incident_id": "INC-B", "alarm_id": "1"}
    b = {"incident_id": "INC-B", "alarm_id": "2"}
    c = {"incident_id": None, "alarm_id": "3"}
    groups = [([("tariff_id", "PP199"), ("circle", "C07")], [a]), ([("tariff_id", "PP199"), ("circle", "C03")], [b]),
              ([("tariff_id", "PP1")], [c])]
    assert _join_pinned(groups, set()) == groups
    joined = _join_pinned(groups, {"INC-B"})
    assert joined == [([("tariff_id", "PP199")], [a, b]), ([("tariff_id", "PP1")], [c])]


def test_api_split_incident_keeps_the_human_split_after_rebundling(env):
    from psycopg.types.json import Jsonb

    from racopilot.detector import bundling

    # 同じ検査で、別のサークルのアラーム。検知は INC-0001 に一緒にまとめる
    env.sql("""INSERT INTO alarm (alarm_id, control, dims, bucket_start, count, amount_over, amount_under, subscribers,
                                  first_event_time, last_event_time, first_detected_at, updated_at, status, incident_id)
               SELECT 'AL-3', control, %s, bucket_start, 1, 20, 0, 1, first_event_time, last_event_time,
                      first_detected_at, updated_at, 'open', NULL FROM alarm WHERE alarm_id = 'AL-1'""",
            (Jsonb({"service": "data", "rating_group": "default", "tariff_id": "PP199", "circle": "CIRCLE03"}),))
    bundling.bundle(env.pg_dsn, env.analytics)
    together = {r["alarm_id"]: r["incident_id"] for r in env.sql("SELECT alarm_id, incident_id FROM alarm")}
    assert together["AL-3"] == together["AL-1"] == INCIDENT

    split = f"/incidents/{INCIDENT}/split"
    body = {"control": "RATING_MISMATCH", "dims": {"circle": "CIRCLE03"}, "reason": "CIRCLE03 runs a separate config"}
    assert env.post("care07", split, body).status_code == 403
    assert env.post("ops1", split, body).status_code == 403
    assert env.post("analyst1", split, {"reason": "no condition given here"}).status_code == 422
    r = env.post("analyst1", split, {**body, "control": "DUPLICATE_CHARGE"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_matching_alarms"
    r = env.post("analyst1", split, body)
    assert r.status_code == 200, r.text
    out = r.json()
    new_id = out["into"]["incident_id"]
    assert [a["alarm_id"] for a in out["into"]["alarms"]] == ["AL-3"] and out["into"]["status"] == "open"
    assert out["into"]["signature"] == [{"column": "circle", "value": "CIRCLE03"}]
    assert [a["alarm_id"] for a in out["from"]["alarms"]] == ["AL-1"] and out["from"]["alarm_count"] == 1
    row = env.audit("incident_split", "allowed", "analyst1")[-1]
    assert row["object_id"] == INCIDENT and row["detail"]["into"] == new_id and row["detail"]["alarms_moved"] == 1

    # まとめ直しても別のまま。決まりを消すと、検知はまた一緒にする
    bundling.bundle(env.pg_dsn, env.analytics)
    assert {r["alarm_id"]: r["incident_id"] for r in env.sql("SELECT alarm_id, incident_id FROM alarm")} == {
        "AL-1": INCIDENT, "AL-3": new_id}
    r = env.post("analyst1", f"/incidents/{new_id}/split", body)                              # 元が空になる
    assert r.status_code == 422 and r.json()["error"]["code"] == "would_empty_incident"
    env.sql("DELETE FROM incident_split")
    bundling.bundle(env.pg_dsn, env.analytics)
    again = {r["alarm_id"]: r["incident_id"] for r in env.sql("SELECT alarm_id, incident_id FROM alarm")}
    assert again["AL-1"] == again["AL-3"]


# --- 一覧の是正の要約(L1) ---

def test_api_incident_list_summarises_remediation_by_how_much_it_needs_people(env):
    def summary():
        return env.get("analyst1", "/incidents").json()["items"][0]["remediation"]

    assert summary() is None                                             # 是正が無い
    aid = env.post("analyst1", "/adjustments", BULK).json()["adjustment_id"]
    assert summary() == {"counts": {"proposed": 1}, "top": "proposed"}
    env.post("ops1", f"/adjustments/{aid}/approve")
    env.post("fin1", f"/adjustments/{aid}/approve")                      # 実行され、照合まで済む
    assert summary() == {"counts": {"done": 1}, "top": "done"}
    env.sql("""UPDATE adjustment SET params = params || '{"_attention": {"reason": "mismatch"}}' WHERE adjustment_id = %s""",
            (aid,))
    hold = env.post("analyst1", "/adjustments", {
        "kind": "settlement_hold", "scope": "single", "incident_id": INCIDENT, "partner_id": "AREX1",
        "usage_date": "2026-12-12", "reason": "hold the partner settlement for the gap",
        "rollback_plan": "release the hold in the settlement system", "evidence": [{"type": "incident", "ref": INCIDENT}]})
    assert hold.status_code == 201
    assert summary() == {"counts": {"needs_attention": 1, "proposed": 1}, "top": "needs_attention"}
    env.post("ops1", f"/adjustments/{hold.json()['adjustment_id']}/reject", {"comment": "not needed"})
    assert summary() == {"counts": {"needs_attention": 1}, "top": "needs_attention"}      # 却下は数えない
