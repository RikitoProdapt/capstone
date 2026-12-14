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
    # share は、同じカラムの中での差の絶対値の割合。どのカラムでも 0〜1 で、足すと 1(増減が打ち消し合っても超えない)
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        sums = conn.execute("SELECT measure, column_name, sum(share) AS total, min(share) AS low, max(share) AS high, "
                            "sum(abs(diff)) AS moved FROM ranking_entry GROUP BY 1, 2").fetchall()
    assert sums and all(0 <= r["low"] and r["high"] <= 1 for r in sums)
    assert all(r["total"] == pytest.approx(1.0) for r in sums if r["moved"] and r["measure"] != "lag")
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
    # いまの時間帯は 11:59 台で終わる。11時台の区切りに入っている分(ほぼ全部)だけを見積もりに載せる
    assert count["first_detected_at"] == WALL and count["count"] == pytest.approx(540, abs=6)
    assert float(count["amount_under"]) == pytest.approx(162.0, abs=2)         # 0.50 × 360件 × 0.9

    # 3つのアラームは同じ場所なので、最初の評価から1つのインシデントになる
    assert len(result["incidents"]) == 1 and {a["incident_id"] for a in found.values()} == set(result["incidents"])
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        incident = conn.execute("SELECT * FROM incident").fetchone()
    assert incident["signature"][0] == {"column": "ne_token", "value": "NE_B"}
    assert incident["opened_at"] == WALL and incident["alarm_count"] == 3
    assert incident["causes"][0]["cause"] == "mediation"
    assert {e["kind"] for e in incident["causes"][0]["evidence"]} >= {"one_element", "volume_shift_on_element"}
    impact = incident["impact"]
    assert impact["estimated"] is True and impact["estimate"]["missing_records"] == pytest.approx(540, abs=6)
    assert impact["amount_under"] == pytest.approx(162.0, abs=2) and impact["measured"]["findings"] == 0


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


def by_bucket(pg_dsn, measure="count"):
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        return {a["bucket_start"].hour: a for a in conn.execute(
            "SELECT * FROM alarm WHERE side = 'degree' AND degree->>'measure' = %s", (measure,))}


def test_one_alarm_per_hour_then_late_records_take_it_back(loaded, pg_dsn):
    lose = synth.lose_data_on("NE_B")
    loaded.insert("usage", synth.window(T, 1.0, "now", keep=lose))
    on_usage_arrived(loaded, pg_dsn, now=WALL)
    first = alarms(pg_dsn)["count"]

    # 新しい記録が無いままもう一度評価しても、何も変わらない
    again = on_usage_arrived(loaded, pg_dsn, now=WALL + timedelta(minutes=1))
    assert alarms(pg_dsn)["count"]["degree"]["observations"] == 1 and again["changed"] is False

    # 10分ぶんの記録が届く(障害は続いている)。過去の日にも同じ10分がある
    step = T + timedelta(minutes=10)
    for days_ago, factor in zip(range(6, 0, -1), synth.FACTORS):
        loaded.insert("usage", synth.window(step - timedelta(days=days_ago), factor, f"e{days_ago}", minutes=10))
    loaded.insert("usage", synth.window(step, 1.0, "now2", keep=lose, minutes=10))
    on_usage_arrived(loaded, pg_dsn, now=WALL + timedelta(minutes=10))
    found = by_bucket(pg_dsn)
    # 次の1時間の区切りに、もう1件。同じ場所なので同じインシデント。前の区切りから続いている
    assert set(found) == {11, 12} and found[11]["alarm_id"] == first["alarm_id"]
    second = found[12]
    assert second["incident_id"] == first["incident_id"] and second["status"] == found[11]["status"] == "open"
    assert second["degree"]["observations"] == 2 and second["dims"] == {"ne_token": "NE_B", "service": "data"}
    assert second["count"] == pytest.approx(540 / 6, abs=3)                    # 区切りに入っている10分ぶんだけ
    assert found[11]["count"] == 540                                           # 11時台は、区切りちょうどで評価し直した
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        incident = conn.execute("SELECT * FROM incident").fetchone()
    assert incident["impact"]["estimate"]["missing_records"] == pytest.approx(540 + 90, abs=3)   # 区切りをまたいで足す

    # 1時間後、記録が元どおり届く。新しい区切りにはアラームが出ない。過ぎた区切りのアラームは消えない
    later = step + timedelta(hours=1)
    for days_ago, factor in zip(range(6, 0, -1), synth.FACTORS):
        loaded.insert("usage", synth.window(later - timedelta(days=days_ago), factor, f"l{days_ago}"))
    loaded.insert("usage", synth.window(later, 1.0, "now3"))
    result = on_usage_arrived(loaded, pg_dsn, now=WALL + timedelta(minutes=70))
    assert result["located"] == []
    found = by_bucket(pg_dsn)
    assert 13 not in found and found[11]["status"] == "open"

    # 届いていなかった記録が、遅れて届く(11時台と12時台の分)。その区切りを評価し直し、アラームを取り下げる
    late = synth.window(T, 1.0, "now") + synth.window(step, 1.0, "now2", minutes=10)
    loaded.insert("usage", late)
    result = on_usage_arrived(loaded, pg_dsn, now=WALL + timedelta(minutes=80), touched=[r["start_time"] for r in late])
    assert result["changed"] is True
    cleared = degree_alarms(pg_dsn)
    assert cleared and {a["status"] for a in cleared} == {"cleared"}
    assert {a["incident_id"] for a in cleared} == {first["incident_id"]}        # 履歴としてインシデントには残る
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        incident = conn.execute("SELECT * FROM incident").fetchone()
    assert (incident["status"], incident["alarm_count"]) == ("cleared", 0)     # 開いているアラームが無くなった


