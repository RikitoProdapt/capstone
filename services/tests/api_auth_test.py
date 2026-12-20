"""認証、権限、入力の検証、冪等キー、監査記録。課題文の「拒否されるべき試み」も、ここと api_copilot_test にある。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from api_support import (FRAUD_SECRET, INCIDENT, MASKER, MSISDN_7A, S3A, S7A, S7B, T0, env, make_env)  # noqa: F401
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
    # 種類で不正調査のメモを指定した試みは、拒否として監査記録に残る(結果は空のまま返す)
    assert _denied(env, "analyst1", reason="restricted_filtered")

    # 権限のある人には見える
    assert FRAUD_SECRET in env.get("fraud1", f"/incidents/{INCIDENT}").json()["restricted_notes"]
    found = env.get("fraud1", "/search", q="dealer SIM farm suspicion").json()["results"]
    assert any(x["kind"] == "fraud_note" for x in found)
    assert FRAUD_SECRET not in env.get("fraud1", "/incidents").text       # 一覧には誰に対しても出さない


def test_api_search_drops_restricted_results_even_if_the_index_returns_them(env):
    """検索の索引が古くて restricted の文書を返してきても、ストアで確かめ直して落とす。"""
    class StaleIndex:
        def search(self, query, **kw):
            return {"mode": "hybrid", "results": [
                {"doc_id": "fraud:INC-0001", "kind": "incident", "title": "x", "body": FRAUD_SECRET},
                {"doc_id": "tariff:PP199:v2:c3", "kind": "tariff_clause", "title": "t", "body": "b"},
                {"doc_id": "ghost", "kind": "incident", "title": "g", "body": "g"}]}

    pool = env.app.state.deps.pool
    out = search_for(Principal("analyst1", roles=frozenset({"ra_analyst"})), StaleIndex(), pool, "anything")
    assert [r["doc_id"] for r in out["results"]] == ["tariff:PP199:v2:c3"]
    assert _denied(env, "analyst1", reason="restricted_filtered")[-1]["detail"]["dropped"] == 1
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
    # 同じキーでもう一度呼んでも、ストアに残した応答は使わない。解除のたびに監査記録が増える
    assert env.post("care07u", "/unmask", body, key="key-unmask-0001").status_code == 200
    assert len(env.audit("unmask", "allowed", "care07u")) == 2
    assert env.sql("SELECT response FROM idempotency_key WHERE key = 'key-unmask-0001'")[0]["response"] is None
    # 平文は、応答の本文のほかには、どこにも残らない
    assert MSISDN_7A not in env.everything_stored()

    unknown = MASKER.msisdn("9820099999")
    assert env.post("fraud1", "/unmask", {"token": unknown, "reason": "fraud case review"}).status_code == 404


def test_api_negative_clear_number_typed_by_a_user_is_denied_and_not_stored_in_clear(env):
    """利用者が平文の番号を打っても(unmask、経路の ID、ログインの ID、確定する原因)、拒否は記録し、平文は残さない。"""
    r = env.post("partner1", "/unmask", {"token": MSISDN_7A, "reason": "customer callback for dispute"})
    assert r.status_code == 403
    denied = env.audit("unmask", "denied", "partner1")
    assert denied and denied[-1]["object_id"] == "[REMOVED]"
    assert env.get("partner1", f"/incidents/{MSISDN_7A}").status_code == 403
    assert env.client.post(f"{V1}/auth/login", json={"user_id": MSISDN_7A, "password": "wrong"}).status_code == 401
    r = env.client.put(f"{V1}/incidents/{INCIDENT}/confirm", headers=env.write("analyst1"),
                       json={"cause": f"tariff_config, subscriber {MSISDN_7A} called"})
    assert r.status_code == 200
    # 区切りや文字を付けた形も、値ごと伏せる(独立の確認で、自由文の検査だけでは抜けた形)
    variants = [f"{MSISDN_7A}a", f"x_{MSISDN_7A}", f".{MSISDN_7A}", f"{MSISDN_7A[:4]}_{MSISDN_7A[4:7]}_{MSISDN_7A[7:]}",
                f"{MSISDN_7A[:3]}.{MSISDN_7A[3:6]}.{MSISDN_7A[6:]}", f"{MSISDN_7A[:4]}:{MSISDN_7A[4:]}",
                "-".join(MSISDN_7A[i:i + 2] for i in range(0, 10, 2)), f"98XX-{MSISDN_7A}-SUB_AAAAAAAAAAAA",
                MSISDN_7A + "0" * 22, f"{MSISDN_7A[:8]}-{MSISDN_7A[8:]}00-4000-8000-{MSISDN_7A}00",
                f"INC-{MSISDN_7A[:8]}-{MSISDN_7A[8:]}ABCDEF", f"{MSISDN_7A[:5]}f{MSISDN_7A[5:]}" + "a" * 21]
    for v in variants:
        assert env.post("partner1", "/unmask", {"token": v, "reason": "customer callback for dispute"}).status_code in (403, 422)
        assert env.get("partner1", f"/incidents/{v}").status_code in (403, 404, 422)
        env.client.post(f"{V1}/auth/login", json={"user_id": v, "password": "wrong"})
    stored = env.everything_stored()
    assert MSISDN_7A not in stored and MSISDN_7A[4:] not in stored, [v for v in variants if v in stored]
    assert not [v for v in variants if v in stored]
    # 理由の文(detail)に書いた番号も、形を問わず伏せる
    r = env.post("fraud1", "/unmask", {"token": MASKER.msisdn("9820099999"),
                                       "reason": f"callback x_{MSISDN_7A} and {MSISDN_7A[:2]}-{MSISDN_7A[2:6]}-{MSISDN_7A[6:]}"})
    assert r.status_code == 404
    assert MSISDN_7A not in env.everything_stored() and "callback" in env.audit("unmask", "error", "fraud1")[-1]["detail"]["reason"]
    # 人が書く文(確定する原因)は、空白・コロン・日付に続けるなど、区切りを問わず番号を伏せて保存する
    spaced = " ".join(MSISDN_7A[i:i + 2] for i in range(0, 10, 2))
    for cause in (f"tariff_config {spaced}", f"tariff_config {':'.join(spaced.split())}", f"seen 2026-12-17T{MSISDN_7A}",
                  f"tariff_config {' '.join(MSISDN_7A)}"):
        r = env.client.put(f"{V1}/incidents/{INCIDENT}/confirm", headers=env.write("analyst1"), json={"cause": cause})
        assert r.status_code == 200, r.text
        stored = env.everything_stored()
        assert MSISDN_7A not in stored.replace(" ", "").replace(":", "").replace("-", ""), cause
    assert env.get("partner1", f"/incidents/INC-2098{MSISDN_7A[:4]}-{MSISDN_7A[4:]}AB").status_code in (403, 404, 422)
    assert MSISDN_7A[4:] + "AB" not in env.everything_stored()
    # このシステムの ID はそのまま残る
    assert env.audit("unmask", "denied", "partner1")[0]["object_id"] == "[REMOVED]"
    assert env.get("partner1", "/incidents/INC-20261217-ABCD1234").status_code == 403
    assert env.audit("access_denied", "denied", "partner1")[-1]["object_id"] == "INC-20261217-ABCD1234"
    with psycopg.connect(env.pg_dsn, row_factory=psycopg.rows.dict_row) as conn:
        assert audit.verify_chain(conn)["ok"] is True          # 伏せたのは書く前(ハッシュの鎖は保たれる)


def test_api_negative_cached_replay_is_refused_after_a_role_change(env):
    """役割の一部を外した後、同じキーで送り直しても、前の役割で作った応答(不正調査のメモ入り)は返さない。"""
    env.sql("INSERT INTO user_role (user_id, role) VALUES ('fraud1','ra_analyst') ON CONFLICT DO NOTHING")
    h = env.write("fraud1", "key-replay-roles-0001")
    first = env.client.put(f"{V1}/incidents/{INCIDENT}/assignee", headers=h, json={"user_id": "fraud1"})
    assert first.status_code == 200 and FRAUD_SECRET in first.text
    r = env.client.delete(f"{V1}/admin/users/fraud1/roles/fraud_investigator", headers=env.write("secadmin"))
    assert r.status_code == 200
    replay = env.client.put(f"{V1}/incidents/{INCIDENT}/assignee", headers=h, json={"user_id": "fraud1"})
    assert replay.status_code == 403 and FRAUD_SECRET not in replay.text
    assert _denied(env, "fraud1", reason="roles_changed")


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
        env.get("analyst1", "/degree/tables", measure="DROP TABLE"),
        env.get("analyst1", "/degree/tables", width_minutes=0),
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
    # 数字が10桁以上続く trace id は受け取らず、新しく作る(番号を足跡と監査記録に運び込めないように)
    smuggled = "9876501234abcdef9876501234abcdef"
    r = env.client.get(f"{V1}/incidents", headers={**env.auth("analyst1"), "traceparent": f"00-{smuggled}-{'cd' * 8}-01"})
    assert r.headers["x-trace-id"] != smuggled and not env.sql("SELECT 1 FROM trace_span WHERE trace_id = %s", (smuggled,))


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
    # trace id は呼ぶ側が決められる。監査記録の行は、監査記録を読める人(security_admin)にだけ返す
    assert body["audit"] is None and "partner1" not in out.text
    assert body["llm_calls"] == []
    admin = env.get("secadmin", f"/ops/traces/{trace}")
    assert admin.status_code == 200
    assert [(a["event"], a["outcome"], a["actor"]) for a in admin.json()["audit"]] == [
        ("access_denied", "denied", "partner1")]
    # 足跡を見たことも、監査記録に残る
    viewed = env.audit("audit_viewed", "allowed")
    assert [(v["actor"], v["object_type"], v["object_id"]) for v in viewed] == [
        ("analyst1", "trace", trace), ("secadmin", "trace", trace)]
    assert viewed[0]["detail"]["audit_rows"] is None and viewed[1]["detail"]["audit_rows"] == 1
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
    # 監査記録を読んだこと自体も、記録に残る
    viewed = env.audit("audit_viewed", "allowed", "secadmin")
    assert [v["detail"].get("action", "list") for v in viewed] == ["list", "verify"]
    assert viewed[0]["detail"]["filters"] == {"outcome": "denied"} and viewed[0]["detail"]["rows"] == len(listing)

    with psycopg.connect(env.pg_dsn) as conn:
        for statement in ("UPDATE audit_log SET actor = 'someone-else' WHERE seq = 1",
                          "DELETE FROM audit_log WHERE seq = 1", "TRUNCATE audit_log"):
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

    watches = env.get("analyst1", "/degree/watches").json()
    assert [w["watch"] for w in watches["watches"]] == ["usage", "files", "recharge", "log", "settlement"]
    degree = env.get("analyst1", "/degree/tables", end=(T0 - timedelta(hours=27)).isoformat(), width_minutes=240,
                     watch="recharge", measure="recharges", axis="channel").json()
    assert degree["bases"] == ["day", "week"] and degree["tables"][0]["axis"] == "channel"
    assert {r["value"]: r["now"] for r in degree["tables"][0]["rows"]} == {"partner": 1, "retail": 1, "wallet": 1}
    assert env.get("care07", "/degree/tables").status_code == 403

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

    # 「直近 N 日」は、データの最新時刻と今の時計の遅いほうから数える。試験データ(T0)が古くなっても届く幅で聞く
    days = min(90, (datetime.now(timezone.utc) - T0).days + 2)
    changes = env.get("analyst1", "/tariffs/changes", days=days).json()["changes"]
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
                                               "incidents": 1, "overcharged_outstanding": 260.0}
    assert m["revenue"]["incidents_open"] == 1
    assert m["revenue"]["time_to_detect_seconds"]["median"] == 600.0
    # アラームを検知してから、初めてインシデントに入るまで(要件 5 分)。初めて入った時刻はトリガが付け、付け替えでは変わらない
    env.sql("UPDATE alarm SET incident_id = NULL, first_bundled_at = NULL, created_at = now() - interval '2 seconds'")
    env.sql("UPDATE alarm SET incident_id = %s", (INCIDENT,))
    first = env.sql("SELECT first_bundled_at FROM alarm")[0]["first_bundled_at"]
    env.sql("UPDATE incident SET status = 'open' WHERE incident_id = %s", (INCIDENT,))
    env.sql("INSERT INTO incident (incident_id, status, signature, title, opened_at, first_alarm_at, updated_at)"
            " VALUES ('INC-OTHER', 'open', '[]', 'other', now(), now(), now())")
    env.sql("UPDATE alarm SET incident_id = 'INC-OTHER'")                    # まとめ直し
    assert env.sql("SELECT first_bundled_at FROM alarm")[0]["first_bundled_at"] == first
    after = env.get("ops1", "/ops/metrics").json()["revenue"]["alarm_to_incident_seconds"]
    assert after["alarms"] == 1 and 1.5 < after["median"] < 5
    assert m["security_24h"]["access_denied:denied"] >= 1
    assert env.get("care07", "/ops/metrics").status_code == 403


def test_api_live_stream_needs_ops_metrics(env):
    """ライブの画面の出来事は、運用の指標と同じ役割だけが見られる(流れる本体は live_feed_test)。"""
    assert env.get("care07", "/live/stream").status_code == 403
    assert env.get("ops1", "/live/stream", after=-1).status_code == 422


# --- 独立レビューで見つかった穴 ---

def test_api_audit_head_is_anchored_outside_the_table(env, monkeypatch, caplog):
    """鎖だけでは、末尾の行を消されても分からない。ログに出した控え(seq とハッシュ)と突き合わせると分かる。"""
    monkeypatch.setattr(audit, "ANCHOR_EVERY", 3)
    with caplog.at_level("INFO", logger="racopilot.audit.anchor"):
        for _ in range(7):
            env.get("partner1", f"/subscribers/{S7A}/bill")            # 拒否のたびに1行
    anchors = [r.getMessage() for r in caplog.records if r.name == "racopilot.audit.anchor"]
    assert len(anchors) >= 2
    seq, row_hash = anchors[0].split("seq=")[1].split(" row_hash=")
    assert env.sql("SELECT row_hash FROM audit_log WHERE seq = %s", (int(seq),))[0]["row_hash"] == row_hash

    out = env.get("secadmin", "/audit/verify", anchor_seq=int(seq), anchor_hash=row_hash).json()
    assert out["ok"] is True and out["anchor_ok"] is True and out["head_seq"] >= int(seq) and len(out["head_hash"]) == 64
    assert env.get("secadmin", "/audit/verify").json()["anchor_ok"] is None
    assert env.get("secadmin", "/audit/verify", anchor_seq=int(seq)).status_code == 422
    # 歯止めを外して、控えの行から後ろを全部消す。鎖は通るが、控えとは合わない
    with psycopg.connect(env.pg_dsn) as conn:
        conn.execute("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update")
        conn.execute("DELETE FROM audit_log WHERE seq >= %s", (int(seq),))
    with psycopg.connect(env.pg_dsn, row_factory=psycopg.rows.dict_row) as conn:
        cut = audit.verify_chain(conn, int(seq), row_hash)
    assert cut["ok"] is True and cut["anchor_ok"] is False


def test_api_unauthenticated_failures_cannot_flood_the_audit_log(env):
    for _ in range(40):
        assert env.client.get(f"{V1}/incidents", headers={"Authorization": "Bearer not.a.jwt"}).status_code == 401
    for _ in range(40):
        r = env.client.post(f"{V1}/auth/login", json={"user_id": "ops1", "password": "wrong-password-0000"})
        assert r.status_code == 401
    bad_token = [r for r in env.audit("access_denied", "denied", "anonymous") if r["detail"]["reason"] == "invalid_token"]
    bad_login = env.audit("login", "denied", "ops1")
    assert len(bad_token) == 5 and len(bad_login) == 5                # 送り元と種類ごとに、窓の中は最初の5件だけ
    assert all(r["detail"]["source"].startswith("src_") for r in bad_token + bad_login)
    # 窓が変わると、書かなかった件数を次の行に入れる(数は失わない)
    for state in env.app.state.deps.denials._state.values():
        state[0] -= 61
    env.client.post(f"{V1}/auth/login", json={"user_id": "ops1", "password": "wrong-password-0000"})
    assert env.audit("login", "denied", "ops1")[-1]["detail"]["suppressed_before"] == 35
    # 認証の済んだ利用者の拒否は、絞らない(1件ずつ残す)
    for _ in range(8):
        env.get("partner1", f"/subscribers/{S7A}/bill")
    assert len(_denied(env, "partner1")) == 8


def test_api_body_limit_applies_to_chunked_bodies(env):
    def chunks():
        yield b'{"user_id": "ops1", "password": "'
        for _ in range(80):
            yield b"a" * 1024
        yield b'"}'

    r = env.client.post(f"{V1}/auth/login", content=chunks(), headers={"Content-Type": "application/json"})
    assert "content-length" not in {k.lower() for k in r.request.headers}
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
    assert env.client.post(f"{V1}/auth/login", content=iter([b'{"user_id": "ops1", ', b'"password": "nope-nope-nope"}']),
                           headers={"Content-Type": "application/json"}).status_code == 401


def test_api_security_admin_cannot_grant_roles_to_themselves(env):
    r = env.post("secadmin", "/admin/users/secadmin/roles", {"role": "approver_finance"})
    assert r.status_code == 403
    assert _denied(env, "secadmin", reason="self_grant")
    assert env.get("secadmin", "/me").json()["roles"] == ["security_admin"]
    assert env.post("secadmin", "/admin/users/ops2/roles", {"role": "approver_finance"}).status_code == 200


def test_api_negative_unmask_scope_follows_bill_read(env):
    """unmask を持っていても、請求を読めない役割(partner / retail)は加入者を解除できない。"""
    from racopilot.auth import service as auth_service
    with psycopg.connect(env.pg_dsn, row_factory=psycopg.rows.dict_row) as conn:
        for user, role, channel in (("partner9", "partner_agent", "partner"), ("retail9", "retail_agent", "retail")):
            env.passwords[user] = f"{user}-pw-0123456789"
            auth_service.create_user(conn, user, user, env.passwords[user], [role], ["unmask"], None, channel)
    for user in ("partner9", "retail9"):
        r = env.post(user, "/unmask", {"token": S7A, "reason": "customer callback request"})
        assert r.status_code == 403 and MSISDN_7A not in r.text
        assert env.audit("unmask", "denied", user)[-1]["detail"]["reason"] == "outside_role_scope"
    # 加入者でないトークン(装置など)は、インシデントを読める役割だけ
    device = MASKER.imsi("404200123456789")
    r = env.post("care07u", "/unmask", {"token": device, "reason": "customer callback request"})
    assert r.status_code == 403
    assert env.audit("unmask", "denied", "care07u")[-1]["detail"]["reason"] == "token_kind_not_allowed"
    assert not env.audit("unmask", "allowed")


def test_api_idempotency_reservation_outlives_the_longest_request(env):
    from racopilot.api import core
    from racopilot.copilot import engine
    assert core.STALE_RESERVATION_S > engine.TURN_DEADLINE_S + 2 * 60 + 120      # 発言の締め切り + LLM の待ち + 余裕
    body = {"kind": "credit", "scope": "single", "sub_token": S7A, "amount": 20, "reason": "over-charge refund F-7A-1",
            "rollback_plan": "reverse the credit in OCS", "evidence": [{"type": "finding", "ref": "F-7A-1"}]}
    assert env.post("analyst1", "/adjustments", body, key="key-slow-0001").status_code == 201
    # 5分前に始まって、まだ終わっていない処理(応答が置かれていない)と同じ形にする
    env.sql("UPDATE idempotency_key SET status_code = NULL, response = NULL, created_at = now() - interval '300 seconds'"
            " WHERE key = 'key-slow-0001'")
    again = env.post("analyst1", "/adjustments", body, key="key-slow-0001")
    assert again.status_code == 409 and again.json()["error"]["code"] == "idempotency_in_progress"
    assert env.sql("SELECT count(*) AS n FROM adjustment")[0]["n"] == 1


def test_api_incident_list_shows_open_work_by_impact(env):
    def add(incident_id, status, impact, minutes):
        env.sql("""INSERT INTO incident (incident_id, status, signature, title, opened_at, first_alarm_at, updated_at,
                                         alarm_count, causes, impact)
                   VALUES (%s, %s, '[]', %s, now(), now() - make_interval(mins => %s), now(), %s, '[]', %s)""",
                (incident_id, status, f"incident {incident_id}", minutes, 0 if status == "cleared" else 1,
                 json.dumps(impact)))

    measured = lambda under, over: {"amount_under": under, "amount_over": over, "estimated": False,   # noqa: E731
                                    "measured": {"amount_under": under, "amount_over": over}, "estimate": None}
    add("INC-BIG", "confirmed", measured(900.0, 100.0), 5)
    add("INC-SMALL", "open", measured(10.0, 0.0), 1)
    add("INC-EST", "open", {"amount_under": 50000.0, "amount_over": 0.0, "estimated": True,
                            "measured": {"amount_under": 0.0, "amount_over": 0.0},
                            "estimate": {"amount_under": 50000.0, "amount_over": 0.0}}, 3)
    add("INC-OLDFMT", "mitigated", {"amount_under": 300.0, "amount_over": 0.0}, 2)
    add("INC-CLEARED", "cleared", measured(99999.0, 0.0), 4)
    add("INC-MERGED", "merged", measured(88888.0, 0.0), 6)

    listing = env.get("analyst1", "/incidents").json()
    # 既定は手を付けるものだけ。数えた額の大きい順、次に見積もりの額。cleared と merged は出ない
    assert [i["incident_id"] for i in listing["items"]] == ["INC-BIG", "INC-OLDFMT", INCIDENT, "INC-SMALL", "INC-EST"]
    assert listing["total"] == 5
    assert [i["incident_id"] for i in env.get("analyst1", "/incidents", status="cleared").json()["items"]] == ["INC-CLEARED"]
    everything = env.get("analyst1", "/incidents", status="all").json()
    assert everything["total"] == 7 and everything["items"][0]["incident_id"] == "INC-CLEARED"
    assert env.get("analyst1", "/incidents", status="bogus").status_code == 422

    m = env.get("ops1", "/ops/metrics").json()["revenue"]
    assert m["incidents_open"] == 4                                    # open と confirmed。cleared と merged は数えない
    assert m["revenue_at_risk"]["incidents"] == 4 and m["revenue_at_risk"]["undercharged"] == 900.0 + 10.0 + 50000.0
    assert m["incidents_by_status"]["cleared"] == 1
    # 検知までの時間も、cleared と merged を母集団に入れない
    env.sql("""INSERT INTO alarm (alarm_id, control, dims, bucket_start, count, amount_over, amount_under,
                                  subscribers, first_event_time, last_event_time, first_detected_at, updated_at,
                                  status, incident_id)
               SELECT 'AL-C', control, dims, bucket_start, count, amount_over, amount_under, subscribers,
                      now() - interval '9 days', last_event_time, first_detected_at, updated_at, status, 'INC-CLEARED'
               FROM alarm WHERE alarm_id = 'AL-1'""")
    detect = env.get("ops1", "/ops/metrics").json()["revenue"]["time_to_detect_seconds"]
    assert detect["incidents"] == 1 and detect["median"] == 600.0
