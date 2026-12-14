"""分析用の置き場(DuckDB の実物)の試験。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from racopilot.analytics import Scope

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def usage(i: int, start: datetime, **kw):
    row = dict(record_id=f"R{i}", sub_token=f"98XX-CIRCLE07-SUB_{i % 5:012d}", imsi_token="IMSI_X", imei_token="IMEI_X",
               circle="CIRCLE07", service="data", rating_group="default", unit="KB",
               start_time=start.isoformat().replace("+00:00", "Z"), quantity=100, cell_token="CELL_A",
               cell_cluster="C-118", tariff_id="PP199", rated_amount=1.5, partner_id=None, ne_token="NE_A",
               source_file="USG_a_20261210_000001.csv", file_seq=1, line_no=i, format="csv",
               arrived_at=(start + timedelta(seconds=30)).isoformat())
    row.update(kw)
    return row


def test_insert_dedupes(analytics):
    rows = [usage(i, T0 - timedelta(minutes=i)) for i in range(10)]
    assert analytics.insert("usage", rows + rows[:3]) == 10
    assert analytics.insert("usage", rows) == 0
    assert analytics.count("usage") == 10
    assert analytics.latest_usage_time() == T0


def test_slice_values_uses_same_time_of_day_of_previous_days(analytics):
    rows, n = [], 0
    # 3日前から昨日まで: 同じ時刻帯に 4, 6, 8 件。別の時刻帯の記録は数えない。
    for days_ago, count in ((3, 4), (2, 6), (1, 8), (0, 5)):
        for j in range(count):
            n += 1
            rows.append(usage(n, T0 - timedelta(days=days_ago, minutes=1 + j),
                              service="voice" if j % 2 else "data"))
        n += 1
        rows.append(usage(n, T0 - timedelta(days=days_ago, hours=5)))     # 窓の外
    n += 1
    rows.append(usage(n, T0))                                              # 窓の端(T ちょうど)は入る
    n += 1
    rows.append(usage(n, T0 - timedelta(hours=1)))                         # T-1時間ちょうどは入らない
    analytics.insert("usage", rows)

    total = analytics.slice_total("count", T0, 1.0)
    assert total.now == 6 and total.history == (4.0, 6.0, 8.0)
    by = {v.value: v for v in analytics.slice_values("count", "service", T0, 1.0)}
    assert by["data"].now == 4 and by["data"].history == (2.0, 3.0, 4.0)
    assert by["voice"].now == 2 and by["voice"].history == (2.0, 3.0, 4.0)
    assert analytics.slice_total("quantity", T0, 1.0).now == 600
    assert analytics.slice_total("amount", T0, 1.0).now == 9.0
    assert analytics.slice_total("lag", T0, 1.0).now == 30
    inside = analytics.slice_values("count", "tariff_id", T0, 1.0, path=[("service", "voice")])
    assert [(v.value, v.now) for v in inside] == [("PP199", 2.0)]
    nulls = {v.value: v.now for v in analytics.slice_values("count", "partner_id", T0, 1.0)}
    assert nulls == {"": 6.0}                                              # null は空文字の値として切る


def test_impact_and_subscriber_views(analytics):
    def finding(i, sub, delta, control="RATING_MISMATCH", tariff="PP199", minutes=0, circle="CIRCLE07"):
        return dict(finding_id=f"F{i}", control=control, ref_type="usage", ref_id=f"R{i}", sub_token=sub,
                    dims=dict(service="data", rating_group="default", tariff_id=tariff, ne_token="NE_A",
                              circle=circle, cell_cluster="C-118", partner_id=None, source_file="f.csv"),
                    event_time=T0 + timedelta(minutes=minutes), expected=1.0, actual=1.0 + delta, delta=delta,
                    detail={"why": "x"}, detected_at=T0 + timedelta(minutes=minutes + 1))

    analytics.insert("finding", [
        finding(1, "S1", 2.50), finding(2, "S1", 1.25), finding(3, "S2", -4.00, circle="CIRCLE11"),
        finding(4, "S3", 9.99, tariff="OTHER"), finding(5, "S4", 5.00, minutes=90),
        finding(6, "S5", 7.00, control="DUPLICATE_CHARGE"),
    ])
    scope = Scope(("RATING_MISMATCH",), {"tariff_id": "PP199"}, T0, T0 + timedelta(minutes=59, seconds=59))
    impact = analytics.impact([scope, scope])                 # 同じ範囲を2回渡しても二重に数えない
    assert impact["subscribers"] == 2 and impact["findings"] == 3
    assert impact["amount_over"] == 3.75 and impact["amount_under"] == 4.00
    assert {c["circle"]: c["subscribers"] for c in impact["by_circle"]} == {"CIRCLE07": 1, "CIRCLE11": 1}
    subs = analytics.affected_subscribers([scope])
    assert [s["sub_token"] for s in subs] == ["S1", "S2"] and subs[0]["amount_over"] == 3.75
    assert analytics.impact([])["subscribers"] == 0

    got = analytics.findings_for_subscriber("S1", T0, T0 + timedelta(hours=1))
    assert len(got) == 2 and got[0]["dims"]["tariff_id"] == "PP199" and got[0]["event_time"].tzinfo is not None

    analytics.insert("usage", [usage(1, T0), usage(2, T0 + timedelta(minutes=5), service="voice")])
    analytics.insert("recharge", [dict(recharge_id="RC1", sub_token="98XX-CIRCLE07-SUB_000000000001", circle="CIRCLE07",
                                       channel="wallet", amount=100, balance_before=5, balance_after=105,
                                       ts=T0.isoformat(), arrived_at=T0.isoformat())])
    sub = "98XX-CIRCLE07-SUB_000000000001"
    assert len(analytics.usage_for_subscriber(sub, T0, T0 + timedelta(hours=1))) == 1
    assert analytics.recharges_for_subscriber(sub, T0, T0 + timedelta(hours=1))[0]["amount"] == 100.0
    assert analytics.subscriber_circle(sub) == "CIRCLE07"
    assert analytics.subscriber_circle("nobody") is None
    summary = analytics.usage_summary(T0, T0 + timedelta(hours=1), ["service"])
    assert [(r["service"], r["count"]) for r in summary] == [("data", 1), ("voice", 1)]


def test_open_store_file(tmp_path):
    from racopilot.analytics import open_store

    path = (tmp_path / "x" / "ra.duckdb").as_posix()
    store = open_store(f"duckdb:///{path}")
    store.ensure_schema()
    store.ensure_schema()
    assert store.insert("usage", [usage(1, T0)]) == 1
    store.close()
    store = open_store(f"duckdb:///{path}")
    assert store.count("usage") == 1
    store.close()


# --- finding は同じ finding_id の後の値が勝つ。解消済みは数えない ---

def _finding(fid, sub, status, delta, detected_minutes, control="UNRATED_USAGE"):
    return dict(finding_id=fid, control=control, ref_type="usage", ref_id=f"R-{fid}", sub_token=sub,
                dims=dict(service="data", rating_group="default", tariff_id="PP199", ne_token="NE_A",
                          circle="CIRCLE07", cell_cluster="C-118", partner_id=None, source_file="f.csv"),
                event_time=T0, expected="1.00", actual="1.00", delta=delta,
                detail={"status": status, "reason": "x"}, detected_at=T0 + timedelta(minutes=detected_minutes))


def test_findings_are_latest_wins_and_resolved_ones_do_not_count(analytics):
    scope = Scope(("UNRATED_USAGE",), {"tariff_id": "PP199"}, T0, T0 + timedelta(minutes=59))
    hour = (T0, T0 + timedelta(hours=1))
    opened = [_finding("F1", "S1", "open", -2.0, 1), _finding("F2", "S2", "open", -3.0, 1)]
    revised = _finding("F1", "S1", "revised", -5.0, 2)
    resolved = _finding("F1", "S1", "resolved", None, 3)

    assert analytics.insert("finding", opened) == 2
    assert analytics.impact([scope])["amount_under"] == 5.0 and analytics.impact([scope])["subscribers"] == 2

    assert analytics.insert("finding", [revised]) == 1                      # 金額が変わる
    assert analytics.count("finding") == 2
    assert analytics.impact([scope])["amount_under"] == 8.0
    got = analytics.findings_for_subscriber("S1", *hour)
    assert len(got) == 1 and got[0]["delta"] == -5.0 and got[0]["detail"]["status"] == "revised"
    assert got[0]["status"] == "revised"

    assert analytics.insert("finding", [resolved]) == 1                     # 解消
    assert analytics.count("finding") == 2                                   # 行は残る(履歴として)
    impact = analytics.impact([scope])
    assert (impact["subscribers"], impact["findings"], impact["amount_under"]) == (1, 1, 3.0)
    assert [s["sub_token"] for s in analytics.affected_subscribers([scope])] == ["S2"]
    assert analytics.findings_for_subscriber("S1", *hour) == []

    # 再送: 古い値が後から届いても、戻らない
    assert analytics.insert("finding", opened + [revised, resolved]) == 0
    assert analytics.insert("finding", [revised]) == 0
    assert analytics.impact([scope])["amount_under"] == 3.0 and analytics.count("finding") == 2

    # 1つの束の中に open → revised → resolved が順に入っていても、順不同でも、最後の状態になる
    for order in ([0, 1, 2], [2, 0, 1]):
        seq = [_finding(f"G{order[0]}", "S3", "open", -1.0, 1), _finding(f"G{order[0]}", "S3", "revised", -4.0, 2),
               _finding(f"G{order[0]}", "S3", "resolved", None, 3)]
        assert analytics.insert("finding", [seq[i] for i in order]) == 1
    assert analytics.findings_for_subscriber("S3", *hour) == []
    assert analytics.impact([scope])["amount_under"] == 3.0
