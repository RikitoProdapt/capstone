"""程度側の試験: 順位表、場所の特定、VOLUME_SHIFT アラーム。置き場は実物(DuckDB と pgserver)。

作り物のデータ: 装置 NE_B の data の記録が 9 割届かない。タリフと cell_cluster には均等に効いている。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from psycopg.rows import dict_row

import data_synth as synth
from racopilot.detector import on_usage_arrived
from racopilot.detector.ranking import Slicer, locate

T = synth.T
WALL = datetime(2026, 12, 10, 12, 5, tzinfo=timezone.utc)


def alarms(pg_dsn):
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        return {a["degree"]["measure"]: a for a in conn.execute("SELECT * FROM alarm WHERE side = 'degree'")}


def ranking(pg_dsn, measure, column):
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        return {r["value"]: r for r in conn.execute(
            "SELECT * FROM ranking_entry WHERE measure = %s AND column_name = %s", (measure, column))}


@pytest.fixture
def loaded(analytics):
    analytics.insert("usage", synth.history())
    return analytics


def test_normal_traffic_locates_nothing(loaded, pg_dsn):
    loaded.insert("usage", synth.window(T, 1.0, "now"))
    result = on_usage_arrived(loaded, pg_dsn, now=WALL)
    assert result["history_days"] == 6 and result["located"] == [] and result["incidents"] == []
    assert alarms(pg_dsn) == {}
    rows = ranking(pg_dsn, "count", "ne_token")
    assert set(rows) == set(synth.NES) and not any(r["out_of_range"] for r in rows.values())
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM ranking_entry").fetchone()[0] == result["ranking"] > 0
        assert conn.execute("SELECT last_event_time FROM pipeline_progress WHERE component = 'detector'").fetchone()


def test_locates_element_and_service_but_not_tariff(loaded, pg_dsn):
    loaded.insert("usage", synth.window(T, 1.0, "now", keep=synth.lose_data_on("NE_B")))
    result = on_usage_arrived(loaded, pg_dsn, now=WALL)

    # 順位表: 差の大きい順に並べられる。線は引かず、全部の値が載る
    ne = ranking(pg_dsn, "count", "ne_token")
    assert ne["NE_B"]["now"] == 540 and ne["NE_B"]["usual_median"] == 1080 and ne["NE_B"]["out_of_range"]
    assert ne["NE_B"]["diff"] == -540 and ne["NE_B"]["share"] == pytest.approx(1.0, abs=0.02)
    assert not ne["NE_A"]["out_of_range"] and abs(ne["NE_A"]["share"]) < 0.02
    tariffs = ranking(pg_dsn, "count", "tariff_id")
    assert {round(r["share"], 2) for r in tariffs.values()} == {0.33}          # タリフには均等に効いている
    assert ranking(pg_dsn, "lag", "ne_token")["NE_B"]["now"] == 30

    # 場所の特定: 装置とサービスまで。タリフと cell_cluster には絞らない
    found = alarms(pg_dsn)
    assert set(found) == {"count", "quantity", "amount"}                       # 遅れは変わっていない
    for measure in ("count", "quantity"):
        a = found[measure]
        assert a["dims"] == {"ne_token": "NE_B", "service": "data"}
        assert a["degree"]["path"] == [{"column": "ne_token", "value": "NE_B"}, {"column": "service", "value": "data"}]
    # 金額のずれは、課金のある rating group(default)の中だけにある。zr-social は元から 0 円
    assert found["amount"]["dims"] == {"ne_token": "NE_B", "rating_group": "default"}
    for a in found.values():
        assert "tariff_id" not in a["dims"] and "cell_cluster" not in a["dims"] and "circle" not in a["dims"]

    count = found["count"]
    assert (count["side"], count["control"], count["status"]) == ("degree", "VOLUME_SHIFT", "open")
    d = count["degree"]
    assert d["now"] == 60 and d["usual_median"] == 600 and d["usual_min"] < 600 < d["usual_max"]
    assert d["observations"] == 1 and d["direction"] == "drop" and d["share"] == pytest.approx(1.0, abs=0.02)
    assert count["bucket_start"] == datetime(2026, 12, 10, 11, 0, tzinfo=timezone.utc)
    assert count["first_detected_at"] == WALL and count["count"] == 540
    assert float(count["amount_under"]) == pytest.approx(162.0)                # 0.50 × 360件 × 0.9

    # 3つのアラームは同じ場所なので、最初の評価から1つのインシデントになる
    assert len(result["incidents"]) == 1 and {a["incident_id"] for a in found.values()} == set(result["incidents"])
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        incident = conn.execute("SELECT * FROM incident").fetchone()
    assert incident["signature"][0] == {"column": "ne_token", "value": "NE_B"}
    assert incident["opened_at"] == WALL and incident["alarm_count"] == 3
    assert incident["causes"][0]["cause"] == "mediation"
    assert {e["kind"] for e in incident["causes"][0]["evidence"]} >= {"one_element", "volume_shift_on_element"}
    impact = incident["impact"]
    assert impact["estimated"] is True and impact["estimate"]["missing_records"] == 540
    assert impact["amount_under"] == pytest.approx(162.0) and impact["measured"]["findings"] == 0


def test_every_first_cut_ends_at_the_same_place(loaded):
    """切るカラムの順番を変えても、同じ場所は同じ言い方になる。"""
    loaded.insert("usage", synth.window(T, 1.0, "now", keep=synth.lose_data_on("NE_B")))
    slicer = Slicer(loaded, loaded.latest_usage_time())
    expected = [(("ne_token", "NE_B"), ("service", "data"))]
    orders = [("format", "circle", "service", "ne_token", "tariff_id", "cell_cluster", "rating_group", "partner_id"),
              ("circle", "service", "ne_token", "tariff_id", "cell_cluster"),
              ("service", "format", "circle", "ne_token", "tariff_id"),
              ("tariff_id", "cell_cluster", "ne_token", "service")]
    for columns in orders:
        assert locate("count", slicer, columns) == expected
    # 装置のカラムを使えないときは、使えるカラムで言えるところまで
    assert locate("count", slicer, ("service", "tariff_id")) == [(("service", "data"),)]


def test_observations_grow_then_clear(loaded, pg_dsn):
    lose = synth.lose_data_on("NE_B")
    loaded.insert("usage", synth.window(T, 1.0, "now", keep=lose))
    on_usage_arrived(loaded, pg_dsn, now=WALL)
    first = alarms(pg_dsn)["count"]

    # 新しい記録が無いままもう一度評価しても、observations は増えない
    again = on_usage_arrived(loaded, pg_dsn, now=WALL + timedelta(minutes=1))
    assert alarms(pg_dsn)["count"]["degree"]["observations"] == 1 and again["changed"] is False

    # 10分ぶんの記録が届く(障害は続いている)。過去の日にも同じ10分がある
    step = T + timedelta(minutes=10)
    for days_ago, factor in zip(range(6, 0, -1), synth.FACTORS):
        loaded.insert("usage", synth.window(step - timedelta(days=days_ago), factor, f"e{days_ago}", minutes=10))
    loaded.insert("usage", synth.window(step, 1.0, "now2", keep=lose, minutes=10))
    on_usage_arrived(loaded, pg_dsn, now=WALL + timedelta(minutes=10))
    second = alarms(pg_dsn)["count"]
    assert second["alarm_id"] == first["alarm_id"] and second["incident_id"] == first["incident_id"]
    assert second["degree"]["observations"] == 2 and second["status"] == "open"
    assert second["dims"] == {"ne_token": "NE_B", "service": "data"}
    assert second["count"] == pytest.approx(540 + 540 / 6, abs=3)              # 進んだ10分ぶんだけ積む
    assert second["first_detected_at"] == WALL and second["updated_at"] == WALL + timedelta(minutes=10)

    # 1時間後、記録が元どおり届く → 特定されなくなり、アラームは cleared
    later = step + timedelta(hours=1)
    for days_ago, factor in zip(range(6, 0, -1), synth.FACTORS):
        loaded.insert("usage", synth.window(later - timedelta(days=days_ago), factor, f"l{days_ago}"))
    loaded.insert("usage", synth.window(later, 1.0, "now3"))
    result = on_usage_arrived(loaded, pg_dsn, now=WALL + timedelta(minutes=70))
    assert result["located"] == []
    cleared = alarms(pg_dsn)
    assert {a["status"] for a in cleared.values()} == {"cleared"}
    assert cleared["count"]["incident_id"] == first["incident_id"]             # インシデントには残る


def test_needs_two_days_of_history(analytics, pg_dsn):
    """過去が1日分しか無いうちは範囲が作れないので、順位表だけ出してアラームは出さない。"""
    analytics.insert("usage", synth.window(T - timedelta(days=1, hours=3), 1.0, "warm")[:1])
    analytics.insert("usage", synth.window(T - timedelta(days=1), 1.0, "d1"))
    analytics.insert("usage", synth.window(T, 1.0, "now", keep=synth.lose_data_on("NE_B")))
    result = on_usage_arrived(analytics, pg_dsn, now=WALL)
    assert result["history_days"] == 1 and result["ranking"] > 0 and alarms(pg_dsn) == {}
    assert ranking(pg_dsn, "count", "ne_token")["NE_B"]["out_of_range"] is True


def test_no_usage_is_a_no_op(analytics, pg_dsn):
    assert on_usage_arrived(analytics, pg_dsn)["window_end"] is None


# --- 全体の合計で門前払いにしない ---

def degree_alarms(pg_dsn):
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        return conn.execute("SELECT * FROM alarm WHERE side = 'degree' ORDER BY alarm_id").fetchall()


def test_hidden_slice_is_located_while_total_stays_in_range(analytics, pg_dsn):
    """全体はふだんの範囲の中(−1% ほど)。小さな装置 NE_S の data だけが 9 割減っている。"""
    analytics.insert("usage", synth.history(extra=synth.SMALL))
    analytics.insert("usage", synth.window(T, 1.0, "now", keep=synth.lose_data_on("NE_S"), extra=synth.SMALL))
    slicer = Slicer(analytics, analytics.latest_usage_time())
    total = slicer.total(())["count"]
    assert min(total.history) < total.now < max(total.history)                  # 全体は範囲の中
    assert total.now / (sum(total.history) / len(total.history)) > 0.98
    expected = [(("ne_token", "NE_S"), ("service", "data"))]
    assert locate("count", slicer) == expected and locate("quantity", slicer) == expected

    on_usage_arrived(analytics, pg_dsn, now=WALL)
    found = degree_alarms(pg_dsn)
    by_measure = {a["degree"]["measure"]: a for a in found}
    assert len(found) == 3 and set(by_measure) == {"count", "quantity", "amount"}   # 測りものごとに1つだけ
    assert by_measure["count"]["dims"] == {"ne_token": "NE_S", "service": "data"}
    assert by_measure["quantity"]["dims"] == {"ne_token": "NE_S", "service": "data"}
    assert by_measure["amount"]["dims"] == {"ne_token": "NE_S", "rating_group": "default"}
    assert len({a["incident_id"] for a in found}) == 1


def test_even_fluctuation_adds_no_spurious_column(loaded, pg_dsn):
    """全体が均等に動いたときは、どのカラムにも絞らない。"""
    # ふだんの範囲の中の小さな揺れ(−1.5%): 何も出さない
    loaded.insert("usage", synth.window(T, 0.985, "now"))
    assert on_usage_arrived(loaded, pg_dsn, now=WALL)["located"] == [] and degree_alarms(pg_dsn) == []


def test_even_shift_outside_range_is_one_alarm_for_the_whole(loaded, pg_dsn):
    # 範囲の外まで均等に減る(−10%): どの値も自分の範囲の外に出るが、場所は「全体」の1つだけ
    loaded.insert("usage", synth.window(T, 0.9, "now"))
    on_usage_arrived(loaded, pg_dsn, now=WALL)
    found = degree_alarms(pg_dsn)
    assert {a["degree"]["measure"] for a in found} == {"count", "quantity", "amount"} and len(found) == 3
    assert all(a["dims"] == {} and a["degree"]["path"] == [] for a in found)
    assert len({a["incident_id"] for a in found}) == 1


def test_two_independent_anomalies_give_two_alarms(loaded, pg_dsn):
    """装置 NE_B の data が 9 割減り、同じ時間帯にタリフ T2 の音声の金額が3倍になる。"""
    rows = synth.window(T, 1.0, "now", keep=synth.lose_data_on("NE_B"))
    for r in rows:
        if r["tariff_id"] == "T2" and r["service"] == "voice":
            r["rated_amount"] *= 3
    loaded.insert("usage", rows)
    slicer = Slicer(loaded, loaded.latest_usage_time())
    assert locate("amount", slicer) == [(("ne_token", "NE_B"), ("rating_group", "default")),
                                        (("service", "voice"), ("tariff_id", "T2"))]
    assert locate("count", slicer) == [(("ne_token", "NE_B"), ("service", "data"))]

    on_usage_arrived(loaded, pg_dsn, now=WALL)
    amount = [a for a in degree_alarms(pg_dsn) if a["degree"]["measure"] == "amount"]
    assert len(amount) == 2
    by_direction = {a["degree"]["direction"]: a for a in amount}
    assert by_direction["drop"]["dims"] == {"ne_token": "NE_B", "rating_group": "default"}
    assert by_direction["rise"]["dims"] == {"service": "voice", "tariff_id": "T2"}
    assert float(by_direction["rise"]["amount_under"]) == 0                     # 増えた側に取り漏れの見積もりは付けない
    # 場所が違うので、2つのインシデントに分かれる
    assert by_direction["drop"]["incident_id"] != by_direction["rise"]["incident_id"]
