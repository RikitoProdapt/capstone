"""アラームをまとめる、原因の順位、影響の試験。アラームは loader を通して入れる(ストアは実物)。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from racopilot.detector import on_alarms_changed
from racopilot.detector.bundling import Background, group_alarms, log_binomial_tail
from racopilot.loader import Message, apply_batch

H10 = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
WALL = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

# ふだんの通信量(件数)。装置10台、タリフ10種類は均等。data が半分。
USUAL = {
    "ne_token": {f"NE_{i}": 100 for i in range(10)},
    "tariff_id": {f"T{i}": 100 for i in range(10)},
    "service": {"data": 500, "voice": 300, "sms": 150, "roaming": 50},
    "rating_group": {"default": 400, "zr-social": 100, "local": 200, "std": 100, "sms": 150, "roam-data": 30,
                     "roam-voice": 20},
    "circle": {f"CIRCLE0{i}": 200 for i in range(1, 6)},
    "cell_cluster": {f"C-{i}": 20 for i in range(50)},
    "partner_id": {"": 950, "P1": 25, "P2": 25},
    "format": {"csv": 500, "fw": 500},
}


USAGE_HOURS = (-48, 0, 1, 2)          # 試験のアラームが出る時間帯。どの時間帯にも同じ通信を置く


def usual_usage():
    """ふだんの通信。USUAL の割合どおりの利用記録を、時間帯ごとに 1000 件。

    カラムごとに値を割合の数だけ並べ、決まった種の乱数で混ぜる(毎回同じ並び。カラムどうしは無関係になる)。
    """
    import random

    lists = {}
    for seed, (c, values) in enumerate(USUAL.items()):
        lists[c] = [v for v, n in values.items() for _ in range(n)]
        random.Random(seed).shuffle(lists[c])
    rows = []
    for hour in USAGE_HOURS:
        for i in range(1000):
            at = H10 + timedelta(hours=hour, seconds=3 * i + 1)
            cell = {c: lists[c][i] for c in USUAL}
            if cell["cell_cluster"] == "C-7":       # cell_cluster は1つの circle の中にある(実際の網と同じ)
                cell["circle"] = "CIRCLE03"
            rows.append(dict(
                record_id=f"U{hour}-{i}", sub_token=f"98XX-{cell['circle']}-SUB_U{i % 200:09d}", imsi_token="IMSI_X",
                imei_token="IMEI_X", unit="KB", start_time=at, quantity=100, cell_token="CELL_X", rated_amount=0.5,
                source_file="USG_usual.csv", file_seq=1, line_no=i, arrived_at=at + timedelta(seconds=30),
                **{**cell, "partner_id": cell["partner_id"] or None}))
    return rows


@pytest.fixture
def pg(pg_dsn, analytics):
    """業務のストア。分析用のストア(同じ試験の `analytics`)に、ふだんの通信を入れておく。"""
    analytics.insert("usage", usual_usage())
    return pg_dsn


_n = 0


def alarm(control, dims, *, hour=0, detected=None, count=5, over=0.0, under=0.0,
          subscribers=5, alarm_id=None):
    global _n
    _n += 1
    bucket = H10 + timedelta(hours=hour)
    detected = detected or bucket + timedelta(minutes=5, seconds=_n)
    return dict(alarm_id=alarm_id or f"AL-{_n:04d}", control=control, dims=dims,
                bucket_start=bucket.isoformat(), count=count, amount_over=over, amount_under=under,
                subscribers=subscribers, first_event_time=(bucket + timedelta(minutes=1)).isoformat(),
                last_event_time=(bucket + timedelta(minutes=50)).isoformat(),
                first_detected_at=detected.isoformat(), updated_at=detected.isoformat(), status="open",
                sample_refs=[])



def finding(i, control, dims, sub, delta, hour=0):
    full = dict(service=None, rating_group=None, tariff_id=None, ne_token=None, circle=None, cell_cluster=None,
                partner_id=None, source_file=None)
    full.update(dims)
    at = H10 + timedelta(hours=hour, minutes=10)
    return dict(finding_id=f"F-{control}-{i}", control=control, ref_type="usage", ref_id=f"R{i}", sub_token=sub,
                dims=full, event_time=at.isoformat(), expected=1.0, actual=1.0 + (delta or 0), delta=delta, detail={},
                detected_at=(at + timedelta(seconds=5)).isoformat())


def send(analytics, pg, alarms, findings=()):
    messages = [Message("ra.alarm", a) for a in alarms] + [Message("ra.finding", f) for f in findings]
    apply_batch(messages, analytics, pg)
    return on_alarms_changed(analytics, pg, now=WALL)


def incidents(pg):
    with psycopg.connect(pg, row_factory=dict_row) as conn:
        out = conn.execute("SELECT * FROM incident ORDER BY opened_at, incident_id").fetchall()
        for inc in out:
            inc["alarms"] = [r["alarm_id"] for r in conn.execute(
                "SELECT alarm_id FROM alarm WHERE incident_id = %s ORDER BY alarm_id", (inc["incident_id"],))]
    return out


def kinds(cause):
    return {e["kind"] for e in cause["evidence"]}


# --- 4つの原因の種類 ---

def tariff_case():
    alarms, findings = [], []
    for i in range(12):
        dims = dict(service="data", rating_group="default", tariff_id="T7", ne_token=f"NE_{i % 6}",
                    circle=f"CIRCLE0{i % 4 + 1}", cell_cluster=f"C-{i}")
        alarms.append(alarm("RATING_MISMATCH", dims, hour=i % 2, over=7.5))
        findings += [finding(f"t{i}-{j}", "RATING_MISMATCH", dims, f"SUB-T-{i}-{j}", 1.5, hour=i % 2) for j in range(5)]
    return alarms, findings


def test_tariff_cause(analytics, pg):
    with psycopg.connect(pg) as conn:
        conn.execute("INSERT INTO tariff_change (tariff_id, kind, version, changed_at, source) VALUES "
                     "('T7', 'config_release', '18', %s, 'NE_CHG'), ('T2', 'config_release', '4', %s, 'NE_CHG')",
                     (H10 - timedelta(minutes=30), H10 - timedelta(minutes=30)))
    send(analytics, pg, *tariff_case())
    (inc,) = incidents(pg)
    assert inc["alarm_count"] == 12 and inc["signature"][0] == {"column": "tariff_id", "value": "T7"}
    assert {"column": "service", "value": "data"} in inc["signature"]           # 全員が持ち、偶然では説明できない
    assert inc["title"].startswith("Rating mismatch · tariff T7")
    causes = inc["causes"]
    assert [c["cause"] for c in causes][0] == "tariff" and causes[0]["score"] > 0.9
    assert kinds(causes[0]) == {"rating_controls", "one_tariff", "across_elements", "recent_change"}
    assert all(c["score"] < 0.2 for c in causes[1:])
    change = next(e for e in causes[0]["evidence"] if e["kind"] == "recent_change")
    assert "config_release" in change["text"] and "18" in change["text"] and change["strength"] > 0.99
    assert all(e["strength"] > 0 and e["text"] for c in causes for e in c["evidence"])
    impact = inc["impact"]
    assert impact["subscribers"] == 60 and impact["findings"] == 60 and impact["amount_over"] == 90.0
    assert impact["amount_under"] == 0 and impact["estimated"] is False and impact["estimate"] is None
    assert sum(c["subscribers"] for c in impact["by_circle"]) == 60 and len(impact["by_circle"]) == 4


def mediation_case():
    ne = "NE_3"
    alarms = [alarm("FILE_SEQUENCE_GAP", dict(ne_token=ne, source_file=f"USG_x_{i}.csv"), count=1) for i in range(2)]
    alarms += [alarm("FILE_COUNT_MISMATCH", dict(ne_token=ne, source_file=f"USG_x_{i}.csv"), count=1) for i in range(2)]
    alarms.append(alarm("MEDIATION_IN_OUT_DIFF", dict(ne_token=ne, source_file="USG_x_1.csv"), count=1))
    return alarms, []


def test_mediation_cause(analytics, pg):
    send(analytics, pg, *mediation_case())
    (inc,) = incidents(pg)
    assert inc["alarm_count"] == 5 and inc["signature"] == [{"column": "ne_token", "value": "NE_3"}]
    causes = inc["causes"]
    assert causes[0]["cause"] == "mediation" and causes[0]["score"] == 1.0
    assert kinds(causes[0]) == {"mediation_controls", "one_element", "across_tariffs"}
    assert all(c["score"] == 0 and c["evidence"] == [] for c in causes[1:])
    impact = inc["impact"]
    assert impact["estimated"] is False and impact["findings"] == 0 and impact["estimate"] is None


def test_lost_records_are_priced_per_element():
    """自社の装置で消えた件数 × その装置の1件あたりの課金額。同じファイルを2つの側から見た件数は二重に数えない。"""
    from racopilot.detector.impact import losses_of

    at = H10
    findings = [
        dict(control="MEDIATION_IN_OUT_DIFF", ne_token="NE_3", source_file="USG_1.csv", event_time=at,
             detail='{"records_in": "50", "records_out": "10", "lost": "40"}'),
        dict(control="FILE_COUNT_MISMATCH", ne_token="NE_3", source_file="USG_1.csv", event_time=at,
             detail={"missing_count": "40"}),                                    # 上と同じ 40 件
        dict(control="FILE_COUNT_MISMATCH", ne_token="NE_3", source_file="USG_2.csv", event_time=at,
             detail={"missing_count": "-3"}),                                    # 多く届いた分は消えていない
        dict(control="FILE_SEQUENCE_GAP", ne_token="NE_3", source_file="USG_5.csv", event_time=at,
             detail={"missing_count": "2"}),
        dict(control="FILE_SEQUENCE_GAP", ne_token="NE_9", source_file="USG_9.csv", event_time=at,
             detail={"missing_count": "1"})]
    rates = [dict(ne_token="NE_3", files=4, declared_records=200,
                  by_hour={10: dict(rated_records=100, rated_amount=50.0),       # 消えた時間帯の単価 0.5
                           3: dict(rated_records=10, rated_amount=100.0)}),      # ほかの時間帯は使わない
             dict(ne_token="NE_9", files=0, declared_records=0, by_hour={})]
    out = losses_of(findings, rates)
    assert out["missing_records"] == 140 and out["amount_under"] == 70.0
    ne3, ne9 = out["elements"]
    assert (ne3["lost_in_files"], ne3["files_missing"], ne3["lost_records"], ne3["amount"]) == (40, 2, 140, 70.0)
    assert (ne9["lost_records"], ne9["priced"], ne9["amount"]) == (0, False, 0.0)   # 比べる記録が無い


def test_mediation_loss_is_estimated_from_the_element_history(analytics, pg):
    """中継で消えた記録は数えられない。消えた件数に、その装置の消える前の1件あたりの課金額を掛けて見積もる。"""
    alarms, _ = mediation_case()
    before = H10 - timedelta(hours=48)
    analytics.insert("file_event", [dict(
        event_id=f"T{i}", source_file=f"USG_old_{i}.csv", stream="NE_3", ne_token="NE_3", partner_id=None,
        file_seq=i, kind="TRAILER", declared_count=30, arrived_count=30, created_at=None,
        arrived_at=before + timedelta(minutes=i)) for i in range(2)])
    lost = [("MEDIATION_IN_OUT_DIFF", "USG_x_1.csv", {"records_in": "40", "records_out": "4", "lost": "36"}),
            ("FILE_COUNT_MISMATCH", "USG_x_1.csv", {"missing_count": "36"}),
            ("FILE_COUNT_MISMATCH", "USG_x_0.csv", {"missing_count": "20"}),
            ("FILE_SEQUENCE_GAP", "USG_x_0.csv", {"missing_count": "1"})]
    findings = []
    for i, (control, file, detail) in enumerate(lost):
        f = finding(f"m{i}", control, dict(ne_token="NE_3", source_file=file), None, None)
        findings.append({**f, "ref_type": "file", "ref_id": file, "detail": detail})
    send(analytics, pg, alarms, findings)
    (inc,) = incidents(pg)
    impact = inc["impact"]
    assert impact["estimated"] is True and impact["measured"]["amount_under"] == 0
    (ne3,) = impact["estimate"]["elements"]
    assert (ne3["lost_records"], ne3["priced"]) == (36 + 20 + 30, True)       # ファイル1つは 30 件、単価 0.5
    assert impact["amount_under"] == impact["estimate"]["amount_under"] == 43.0
    assert impact["estimate"]["lines"] == []


def partner_case():
    alarms, findings = [], []
    for i in range(3):
        dims = dict(partner_id="P1", service="roaming", rating_group="roam-data", source_file=f"STL_P1_{i}.csv")
        alarms.append(alarm("SETTLEMENT_MISMATCH", dims, under=120.0, count=1, subscribers=0))
        findings.append(finding(f"p{i}", "SETTLEMENT_MISMATCH", dims, None, -120.0))
    for i in range(4):
        dims = dict(partner_id="P1", service="roaming", rating_group="roam-data", tariff_id=f"T{i}",
                    ne_token=f"NE_{i}", circle=f"CIRCLE0{i + 1}")
        alarms.append(alarm("UNRATED_USAGE", dims))
        findings += [finding(f"u{i}-{j}", "UNRATED_USAGE", dims, f"SUB-P-{i}-{j}", None) for j in range(3)]
    return alarms, findings


def test_partner_cause(analytics, pg):
    analytics.insert("log_event", [dict(event_id="L1", ts=H10 - timedelta(hours=2), ne_token="NE_CHG", net_token="NET_X",
                                        level="ERROR", component="charging", event="PARTNER_SYNC",
                                        attrs={"partner": "P1", "status": "failed"}, message="sync failed",
                                        arrived_at=H10 - timedelta(hours=2))])
    send(analytics, pg, *partner_case())
    (inc,) = incidents(pg)
    assert inc["alarm_count"] == 7 and inc["signature"][0] == {"column": "partner_id", "value": "P1"}
    causes = inc["causes"]
    assert causes[0]["cause"] == "partner" and causes[0]["score"] == 1.0
    assert kinds(causes[0]) == {"partner_controls", "roaming", "one_partner", "partner_sync_failed"}
    assert "PARTNER_SYNC" in next(e["text"] for e in causes[0]["evidence"] if e["kind"] == "partner_sync_failed")
    assert causes[1]["score"] < 0.3
    assert "rating_controls" not in kinds(next(c for c in causes if c["cause"] == "tariff"))   # ローミングの未課金は料金設定の根拠にしない
    impact = inc["impact"]
    assert impact["amount_under"] == 360.0 and impact["amount_over"] == 0 and impact["subscribers"] == 12
    assert impact["findings"] == 15


def fraud_case():
    alarms, findings = [], []
    for i in range(4):
        dims = dict(service="data", rating_group="zr-social", tariff_id=f"T{i % 3}", ne_token=f"NE_{i % 2}",
                    circle="CIRCLE03", cell_cluster="C-7")
        alarms.append(alarm("INVALID_ZERO_RATING", dims, under=50.0, subscribers=2, count=10))
        findings += [finding(f"z{i}-{j}", "INVALID_ZERO_RATING", dims, f"SUB-F-{j % 2}", -5.0) for j in range(10)]
    for i in range(2):
        dims = dict(circle="CIRCLE03", cell_cluster="C-7")
        alarms.append(alarm("BALANCE_CONTINUITY", dims, subscribers=1, count=3))
        findings += [finding(f"b{i}-{j}", "BALANCE_CONTINUITY", dims, "SUB-F-0", None) for j in range(3)]
    return alarms, findings


def test_fraud_cause(analytics, pg):
    send(analytics, pg, *fraud_case())
    (inc,) = incidents(pg)
    assert inc["alarm_count"] == 6 and inc["signature"][0] == {"column": "cell_cluster", "value": "C-7"}
    causes = inc["causes"]
    assert causes[0]["cause"] == "fraud" and causes[0]["score"] > 0.7
    assert kinds(causes[0]) == {"fraud_controls", "few_subscribers", "one_cell_cluster"}
    few = next(e for e in causes[0]["evidence"] if e["kind"] == "few_subscribers")
    assert few["strength"] > 0.5 and "2 subscribers" in few["text"]
    assert causes[1]["score"] < causes[0]["score"] - 0.2
    impact = inc["impact"]
    assert impact["subscribers"] == 2 and impact["amount_under"] == 200.0 and impact["estimated"] is False


# --- まとめ方 ---

def test_first_alarm_opens_incident_and_id_stays_while_it_is_refined(analytics, pg):
    t_alarms, t_findings = tariff_case()
    first = t_alarms[0]
    (incident_id,) = send(analytics, pg, [first], t_findings)
    (inc,) = incidents(pg)
    # 1件目から存在する。開いた時刻は最初のアラームを検知した時刻。共通点はまだ、そのアラーム自身の場所
    assert inc["incident_id"] == incident_id and inc["alarm_count"] == 1 and inc["status"] == "open"
    assert inc["opened_at"] == datetime.fromisoformat(first["first_detected_at"])
    assert inc["signature"][0]["column"] == "cell_cluster"                      # ふだんの割合が最も小さいもの
    assert inc["impact"]["subscribers"] == 5

    send(analytics, pg, t_alarms[1:6])
    (inc,) = incidents(pg)
    assert inc["incident_id"] == incident_id and inc["alarm_count"] == 6        # 同じ ID のまま育つ
    assert inc["signature"][0] == {"column": "tariff_id", "value": "T7"}
    assert inc["opened_at"] == datetime.fromisoformat(first["first_detected_at"])
    assert inc["causes"][0]["cause"] == "tariff"

    # 同じ時間帯に、別の場所(装置 NE_3)で別のことが起きる → 別のインシデント。元の ID は変わらない
    m_alarms, _ = mediation_case()
    send(analytics, pg, t_alarms[6:] + m_alarms)
    both = incidents(pg)
    assert len(both) == 2
    tariff = next(i for i in both if i["incident_id"] == incident_id)
    other = next(i for i in both if i["incident_id"] != incident_id)
    assert tariff["alarm_count"] == 12 and tariff["causes"][0]["cause"] == "tariff"
    assert other["alarm_count"] == 5 and other["causes"][0]["cause"] == "mediation"
    assert other["signature"] == [{"column": "ne_token", "value": "NE_3"}]
    assert set(other["alarms"]) == {a["alarm_id"] for a in m_alarms}

    # 何も変わっていなければ、まとめ直しても何も書き換えない
    assert on_alarms_changed(analytics, pg, now=WALL + timedelta(hours=1)) == []


def test_common_value_with_large_traffic_share_is_not_a_common_point(analytics, pg):
    """2件とも service=data(通信の半分)というだけでは、まとめない。"""
    a = alarm("RATING_MISMATCH", dict(service="data", tariff_id="T1", ne_token="NE_1", cell_cluster="C-1"))
    b = alarm("DUPLICATE_CHARGE", dict(service="data", tariff_id="T2", ne_token="NE_2", cell_cluster="C-2"))
    send(analytics, pg, [a, b])
    assert [i["alarm_count"] for i in incidents(pg)] == [1, 1]
    # 同じ装置(通信の1割)なら、2件でもまとめる
    c = alarm("FILE_SEQUENCE_GAP", dict(ne_token="NE_1"))
    send(analytics, pg, [c])
    by_count = sorted(incidents(pg), key=lambda i: i["alarm_count"])
    assert [i["alarm_count"] for i in by_count] == [1, 2]
    assert set(by_count[1]["alarms"]) == {a["alarm_id"], c["alarm_id"]}
    assert by_count[1]["signature"][0] == {"column": "ne_token", "value": "NE_1"}


def test_same_place_joins_over_days_and_other_dims_do_not_split_it(analytics, pg):
    """全員が tariff_id=T7 かつ rating_group=default。circle、装置、相手先はばらばらで、2日前のものもある。"""
    alarms = [alarm("RATING_MISMATCH", dict(service="data", rating_group="default", tariff_id="T7",
                                            ne_token=f"NE_{i % 7}", circle=f"CIRCLE0{i % 5 + 1}",
                                            partner_id=("P1", "P2")[i % 2]), hour=(-48, 0, 1, 2)[i % 4])
              for i in range(40)]
    # 別の検査が、同じ circle のあちこちで鳴っている(circle には偏っていない)
    noise = [alarm("BALANCE_CONTINUITY", dict(circle=f"CIRCLE0{i % 5 + 1}", channel=("wallet", "retail")[i % 2]),
                   hour=(-48, 0, 1, 2)[i % 4]) for i in range(20)]
    send(analytics, pg, alarms + noise)
    by_title = {i["title"]: i for i in incidents(pg)}
    assert len(by_title) == 2
    tariff = next(i for i in by_title.values() if i["title"].startswith("Rating mismatch"))
    assert tariff["alarm_count"] == 40 and set(tariff["alarms"]) == {a["alarm_id"] for a in alarms}
    assert tariff["signature"][0] == {"column": "tariff_id", "value": "T7"}
    assert {p["column"] for p in tariff["signature"]} == {"tariff_id", "rating_group", "service"}
    # 偏りの無い検査は、検査ごとに1つ。circle ごとに分けない。割合の分からない項目(channel)でも分けない
    other = next(i for i in by_title.values() if i["title"].startswith("Balance discontinuity"))
    assert other["alarm_count"] == 20 and other["signature"] == [] and "no common scope" in other["title"]


def test_recurrence_after_mitigation_is_a_new_incident(analytics, pg):
    """対処済みのインシデントには、後から鳴ったアラームを入れない。同じ場所でも、再発として別のインシデントにする。"""
    alarms, findings = tariff_case()
    send(analytics, pg, alarms, findings)
    (first,) = incidents(pg)
    with psycopg.connect(pg) as conn:
        conn.execute("UPDATE incident SET status = 'mitigated' WHERE incident_id = %s", (first["incident_id"],))
    dims = dict(service="data", rating_group="default", tariff_id="T7", ne_token="NE_1", circle="CIRCLE02",
                cell_cluster="C-1")
    again = [alarm("RATING_MISMATCH", dims, hour=2, over=7.5) for _ in range(3)]
    send(analytics, pg, again)
    old, new = incidents(pg)
    assert old["incident_id"] == first["incident_id"] and old["status"] == "mitigated"
    assert old["alarms"] == first["alarms"]                                   # 対処済みの中身は変わらない
    assert new["status"] == "open" and set(new["alarms"]) == {a["alarm_id"] for a in again}
    assert new["signature"] == old["signature"]                               # 同じ場所の再発


def test_two_elements_are_two_places(analytics, pg):
    """同じ検査が2台の装置で鳴る。circle もタリフもばらばら → 装置ごとに1つ。"""
    alarms = [alarm("DUPLICATE_CHARGE", dict(service=("data", "voice")[i % 2], tariff_id=f"T{i % 10}",
                                             ne_token=("NE_4", "NE_8")[i % 3 == 0], circle=f"CIRCLE0{i % 5 + 1}"))
              for i in range(60)]
    send(analytics, pg, alarms)
    found = incidents(pg)
    assert sorted(i["signature"][0]["value"] for i in found) == ["NE_4", "NE_8"]
    assert all(i["signature"] == [{"column": "ne_token", "value": i["signature"][0]["value"]}] for i in found)
    assert sum(i["alarm_count"] for i in found) == 60


def test_incident_follows_its_open_alarms(analytics, pg):
    """数えるのは開いているアラームだけ。全部消えたら cleared。戻ってきたら同じ ID で open に戻る。"""
    alarms, findings = tariff_case()
    (incident_id,) = send(analytics, pg, alarms, findings)
    (inc,) = incidents(pg)
    assert inc["alarm_count"] == 12 and inc["impact"]["findings"] == 60

    def restate(subset, status, minutes):
        out = []
        for a in subset:
            at = (datetime.fromisoformat(a["updated_at"]) + timedelta(minutes=minutes)).isoformat()
            out.append({**a, "status": status, "updated_at": at, "count": 0 if status == "cleared" else a["count"]})
        return out

    # 8 件が取り下げられる: 件数・題・影響は、残った 4 件から
    send(analytics, pg, restate(alarms[4:], "cleared", 1))
    (inc,) = incidents(pg)
    assert (inc["incident_id"], inc["status"], inc["alarm_count"]) == (incident_id, "open", 4)
    assert inc["alarm_count"] == 4 and not inc["title"].startswith("Cleared") and inc["impact"]["findings"] == 20
    assert len(inc["alarms"]) == 12                                              # 消えたアラームも履歴として残る

    # 残りも取り下げられる: 開いている一覧から外れる(行は残る)
    touched = send(analytics, pg, restate(alarms[:4], "cleared", 2))
    (inc,) = incidents(pg)
    assert touched == [incident_id] and (inc["status"], inc["alarm_count"]) == ("cleared", 0)
    # いまの題・影響・原因は、消えたアラームをいまのことのように見せない。消える前の姿は last_open に残る
    assert inc["signature"][0] == {"column": "tariff_id", "value": "T7"}
    assert inc["title"].startswith("Cleared")
    assert inc["impact"]["findings"] == 0 and inc["impact"]["amount_over"] == 0 and inc["causes"] == []
    last = inc["last_open"]
    assert not last["title"].startswith("Cleared") and last["alarm_count"] == 4 and last["impact"]["findings"] == 20
    assert last["causes"][0]["cause"] == "tariff"
    assert on_alarms_changed(analytics, pg, now=WALL) == []                      # もう一度まとめても変わらない

    # 同じアラームがまた開く: 同じ ID で open に戻る
    send(analytics, pg, restate(alarms[:6], "open", 3))
    (inc,) = incidents(pg)
    assert (inc["incident_id"], inc["status"], inc["alarm_count"]) == (incident_id, "open", 6)
    assert inc["alarm_count"] == 6 and inc["impact"]["findings"] == 30 and inc["causes"]
    evidence = inc["causes"][0]["evidence"][0]                                  # 根拠: 本当の件数と、見本の ID(5件まで)
    assert evidence["alarm_count"] == 6 and len(evidence["alarm_ids"]) == 5

    # 分析担当が確認済みのものは、アラームが全部消えても状態を変えない(件数だけ 0)
    with psycopg.connect(pg) as conn:
        conn.execute("UPDATE incident SET status = 'confirmed' WHERE incident_id = %s", (incident_id,))
    send(analytics, pg, restate(alarms[:6], "cleared", 4))
    (inc,) = incidents(pg)
    assert (inc["status"], inc["alarm_count"]) == ("confirmed", 0)


def test_analyst_feedback_moves_the_order_for_similar_signatures(analytics, pg):
    dims = dict(tariff_id="T7", ne_token="NE_3", service="data")
    alarms = [alarm("RATING_MISMATCH", dims, hour=h % 2) for h in range(8)] + [alarm("DUPLICATE_CHARGE", dims)]
    send(analytics, pg, alarms)
    (inc,) = incidents(pg)
    before = {c["cause"]: c for c in inc["causes"]}
    assert inc["causes"][0]["cause"] == "tariff" and inc["causes"][1]["cause"] == "mediation"

    with psycopg.connect(pg) as conn:      # 似た共通点(同じカラムの組)の過去2件は、どちらも mediation と確認された
        for i in range(2):
            conn.execute("INSERT INTO cause_feedback (incident_id, signature, proposed_top, confirmed, by_user) "
                         "VALUES (%s, %s, 'tariff', 'mediation', 'analyst1')",
                         (f"INC-OLD-{i}", Jsonb([{"column": p["column"], "value": "other"} for p in inc["signature"]])))
        conn.execute("UPDATE alarm SET updated_at = updated_at")       # アラームは変えない
    apply_batch([Message("ra.alarm", alarm("DUPLICATE_CHARGE", dims, hour=1))], analytics, pg)
    on_alarms_changed(analytics, pg, now=WALL)
    (inc,) = incidents(pg)
    after = {c["cause"]: c for c in inc["causes"]}
    assert inc["causes"][0]["cause"] == "mediation"
    assert "feedback" in kinds(after["mediation"]) and "feedback" not in kinds(after["tariff"])
    assert after["tariff"]["evidence_score"] > after["mediation"]["evidence_score"]     # 根拠そのものの点は別に残す
    assert before["tariff"]["score"] > before["mediation"]["score"]


def test_closed_incidents_and_analyst_fields_are_left_alone(analytics, pg):
    alarms, findings = tariff_case()
    (incident_id,) = send(analytics, pg, alarms[:6], findings)
    with psycopg.connect(pg) as conn:
        conn.execute("UPDATE incident SET status = 'confirmed', confirmed_cause = 'tariff', confirmed_by = 'analyst1' "
                     "WHERE incident_id = %s", (incident_id,))
    send(analytics, pg, alarms[6:9])
    (inc,) = incidents(pg)
    assert (inc["status"], inc["confirmed_cause"], inc["alarm_count"]) == ("confirmed", "tariff", 9)
    with psycopg.connect(pg) as conn:
        conn.execute("UPDATE incident SET status = 'closed' WHERE incident_id = %s", (incident_id,))
    send(analytics, pg, alarms[9:])
    found = {i["incident_id"]: i for i in incidents(pg)}
    assert found[incident_id]["alarm_count"] == 9 and found[incident_id]["status"] == "closed"
    assert len(found) == 2 and sum(i["alarm_count"] for i in found.values()) == 12


def test_works_without_analytics_store(pg, analytics):
    """分析用のストアが無くても、アラームに載っている数で影響を出す(概数)。"""
    alarms, _ = tariff_case()
    apply_batch([Message("ra.alarm", a) for a in alarms], analytics, pg)
    on_alarms_changed(None, pg, now=WALL)
    (inc,) = incidents(pg)
    assert inc["impact"]["measured_from"] == "alarms" and inc["impact"]["amount_over"] == 90.0
    assert inc["causes"][0]["cause"] == "tariff"


def test_surprise_measure():
    import math
    assert log_binomial_tail(0, 5, 0.3) == 0.0
    assert math.exp(log_binomial_tail(2, 2, 0.5)) == pytest.approx(0.25)
    assert math.exp(log_binomial_tail(1, 3, 0.1)) == pytest.approx(1 - 0.9 ** 3)
    assert log_binomial_tail(200, 200, 0.1) < -400
    cells = [dict(service="data", ne_token="NE_1", count=400), dict(service="data", ne_token="NE_2", count=100),
             dict(service="voice", ne_token="NE_2", count=500)]
    background = Background(cells, [], columns=("service", "ne_token"))
    assert background.share(("service", "data")) == 0.5
    assert background.share(("ne_token", "NE_1"), [("service", "data")]) == 0.8     # 場所の中での割合
    assert background.share(("service", "never-seen")) == pytest.approx(0.001)      # 初めて見る値は1件分
    assert background.share(("channel", "wallet")) == 1.0                           # 割合の分からない項目は使わない
    # NE_1 なら必ず data。data を外しても場所は変わらない
    assert background.canonical([("service", "data"), ("ne_token", "NE_1")]) == [("ne_token", "NE_1")]
    assert background.within([("ne_token", "NE_1")], [("service", "data")])
    assert not background.within([("ne_token", "NE_2")], [("service", "data")])
    assert group_alarms([], background) == []


def test_settlement_line_and_its_records_count_the_money_once():
    """精算の行と、その行に入る記録1件ずつの finding は同じお金。行からは、記録で説明がつかない残りだけを足す。"""
    from racopilot.detector.impact import lines_of

    lines = [dict(ref_id="P1|2026-12-11|roaming|roam-data", partner_id="P1", service="roaming",
                  rating_group="roam-data", day="2026-12-11", delta=-1511.0,
                  detail='{"partner_count": "57", "our_count": "47"}'),
             dict(ref_id="P1|2026-12-11|roaming|roam-sms", partner_id="P1", service="roaming",
                  rating_group="roam-sms", day="2026-12-11", delta=-37.5, detail={"partner_count": 14, "our_count": 14}),
             dict(ref_id="P1|2026-12-12|roaming|roam-data", partner_id="P1", service="roaming",
                  rating_group="roam-data", day="2026-12-12", delta=-100.0, detail=None)]
    sums = [dict(partner_id="P1", service="roaming", rating_group="roam-data", day="2026-12-11",
                 amount_over=0.0, amount_under=1181.0, findings=47),
            dict(partner_id="P1", service="roaming", rating_group="roam-sms", day="2026-12-11",
                 amount_over=0.0, amount_under=40.0, findings=14)]          # 記録のほうが多くても、引くのは行の額まで
    out = lines_of(lines, sums)
    assert out["amount_under"] == 430.0 and out["amount_over"] == 0.0 and out["missing_records"] == 10
    assert [(x["explained_by_records"], x["unexplained"]) for x in out["lines"]] == [
        (1181.0, 330.0), (37.5, 0.0), (0.0, 100.0)]


def test_first_arrival_is_the_earliest_record_behind_the_findings(analytics, pg):
    alarms, findings = tariff_case()
    analytics.insert("usage", [dict(
        record_id=f["ref_id"], sub_token=f["sub_token"], imsi_token="IMSI_X", imei_token="IMEI_X", unit="KB",
        start_time=f["event_time"], quantity=1, cell_token="CELL_X", rated_amount=1.0, source_file="USG_x.csv",
        file_seq=1, line_no=i, arrived_at=H10 + timedelta(minutes=2, seconds=i), service="data", rating_group="default", tariff_id="T7", ne_token="NE_1",
        circle="CIRCLE01", cell_cluster="C-1", partner_id=None, format="csv") for i, f in enumerate(findings)])
    send(analytics, pg, alarms, findings)
    (inc,) = incidents(pg)
    assert inc["first_arrival_at"] == H10 + timedelta(minutes=2)                 # 最も早く届いた記録
    assert timedelta(0) < inc["opened_at"] - inc["first_arrival_at"] < timedelta(minutes=10)  # 検知までの時間



def test_bundle_lock_does_not_block_audit_writes(pg_dsn):
    """まとめ直しがロックを持っている間も、監査記録(ログインや承認が書く)は待たずに書ける。"""
    from racopilot import audit
    from racopilot.detector.bundling import BUNDLE_LOCK_KEY

    with psycopg.connect(pg_dsn) as holder, psycopg.connect(pg_dsn, row_factory=dict_row) as writer:
        holder.execute("SELECT pg_advisory_xact_lock(%s)", (BUNDLE_LOCK_KEY,))   # まとめ直しの途中
        writer.execute("SET lock_timeout = '2s'")
        seq = audit.write(writer, actor="u1", event="login", outcome="allowed")
        writer.commit()
        assert seq > 0
        holder.rollback()


def test_incidents_become_searchable_past_incidents(analytics, pg):
    """課題文: 過去のインシデントを、語と意味で、プラン・地域・日付で絞って探せる。検知がまとめ直すたびに文書を書き直す。"""
    from racopilot.search import HybridSearch, HashingEmbedder, VectorIndex, open_qdrant

    alarms, findings = tariff_case()
    (incident_id,) = send(analytics, pg, alarms, findings)
    search = HybridSearch(pg, VectorIndex(open_qdrant("local:///:memory:"), HashingEmbedder()))

    def found(query, **filters):
        return [r for r in search.search(query, kinds=["incident"], **filters)["results"]
                if r["doc_id"] == f"incident:{incident_id}"]

    (hit,) = found("tariff T7 over-charged")
    assert hit["kind"] == "incident" and hit["plan"] == "T7" and not hit["restricted"]
    assert "Cause 1: tariff" in hit["body"] and "Impact:" in hit["body"]
    assert hit["source_ref"] == f"incident {incident_id}"
    assert found("tariff T7", plan="T7") and not found("tariff T7", plan="T1")       # プランで絞れる
    assert not found("tariff T7", date_to=WALL.date() - timedelta(days=30))          # 日付で絞れる

    # 原因の確定(分析担当)は、確定した原因として文書に残る
    with psycopg.connect(pg) as conn:
        conn.execute("UPDATE incident SET confirmed_cause = 'tariff' WHERE incident_id = %s", (incident_id,))
        from racopilot.search import incidents as incident_docs
        incident_docs.sync(conn, [incident_id])
    assert "Confirmed cause: tariff" in found("tariff T7")[0]["body"]

    # アラームが全部消えても、過去のインシデントとして、消える前の姿(原因と影響)で引ける
    gone = [{**a, "status": "cleared", "count": 0,
             "updated_at": (datetime.fromisoformat(a["updated_at"]) + timedelta(minutes=1)).isoformat()} for a in alarms]
    send(analytics, pg, gone)
    (hit,) = found("tariff T7 over-charged")
    assert "(cleared)" in hit["body"] and "Cause 1: tariff" in hit["body"]

    # 平文の識別子は入らない(中身は検知のマスク済みの値だけ)
    from racopilot.copilot.guard import passes
    assert passes(hit["title"]) and passes(hit["body"])


def test_analyst_can_confirm_while_bundling_is_computing_and_is_not_overwritten(analytics, pg):
    """まとめ直しが ClickHouse に問い合わせている間は、インシデントの行をロックしない(確定が待たされない)。
    その間に人が状態を変えたら、計算をやり直し、人の変更を上書きしない。"""
    alarms, findings = tariff_case()
    (incident_id,) = send(analytics, pg, alarms[:6], findings)
    apply_batch([Message("ra.alarm", a) for a in alarms[6:9]], analytics, pg)

    class ConfirmWhileComputing:
        """1回目の計算の途中で、分析担当が別の接続から確定する(ロックを持っていれば、ここで待たされて試験が止まる)。"""
        def __init__(self, inner):
            self.inner, self.done = inner, False

        def first_arrival(self, scopes):
            if not self.done:
                self.done = True
                with psycopg.connect(pg, options="-c lock_timeout=2000") as conn:
                    conn.execute("UPDATE incident SET status = 'confirmed', confirmed_cause = 'tariff', "
                                 "confirmed_by = 'analyst1' WHERE incident_id = %s", (incident_id,))
            return self.inner.first_arrival(scopes)

        def __getattr__(self, name):
            return getattr(self.inner, name)

    store = ConfirmWhileComputing(analytics)
    on_alarms_changed(store, pg, now=WALL)
    assert store.done
    (inc,) = incidents(pg)
    assert (inc["status"], inc["confirmed_cause"], inc["alarm_count"]) == ("confirmed", "tariff", 9)


def test_unchanged_incidents_are_not_recomputed_when_a_cache_is_kept(analytics, pg):
    """incident-builder が覚えている前回の計算を使い、アラームが変わっていないインシデントは ClickHouse に問い合わせない。
    アラームが変われば計算し直す。"""
    alarms, findings = tariff_case()

    class Counting:
        def __init__(self, inner):
            self.inner, self.calls = inner, 0

        def first_arrival(self, scopes):
            self.calls += 1
            return self.inner.first_arrival(scopes)

        def __getattr__(self, name):
            return getattr(self.inner, name)

    cache: dict = {}
    store = Counting(analytics)
    apply_batch([Message("ra.alarm", a) for a in alarms[:6]] + [Message("ra.finding", f) for f in findings], analytics, pg)
    on_alarms_changed(store, pg, now=WALL, cache=cache)
    assert store.calls == 1
    on_alarms_changed(store, pg, now=WALL, cache=cache)
    assert store.calls == 1                                   # 何も変わっていない: 計算し直さない
    apply_batch([Message("ra.alarm", a) for a in alarms[6:9]], analytics, pg)
    on_alarms_changed(store, pg, now=WALL, cache=cache)
    assert store.calls == 2                                   # アラームが増えた: 計算し直す
    (inc,) = incidents(pg)
    assert inc["alarm_count"] == 9


def test_alarm_count_is_written_at_once_and_impact_waits_when_the_refresh_budget_is_used(analytics, pg, monkeypatch):
    """計算し直す時間の上限を使い切ったら、アラームの数は今の回に書き、影響は次の回に回す(5 分以内に出すため)。"""
    from racopilot.detector import bundling

    alarms, findings = tariff_case()
    cache: dict = {}
    apply_batch([Message("ra.alarm", a) for a in alarms[:6]] + [Message("ra.finding", f) for f in findings], analytics, pg)
    on_alarms_changed(analytics, pg, now=WALL, cache=cache)
    first = incidents(pg)[0]["impact"]
    monkeypatch.setattr(bundling, "REFRESH_BUDGET_S", -1.0)
    apply_batch([Message("ra.alarm", a) for a in alarms[6:9]], analytics, pg)
    on_alarms_changed(analytics, pg, now=WALL, cache=cache)
    (inc,) = incidents(pg)
    assert inc["alarm_count"] == 9 and inc["impact"] == first           # 数は今、影響は前の計算のまま
    monkeypatch.setattr(bundling, "REFRESH_BUDGET_S", 40.0)
    on_alarms_changed(analytics, pg, now=WALL, cache=cache)
    assert incidents(pg)[0]["alarm_count"] == 9                          # 次の回で計算し直す(落ちずに通る)
