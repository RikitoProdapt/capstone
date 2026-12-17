"""窓口の CRM の代役。苦情の状態の更新を受け、同じ更新は 1 回だけ数える。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from opsim.crm import create_app


def _update(update_id, event, status, incident="INC-1", **extra):
    return {"update_id": update_id, "event": event, "complaint_id": "CMP-1", "incident_id": incident,
            "cause": "tariff_config", "status": status, **extra}


def test_updates_are_kept_once_and_the_latest_status_per_incident_wins(tmp_path):
    with TestClient(create_app(tmp_path / "crm.sqlite")) as crm:
        assert crm.get("/complaints/CMP-1").status_code == 404
        assert crm.post("/complaint-updates", json=_update(1, "cause_confirmed", "cause_confirmed")).json() == {
            "accepted": True}
        assert crm.post("/complaint-updates", json=_update(1, "cause_confirmed", "cause_confirmed")).json() == {
            "accepted": False}                                    # 送り直し
        crm.post("/complaint-updates", json=_update(2, "credited", "credited", adjustment_id="ADJ-9"))
        crm.post("/complaint-updates", json=_update(3, "cause_confirmed", "cause_confirmed", incident="INC-2"))
        got = crm.get("/complaints/CMP-1").json()
        assert got["status_by_incident"] == {"INC-1": "credited", "INC-2": "cause_confirmed"}
        assert [h["update_id"] for h in got["history"]] == [1, 2, 3] and got["history"][1]["adjustment_id"] == "ADJ-9"
