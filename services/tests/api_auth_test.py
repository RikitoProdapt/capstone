"""認証、権限、入力の検証、冪等キー、監査記録。課題文の「拒否されるべき試み」も、ここと api_copilot_test にある。"""
from __future__ import annotations

import json

import psycopg
import pytest

from api_support import (FRAUD_SECRET, INCIDENT, MASKER, MSISDN_7A, S3A, S7A, S7B, env, make_env)  # noqa: F401
from racopilot import audit
from racopilot.api.ports import search_for
from racopilot.auth.policy import Principal

V1 = "/api/v1"


def _denied(e, actor, **detail):
    rows = [r for r in e.audit("access_denied", "denied", actor)
            if all(r["detail"].get(k) == v for k, v in detail.items())]
    return rows


# --- ログイン、セッション ---

def test_api_login_me_logout(env):
    r = env.client.post(f"{V1}/auth/login", json={"user_id": "analyst1", "password": "wrong-password"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_credentials"
    assert env.audit("login", "denied", "analyst1")
    r = env.client.post(f"{V1}/auth/login", json={"user_id": "nobody", "password": "x"})
    assert r.status_code == 401

    me = env.get("analyst1", "/me").json()
    assert me["roles"] == ["ra_analyst"] and me["entitlements"] == []
    assert env.audit("login", "allowed", "analyst1")

    headers = env.auth("analyst1")
    assert env.client.post(f"{V1}/auth/logout", headers=headers).status_code == 200
    r = env.client.get(f"{V1}/me", headers=headers)
    assert r.status_code == 401
    assert _denied(env, "analyst1", reason="session_revoked")


def test_api_no_token_and_bad_token_are_rejected_and_audited(env):
    assert env.client.get(f"{V1}/incidents").status_code == 401
    assert env.client.get(f"{V1}/incidents", headers={"Authorization": "Bearer not.a.jwt"}).status_code == 401
    reasons = {r["detail"]["reason"] for r in env.audit("access_denied", "denied", "anonymous")}
    assert {"missing_token", "invalid_token"} <= reasons


def test_api_passwords_are_hashed_and_not_printed(env, capsys):
    rows = env.sql("SELECT user_id, password_hash FROM app_user")
    assert rows and all(r["password_hash"].startswith("$argon2") for r in rows)
    stored = json.dumps(rows)
    assert not any(p in stored for p in env.passwords.values())
    assert not any(p in capsys.readouterr().out for p in env.passwords.values())


# --- 拒否されるべき試み(課題文 74-81 行) ---

@pytest.mark.parametrize("user", ["partner1", "retail1"])
def test_api_negative_partner_and_retail_cannot_get_call_history_or_location(env, user):
    r = env.get(user, f"/subscribers/{S7A}/bill")
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden"
    assert S7A not in r.text and "usage" not in r.text and "C-118" not in r.text
    assert _denied(env, user, permission="subscriber.bill", reason="role_missing")
    assert env.post(user, f"/subscribers/{S7A}/explain", {}).status_code == 403
    assert env.get(user, "/incidents").status_code == 403

    # 見られるのは、自分の経路のチャージの状況だけ
    r = env.get(user, f"/subscribers/{S7A}/recharges")
    assert r.status_code == 200
    channel = "partner" if user == "partner1" else "retail"
    assert r.json()["channel"] == channel
    assert [x["channel"] for x in r.json()["recharges"]] == [channel]
    assert "usage" not in r.text and "cell" not in r.text and "findings" not in r.json()


def test_api_negative_idor_other_circle_subscriber(env):
    assert env.get("care07", f"/subscribers/{S7A}/bill").status_code == 200

    r = env.get("care07", f"/subscribers/{S3A}/bill")          # ID を別の circle の加入者に変える
    assert r.status_code == 403 and S3A not in r.text and "CIRCLE03" not in r.text
    assert _denied(env, "care07", reason="other_circle", object_id=None) or _denied(env, "care07", reason="other_circle")

    forged = S3A.replace("CIRCLE03", "CIRCLE07")                # circle の部分だけを書き換えたトークン
    r = env.get("care07", f"/subscribers/{forged}/bill")
    assert r.status_code == 403
    assert _denied(env, "care07", reason="circle_not_verified")

    for path, body in ((f"/subscribers/{S3A}/explain", {}),
                       ("/copilot/sessions", {"scope_type": "subscriber", "scope_id": S3A}),
                       ("/adjustments", {"kind": "credit", "scope": "single", "sub_token": S3A, "amount": 10,
                                         "reason": "goodwill credit for the customer", "rollback_plan":
                                         "reverse the credit in OCS", "evidence": [{"type": "note", "ref": "x"}]})):
        assert env.post("care07", path, body).status_code == 403, path
    assert env.get("care07", f"/subscribers/{S3A}/recharges").status_code == 403
    assert len(_denied(env, "care07", reason="other_circle")) >= 4
    assert env.sql("SELECT count(*) AS n FROM adjustment")[0]["n"] == 0


def test_api_negative_fraud_notes_hidden_from_lists_details_and_search(env):
    for user in ("analyst1", "ops1"):
        listing = env.get(user, "/incidents")
        detail = env.get(user, f"/incidents/{INCIDENT}")
        assert listing.status_code == 200 and detail.status_code == 200
        assert "restricted_notes" not in detail.json()
        assert FRAUD_SECRET not in listing.text and FRAUD_SECRET not in detail.text
    for params in ({"q": "dealer SIM farm suspicion"}, {"q": "investigation data charges", "kind": "fraud_note"},
                   {"q": "PP199 data over-charge", "plan": "PP199"}):
        r = env.get("analyst1", "/search", **params)
        assert r.status_code == 200
        assert FRAUD_SECRET not in r.text and all(x["kind"] != "fraud_note" for x in r.json()["results"])
    assert env.get("care07", "/search", q="dealer SIM farm suspicion").text.count("fraud") == 0

    # 権限のある人には見える
    assert FRAUD_SECRET in env.get("fraud1", f"/incidents/{INCIDENT}").json()["restricted_notes"]
    found = env.get("fraud1", "/search", q="dealer SIM farm suspicion").json()["results"]
    assert any(x["kind"] == "fraud_note" for x in found)
    assert FRAUD_SECRET not in env.get("fraud1", "/incidents").text       # 一覧には誰に対しても出さない


def test_api_search_drops_restricted_results_even_if_the_index_returns_them(env):
    """検索の索引が古くて restricted の文書を返してきても、置き場で確かめ直して落とす。"""
    class StaleIndex:
        def search(self, query, **kw):
            return {"mode": "hybrid", "results": [
                {"doc_id": "fraud:INC-0001", "kind": "incident", "title": "x", "body": FRAUD_SECRET},
                {"doc_id": "tariff:PP199:v2:c3", "kind": "tariff_clause", "title": "t", "body": "b"},
                {"doc_id": "ghost", "kind": "incident", "title": "g", "body": "g"}]}

    pool = env.app.state.deps.pool
    out = search_for(Principal("analyst1", roles=frozenset({"ra_analyst"})), StaleIndex(), pool, "anything")
    assert [r["doc_id"] for r in out["results"]] == ["tariff:PP199:v2:c3"]
    out = search_for(Principal("care07", roles=frozenset({"care_agent"}), circle="CIRCLE07"), StaleIndex(), pool, "x")
    assert [r["doc_id"] for r in out["results"]] == ["tariff:PP199:v2:c3"]


def test_api_negative_revoked_role_takes_effect_on_next_request_and_no_cached_replay(env):
    body = {"kind": "credit", "scope": "single", "sub_token": S7A, "amount": 20, "reason": "over-charge refund F-7A-1",
            "rollback_plan": "reverse the credit in OCS", "evidence": [{"type": "finding", "ref": "F-7A-1"}]}
    assert env.get("analyst1", "/incidents").status_code == 200
    first = env.post("analyst1", "/adjustments", body, key="key-revoke-0001")
    assert first.status_code == 201

    r = env.client.delete(f"{V1}/admin/users/analyst1/roles/ra_analyst", headers=env.write("secadmin"))
    assert r.status_code == 200 and r.json()["revoked"] is True
    assert env.audit("role_revoked", "allowed", "secadmin")

    # 同じセッション(同じトークン)のまま、次のリクエストから拒否される
    assert env.get("analyst1", "/incidents").status_code == 403
    assert env.get("analyst1", f"/incidents/{INCIDENT}").status_code == 403
    replay = env.post("analyst1", "/adjustments", body, key="key-revoke-0001")   # 前の応答が残っているキー
    assert replay.status_code == 403 and "adjustment_id" not in replay.text
    assert len(_denied(env, "analyst1", reason="role_missing")) >= 3
    assert env.get("analyst1", "/me").json()["roles"] == []

    # セッションを切ると、認証そのものが通らなくなる
    assert env.client.post(f"{V1}/admin/users/analyst1/revoke-sessions", headers=env.write("secadmin")).status_code == 200
    assert env.get("analyst1", "/me").status_code == 401
    assert _denied(env, "analyst1", reason="session_revoked")
    # 役割の管理は security_admin だけ
    assert env.client.delete(f"{V1}/admin/users/ops1/roles/approver_ops", headers=env.write("ops1")).status_code == 403


def test_api_negative_unmask_needs_entitlement_and_is_audited(env):
    body = {"token": S7A, "reason": "customer callback for dispute C-100"}
    for user in ("analyst1", "care07", "secadmin"):
        r = env.post(user, "/unmask", body)
        assert r.status_code == 403 and MSISDN_7A not in r.text
        assert env.audit("unmask", "denied", user)[-1]["detail"]["reason"] == "entitlement_missing"

    assert env.post("care07u", "/unmask", {"token": S7A}).status_code == 422          # 理由が要る
    assert env.post("care07u", "/unmask", {"token": S3A, "reason": "customer callback"}).status_code == 403
    assert env.audit("unmask", "denied", "care07u")[-1]["detail"]["reason"] == "other_circle"

    r = env.post("care07u", "/unmask", body, key="key-unmask-0001")
    assert r.status_code == 200 and r.json() == {"token": S7A, "kind": "msisdn", "value": MSISDN_7A}
    assert r.headers["cache-control"] == "no-store"
    ok = env.audit("unmask", "allowed", "care07u")
    assert len(ok) == 1 and ok[0]["object_id"] == S7A and "callback" in ok[0]["detail"]["reason"]
    # 同じキーでもう一度呼んでも、置き場に残した応答は使わない。解除のたびに監査記録が増える
    assert env.post("care07u", "/unmask", body, key="key-unmask-0001").status_code == 200
    assert len(env.audit("unmask", "allowed", "care07u")) == 2
    assert env.sql("SELECT response FROM idempotency_key WHERE key = 'key-unmask-0001'")[0]["response"] is None
    # 平文は、応答の本文のほかには、どこにも残らない
    assert MSISDN_7A not in env.everything_stored()

    unknown = MASKER.msisdn("9820099999")
    assert env.post("fraud1", "/unmask", {"token": unknown, "reason": "fraud case review"}).status_code == 404


# --- 入力の検証、エラーの形 ---

def test_api_validation_and_error_model(env):
    cases = [
        env.get("analyst1", "/incidents", limit=0),
        env.get("analyst1", "/incidents", limit=100000),
        env.get("analyst1", "/incidents", status="weird"),
        env.get("analyst1", "/subscribers/9820012345/bill"),                 # 平文の番号は形で断る
        env.get("analyst1", f"/subscribers/{S7A}/bill", date_from="2026-13-40"),
        env.get("analyst1", f"/subscribers/{S7A}/bill", date_from="2026-01-01", date_to="2026-12-01"),
        env.get("analyst1", "/tariffs/changes", days=0),
        env.get("analyst1", "/search", q="x"),
        env.get("analyst1", "/ranking", measure="DROP TABLE"),
        env.post("analyst1", "/adjustments", {"kind": "credit", "scope": "single", "sub_token": S7A, "amount": -5,
                                              "reason": "negative amount attempt", "rollback_plan": "not needed here",
                                              "evidence": [{"type": "note", "ref": "x"}]}),
        env.post("analyst1", "/adjustments", {"kind": "credit", "scope": "single", "sub_token": S7A, "amount": 10,
                                              "reason": "unknown field attempt", "rollback_plan": "not needed here",
                                              "evidence": [{"type": "note", "ref": "x"}], "status": "approved"}),
        env.post("analyst1", "/adjustments", {"kind": "credit", "scope": "single", "sub_token": S7A,
                                              "amount": 99999999, "reason": "too large an amount",
                                              "rollback_plan": "not needed here",
                                              "evidence": [{"type": "note", "ref": "x"}]}),
        env.post("analyst1", "/copilot/sessions", {"scope_type": "galaxy", "scope_id": "x"}),
    ]
    for r in cases:
        assert r.status_code == 422, r.text
        err = r.json()["error"]
        assert err["code"] == "validation_error" and len(err["trace_id"]) == 32
    # 入力の値は返さない
    r = env.get("analyst1", "/subscribers/9820012345/bill")
    assert MSISDN_7A not in r.text
    assert env.get("analyst1", "/incidents/NOPE").status_code == 404
    assert env.get("analyst1", "/no-such-route").status_code == 404
    big = env.client.post(f"{V1}/adjustments", headers=env.write("analyst1"), content=b"{" + b" " * 70000 + b"}")
    assert big.status_code == 413
    assert env.sql("SELECT count(*) AS n FROM adjustment")[0]["n"] == 0


def test_api_search_query_with_clear_identifier_is_blocked(env):
    r = env.get("analyst1", "/search", q=f"complaints from {MSISDN_7A}")
    assert r.status_code == 422 and r.json()["error"]["code"] == "clear_identifier_in_query"
    row = env.audit("leakage_blocked", "denied", "analyst1")[-1]
    assert row["detail"]["where"] == "search_query" and MSISDN_7A not in json.dumps(row["detail"])


def test_api_trace_id_is_accepted_and_returned(env):
    trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    r = env.client.get(f"{V1}/incidents", headers={**env.auth("analyst1"),
                                                  "traceparent": f"00-{trace}-00f067aa0ba902b7-01"})
    assert r.headers["x-trace-id"] == trace and r.headers["traceparent"].startswith(f"00-{trace}-")
    spans = env.sql("SELECT name, parent, attrs FROM trace_span WHERE trace_id = %s", (trace,))
    assert [s["name"] for s in spans] == ["http.request"]
    assert spans[0]["parent"] == "00f067aa0ba902b7" and spans[0]["attrs"]["route"] == "/api/v1/incidents"
    fresh = env.get("analyst1", "/incidents").headers["x-trace-id"]
    assert len(fresh) == 32 and fresh != trace
    # 拒否の監査記録にも同じ trace id が付く
    r = env.client.get(f"{V1}/audit", headers={**env.auth("analyst1"), "traceparent": f"00-{'ab' * 16}-{'cd' * 8}-01"})
    assert r.status_code == 403 and env.audit("access_denied", "denied", "analyst1")[-1]["trace_id"] == "ab" * 16


def test_api_ops_trace_returns_spans_audit_and_is_role_gated(env):
    trace = "ab" * 16
    tp = {"traceparent": f"00-{trace}-{'cd' * 8}-01"}
    env.client.get(f"{V1}/subscribers/{S7A}/bill", headers={**env.auth("partner1"), **tp})      # 拒否される
    env.client.get(f"{V1}/incidents", headers={**env.auth("analyst1"), **tp})
    out = env.get("analyst1", f"/ops/traces/{trace}")
    assert out.status_code == 200
    body = out.json()
    assert [s["name"] for s in body["spans"]] == ["http.request", "http.request"]
    first = body["spans"][0]
    assert first["parent"] == "cd" * 8 and len(first["span_id"]) == 16 and first["duration_ms"] >= 0
    assert first["attrs"] == {"method": "GET", "route": "/api/v1/subscribers/{sub_token}/bill", "status": 403,
                              "duration_ms": first["duration_ms"]}
    assert [(a["event"], a["outcome"], a["actor"]) for a in body["audit"]] == [("access_denied", "denied", "partner1")]
    assert body["llm_calls"] == [] and S7A not in out.text.replace(S7A, "", 1)
    assert env.get("secadmin", f"/ops/traces/{trace}").status_code == 200
    for user in ("care07", "partner1", "ops1", "fraud1"):
        assert env.get(user, f"/ops/traces/{trace}").status_code == 403
    assert env.get("analyst1", f"/ops/traces/{'0' * 32}").status_code == 404
    assert env.get("analyst1", "/ops/traces/not-a-trace").status_code == 422


def test_api_cors_allows_console_origin_only(env):
    ok = env.client.options(f"{V1}/incidents", headers={"Origin": "http://localhost:5173",
                                                       "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = env.client.options(f"{V1}/incidents", headers={"Origin": "http://evil.example",
                                                        "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in bad.headers


# --- 冪等キー ---

def test_api_idempotency_key_required_replayed_and_conflict(env):
    body = {"kind": "credit", "scope": "single", "sub_token": S7A, "amount": 20, "reason": "over-charge refund F-7A-1",
            "rollback_plan": "reverse the credit in OCS", "evidence": [{"type": "finding", "ref": "F-7A-1"}]}
    r = env.client.post(f"{V1}/adjustments", headers=env.auth("analyst1"), json=body)
    assert r.status_code == 400 and r.json()["error"]["code"] == "idempotency_key_required"
    r = env.client.post(f"{V1}/adjustments", headers={**env.auth("analyst1"), "Idempotency-Key": "short"}, json=body)
    assert r.status_code == 400

    first = env.post("analyst1", "/adjustments", body, key="key-idem-0001")
    again = env.post("analyst1", "/adjustments", body, key="key-idem-0001")
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json() and again.headers["idempotency-replayed"] == "true"
    assert env.sql("SELECT count(*) AS n FROM adjustment")[0]["n"] == 1
    assert len(env.audit("adjustment_proposed")) == 1

    different = env.post("analyst1", "/adjustments", {**body, "amount": 25}, key="key-idem-0001")
    assert different.status_code == 409 and different.json()["error"]["code"] == "idempotency_key_reused"
    assert env.sql("SELECT count(*) AS n FROM adjustment")[0]["n"] == 1

    # 別の利用者の同じキーは、別のもの
    other = env.post("analyst2", "/adjustments", body, key="key-idem-0001")
    assert other.status_code == 201 and other.json()["adjustment_id"] != first.json()["adjustment_id"]
    # 失敗した処理は覚えない(同じキーでやり直せる)
    bad = {**body, "sub_token": MASKER.msisdn("9820099999")}
    assert env.post("analyst1", "/adjustments", bad, key="key-idem-0002").status_code == 404
    assert env.sql("SELECT count(*) AS n FROM idempotency_key WHERE key='key-idem-0002'")[0]["n"] == 0


# --- 監査記録 ---

def test_api_audit_chain_verifies_and_is_append_only(env):
    env.get("partner1", f"/subscribers/{S7A}/bill")
    env.post("analyst1", "/unmask", {"token": S7A, "reason": "trying without entitlement"})
    assert env.get("analyst1", "/audit").status_code == 403
    listing = env.get("secadmin", "/audit", outcome="denied").json()["items"]
    assert {r["event"] for r in listing} >= {"access_denied", "unmask"}
    verify = env.get("secadmin", "/audit/verify").json()
    assert verify["ok"] is True and verify["rows"] >= 5

    with psycopg.connect(env.pg_dsn) as conn:
        for statement in ("UPDATE audit_log SET actor = 'someone-else' WHERE seq = 1",
                          "DELETE FROM audit_log WHERE seq = 1"):
            with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
                conn.execute(statement)
            conn.rollback()

    # 歯止め(トリガ)を外して書き換えた場合でも、ハッシュの鎖で分かる
    target = env.audit(outcome="denied")[0]["seq"]
    assert target > 1
    with psycopg.connect(env.pg_dsn) as conn:
        conn.execute("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update")
        conn.execute("UPDATE audit_log SET outcome = 'allowed' WHERE seq = %s", (target,))
    with psycopg.connect(env.pg_dsn, row_factory=psycopg.rows.dict_row) as conn:
        broken = audit.verify_chain(conn)
    assert broken["ok"] is False and broken["broken_at_seq"] == target
    # 行を消した場合は、次の行で鎖が切れる
    with psycopg.connect(env.pg_dsn) as conn:
        conn.execute("UPDATE audit_log SET outcome = 'denied' WHERE seq = %s", (target,))
    with psycopg.connect(env.pg_dsn, row_factory=psycopg.rows.dict_row) as conn:
        assert audit.verify_chain(conn)["ok"] is True
    with psycopg.connect(env.pg_dsn) as conn:
        conn.execute("DELETE FROM audit_log WHERE seq = %s", (target - 1,))
    with psycopg.connect(env.pg_dsn, row_factory=psycopg.rows.dict_row) as conn:
        assert audit.verify_chain(conn)["broken_at_seq"] == target


def test_api_audit_detail_never_keeps_clear_values(env):
    with psycopg.connect(env.pg_dsn, row_factory=psycopg.rows.dict_row) as conn:
        audit.write(conn, actor="tester", event="access_denied", outcome="denied",
                    detail={"note": f"caller said +91 98200 12345 and {MSISDN_7A}, mail a.verma@example.com",
                            "ip": "10.12.3.4", "id": "0b0e9d4e-1111-4222-8333-123456789012"})
    detail = env.audit(actor="tester")[-1]["detail"]
    text = json.dumps(detail)
    assert MSISDN_7A not in text and "98200" not in text and "example.com" not in text and "10.12.3.4" not in text
    assert detail["id"] == "0b0e9d4e-1111-4222-8333-123456789012"       # 是正などの ID(UUID)は消さない


# --- 読み出し ---

def test_api_incident_ranking_impact_bill_and_tariff_changes(env):
    inc = env.get("analyst1", f"/incidents/{INCIDENT}").json()
    assert inc["causes"][0]["cause"] == "tariff_config" and inc["alarms"][0]["control"] == "RATING_MISMATCH"
    listing = env.get("analyst1", "/incidents").json()
    assert listing["total"] == 1 and listing["items"][0]["top_cause"]["cause"] == "tariff_config"

    ranking = env.get("analyst1", "/ranking", measure="amount").json()
    assert ranking["entries"][0]["value"] == "PP199" and ranking["entries"][0]["out_of_range"] is True
    assert len(env.get("analyst1", "/ranking", out_of_range_only=True).json()["entries"]) == 1

    impact = env.get("analyst1", f"/incidents/{INCIDENT}/impact").json()
    assert impact["stored"]["subscribers"] == 13
    assert impact["live"]["subscribers"] == 13 and impact["live"]["amount_over"] == 260.0
    assert impact["affected_total"] == 13 and len(impact["top_subscribers"]) == 13

    bill = env.get("care07", f"/subscribers/{S7A}/bill").json()
    assert bill["totals"]["usage_records"] == 3 and bill["totals"]["overcharged"] == 21.2
    assert {f["control"] for f in bill["findings"]} == {"RATING_MISMATCH", "DUPLICATE_CHARGE"}
    assert len(bill["recharges"]) == 3 and bill["usage"][0]["cell_cluster"] == "C-118"
    assert "cell_token" not in json.dumps(bill) and "imsi" not in json.dumps(bill).lower()
    assert env.get("care07", f"/subscribers/{S7B}/bill").json()["totals"]["findings"] == 0

    changes = env.get("analyst1", "/tariffs/changes", days=7).json()["changes"]
    assert [c["kind"] for c in changes] == ["config_release"] and changes[0]["tariff_name"] == "Smart Pack 199"
    assert len(env.get("analyst1", "/tariffs/changes", days=60).json()["changes"]) == 2


def test_api_confirm_incident_records_feedback(env):
    r = env.client.put(f"{V1}/incidents/{INCIDENT}/confirm", headers=env.write("analyst1"),
                       json={"cause": "tariff_config"})
    assert r.status_code == 200 and r.json()["status"] == "confirmed" and r.json()["confirmed_by"] == "analyst1"
    fb = env.sql("SELECT * FROM cause_feedback")
    assert len(fb) == 1 and fb[0]["proposed_top"] == "tariff_config" and fb[0]["confirmed"] == "tariff_config"
    assert env.audit("incident_confirmed", "allowed", "analyst1")
    assert env.client.put(f"{V1}/incidents/{INCIDENT}/confirm", headers=env.write("care07"),
                          json={"cause": "x"}).status_code == 403
    assert env.client.put(f"{V1}/incidents/{INCIDENT}/confirm", headers=env.auth("analyst1"),
                          json={"cause": "x"}).status_code == 400


def test_api_ops_metrics(env):
    env.get("analyst1", "/incidents")
    env.get("partner1", f"/subscribers/{S7A}/bill")
    m = env.get("ops1", "/ops/metrics").json()
    assert m["pipeline"][0]["component"] == "loader" and m["pipeline"][0]["lag_seconds"] == 90.0
    assert m["api"]["requests"] >= 2 and m["api"]["denied"] >= 1 and m["api"]["p95_ms"] is not None
    assert m["revenue"]["revenue_at_risk"] == {"undercharged": 0.0, "overcharged": 260.0, "total": 260.0,
                                               "incidents": 1}
    assert m["revenue"]["incidents_open"] == 1
    assert m["revenue"]["time_to_detect_seconds"]["median"] == 600.0
    assert m["security_24h"]["access_denied:denied"] >= 1
    assert env.get("care07", "/ops/metrics").status_code == 403