def test_sparse_slices_do_not_alarm_by_chance(analytics, pg_dsn):
    """1時間に 0〜数件しか無い場所は、過去の最小〜最大の外に出ても、それだけではアラームにしない。"""
    import random

    def sparse(end, tag, seed):
        # 通信はいつもと同じ。cell_cluster だけを 300 通りに細かく割る(どの場所に何件入るかは、日ごとに偶然で決まる)
        rng = random.Random(seed)
        rows = rng.sample(synth.window(end, 1.0, tag), 300)
        for r in rows:
            r["cell_cluster"] = f"S-{rng.randrange(300)}"
        return rows

    analytics.insert("usage", synth.window(T - timedelta(days=6, hours=3), 1.0, "warm")[:1])
    for days_ago in range(6, 0, -1):
        analytics.insert("usage", sparse(T - timedelta(days=days_ago), f"d{days_ago}", days_ago))
    analytics.insert("usage", sparse(T, "now", 0))
    slicer = Slicer(analytics, analytics.latest_usage_time())
    outside = int(slicer.table("cell_cluster", ()).outside("count").sum())
    assert outside >= 10                                # 範囲の外に出ている場所は、偶然だけでいくつもある
    assert [locate(m, slicer) for m in ("count", "quantity", "amount")] == [[], [], []]
    assert on_usage_arrived(analytics, pg_dsn, now=WALL)["located"] == [] and degree_alarms(pg_dsn) == []


def test_one_huge_record_is_not_a_shift_of_the_place(loaded, pg_dsn):
    """記録1件だけで合計が跳ねたものは、その場所のずれとして出さない。同じ場所に何件も続けば出す。"""
    rows = synth.window(T, 1.0, "now")
    target = [r for r in rows if r["tariff_id"] == "T2" and r["ne_token"] == "NE_C" and r["service"] == "sms"]
    target[0]["quantity"] = 50_000_000
    loaded.insert("usage", rows)
    slicer = Slicer(loaded, loaded.latest_usage_time())
    series = slicer.total((("ne_token", "NE_C"), ("service", "sms")))["quantity"]
    assert series.now > max(series.history) * 1000                             # 合計は桁違いに外れている
    assert locate("quantity", slicer) == []
    assert on_usage_arrived(loaded, pg_dsn, now=WALL)["located"] == []


def test_many_huge_records_in_one_place_are_located(loaded, pg_dsn):
    rows = synth.window(T, 1.0, "now")
    for r in rows:
        if r["tariff_id"] == "T2" and r["ne_token"] == "NE_C" and r["service"] == "sms":
            r["quantity"] = 5_000_000
    loaded.insert("usage", rows)
    slicer = Slicer(loaded, loaded.latest_usage_time())
    assert locate("quantity", slicer) == [(("ne_token", "NE_C"), ("service", "sms"), ("tariff_id", "T2"))]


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
    # 測りものごとに1つだけ。金額は出ない: 装置 NE_S の金額(50 → 35)は、順位表の値の数と評価の回数を考えると
    # 偶然でも起こりうる外れ方で、出発点にならない(同じ記録の減りは、件数と量のアラームに出ている)
    assert len(found) == 2 and set(by_measure) == {"count", "quantity"}
    assert by_measure["count"]["dims"] == {"ne_token": "NE_S", "service": "data"}
    assert by_measure["quantity"]["dims"] == {"ne_token": "NE_S", "service": "data"}
    assert len({a["incident_id"] for a in found}) == 1


def test_even_fluctuation_adds_no_spurious_column(loaded, pg_dsn):
    """全体が均等に動いたときは、どのカラムにも絞らない。"""
    # ふだんの範囲の中の小さな揺れ(−1.5%): 何も出さない
    loaded.insert("usage", synth.window(T, 0.985, "now"))
    assert on_usage_arrived(loaded, pg_dsn, now=WALL)["located"] == [] and degree_alarms(pg_dsn) == []


def test_even_shift_outside_range_is_one_alarm_for_the_whole(loaded, pg_dsn):
    # 範囲の外まで均等に減る(−30%): どの値も自分の範囲の外に出るが、場所は「全体」の1つだけ
    loaded.insert("usage", synth.window(T, 0.7, "now"))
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
