"""程度側の表の試験。置き場は実物の ClickHouse。

3週間、4台の装置が15分ごとにファイルを閉じる。NE3 はふだんから 40 分遅れて届く。NE2 は最後の日の 9:00 に止まる。
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest

from racopilot.degree import parts

D0 = datetime(2026, 11, 2, tzinfo=timezone.utc)          # 月曜
LAST = D0 + timedelta(days=21)                           # 月曜
STOP = LAST + timedelta(hours=9)
DELAY = {"NE0": 5, "NE1": 5, "NE2": 5, "NE3": 40}


def _usage(rng: random.Random, n: int, ne: str, f: str, line: int, t: datetime, arrived: datetime) -> dict:
    return {"record_id": f"r{n}", "sub_token": f"s{rng.randint(1, 50)}", "imsi_token": None, "imei_token": None,
            "circle": "C1", "service": "data", "rating_group": None, "unit": None,
            "start_time": t + timedelta(seconds=rng.randint(0, 899)), "quantity": 10.0, "cell_token": None,
            "cell_cluster": None, "tariff_id": None, "rated_amount": None, "partner_id": None, "ne_token": ne,
            "source_file": f, "file_seq": None, "line_no": line, "format": "csv", "arrived_at": arrived}


@pytest.fixture
def traffic(analytics):
    rng = random.Random(5)
    rows, n, t = [], 0, LAST - timedelta(days=21)
    while t < LAST + timedelta(hours=12):
        if t.hour in (8, 9, 10, 11):          # 比べる時間帯だけ作る(試験を速くする)
            for ne, delay in DELAY.items():
                if ne == "NE2" and t >= STOP:
                    continue
                count = 6 if t.weekday() < 5 else 3
                for j in range(count):
                    n += 1
                    rows.append(_usage(rng, n, ne, f"{ne}_{t:%Y%m%d%H%M}", j + 1, t,
                                       t + timedelta(minutes=15 + delay)))
        t += timedelta(minutes=15)
    analytics.insert("usage", rows)
    parts.rebuild_all(analytics._client)
    return analytics


def _rows(out: dict, measure: str, axis: str) -> list[dict]:
    return next(t["rows"] for t in out["tables"] if t["measure"] == measure and t["axis"] == axis)


def test_stopped_element_ranks_first_and_a_usually_late_one_does_not(traffic):
    end = LAST + timedelta(hours=10, minutes=30)
    out = traffic.degree_tables(end=end, width=timedelta(hours=1), as_of=end, watch="usage")
    assert out["periods"]["usage"] == {"day": 21, "week": 3} and out["rank_by"] == "week"
    rows = _rows(out, "records", "ne_token")
    assert rows[0]["value"] == "NE2" and rows[0]["now"] == 0
    late = next(r for r in rows if r["value"] == "NE3")
    # 届いている分だけを比べるので、いつも遅れる NE3 の「いま」は、過去の同じ時点と同じ
    assert late["now"] > 0 and late["week"]["median"] == late["now"] and late["week"]["z"] == 0
    # 届くのを待たずに全部と比べていたら、NE3 は「少ない」に見えていた
    assert late["now"] < 4 * 6


def test_weekday_and_previous_days_are_shown_side_by_side(traffic):
    """日曜を前の日(平日を含む)と比べると少なく見え、前の週の日曜と比べるとふだんどおり。物差しは両方並ぶ。"""
    end = LAST - timedelta(days=1) + timedelta(hours=9)
    out = traffic.degree_tables(end=end, width=timedelta(hours=1), as_of=end + timedelta(hours=2), watch="usage",
                                measure="records", axis="ne_token")
    ne0 = next(r for r in _rows(out, "records", "ne_token") if r["value"] == "NE0")
    assert ne0["now"] == 12 and ne0["week"]["median"] == 12 and ne0["week"]["z"] == 0
    assert ne0["day"]["median"] == 24 and ne0["day"]["ratio"] == 0.5 and ne0["day"]["z"] < 0


def test_nothing_arriving_lowers_everything_now(traffic):
    """全部が止まったまま1週間たつと、全体の行の「いま」は 0 で、過去のどの週より少ない(D4)。"""
    end = LAST + timedelta(days=7, hours=10)
    out = traffic.degree_tables(end=end, width=timedelta(hours=1), as_of=end, watch="usage",
                                measure="records", axis="all")
    whole = _rows(out, "records", "all")[0]
    assert whole["now"] == 0 and whole["week"]["median"] > 0 and whole["week"]["pct"] == 0
    assert whole["week"]["z"] is not None and whole["week"]["z"] < 0 or whole["week"]["beyond"]


def test_width_longer_than_the_basis_is_refused(traffic):
    with pytest.raises(ValueError):
        traffic.degree_tables(end=LAST, width=timedelta(days=8))
    out = traffic.degree_tables(end=LAST + timedelta(hours=12), width=timedelta(days=2), watch="usage",
                                measure="records", axis="all")
    assert out["bases"] == ["week"]


def test_tables_count_each_record_once_before_the_store_merges(analytics):
    """同じ記録を、同じファイルで入れ直し、別のファイル名で再送しても、表の「いま」は1件ずつ数える。
    部品の古い版・消した印が裏でまとめ直される前(merge が止まっている間)でも同じ。"""
    rng = random.Random(1)
    client = analytics._client
    client.command("SYSTEM STOP MERGES usage_part")
    t = LAST + timedelta(hours=9)
    first = [_usage(rng, i, "NE0", "NE0_a", i, t, t + timedelta(minutes=20)) for i in range(1, 6)]
    analytics.insert("usage", first)
    parts.rebuild_files(client, ["NE0_a"])
    analytics.insert("usage", first)                                   # 同じファイルの入れ直し
    parts.rebuild_files(client, ["NE0_a"])
    resent = [dict(r, source_file="NE0_b", arrived_at=r["arrived_at"] + timedelta(minutes=5)) for r in first[:2]]
    analytics.insert("usage", resent)                                  # 2件を別のファイル名で再送
    parts.rebuild_files(client, ["NE0_b"])
    end = t + timedelta(hours=1)
    out = analytics.degree_tables(end=end, width=timedelta(hours=1), as_of=end, watch="usage",
                                  measure="records", axis="all")
    assert _rows(out, "records", "all")[0]["now"] == 5
