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
    assert last["total"] == 13 and seen[0].keys() == {"sub_token", "circle", "amount_over", "amount_under", "findings"}
    # ちょうど割り切れるときは、空のページで終わる
    seen, pages, _ = _walk(env, "analyst1", f"/incidents/{INCIDENT}/affected", 13)
    assert len(seen) == 13 and pages == 2
    assert env.get("ops1", f"/incidents/{INCIDENT}/affected").status_code == 200
    assert env.get("care07", f"/incidents/{INCIDENT}/affected").status_code == 403
    assert env.get("analyst1", "/incidents/INC-9999/affected").status_code == 404
    assert env.get("analyst1", f"/incidents/{INCIDENT}/affected", after="not-a-token").status_code == 422
    assert env.get("analyst1", f"/incidents/{INCIDENT}/affected", limit=5001).status_code == 422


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
