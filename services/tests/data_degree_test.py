"""程度側の表の試験。ストアは実物の ClickHouse。

3週間、4台の装置が15分ごとにファイルを閉じる。NE3 はふだんから 40 分遅れて届く。NE2 は最後の日の 9:00 に止まる。
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest

from racopilot.degree import cache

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
    cache.refresh(analytics._client)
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


def test_subscribers_are_counted_only_on_the_coarse_axes(traffic):
    """人数は全体・相手先・サービス・地域だけで数える。装置ごとの表には人数を出さない(0 と読まれないように)。"""
    end = LAST - timedelta(days=1) + timedelta(hours=9)
    out = traffic.degree_tables(end=end, width=timedelta(hours=1), as_of=end + timedelta(hours=2), watch="usage",
                                measure="subscribers")
    axes = {t["axis"] for t in out["tables"]}
    assert "all" in axes and "ne_token" not in axes and "cell_cluster" not in axes
    assert _rows(out, "subscribers", "all")[0]["now"] > 0
    records = traffic.degree_tables(end=end, width=timedelta(hours=1), watch="usage", measure="records")
    assert "ne_token" in {t["axis"] for t in records["tables"]}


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


def _cached(client) -> list[tuple]:
    return client.query(
        "SELECT bucket, arrived_bucket, col, val, records, quantity FROM usage_bucket FINAL "
        "ORDER BY bucket, arrived_bucket, col, val").result_rows


def test_cache_counts_each_record_once_however_often_it_arrives(analytics):
    """同じ記録を入れ直しても、順を変えても、別のファイル名で再送しても、Kafka を流し直しても、キャッシュは生の記録を
    1回ずつ数えた値になる。ストアが裏でまとめ直す前(merge を止めた状態)でも同じ。"""
    rng = random.Random(1)
    client = analytics._client
    client.command("SYSTEM STOP MERGES usage")
    client.command("SYSTEM STOP MERGES usage_bucket")
    t = LAST + timedelta(hours=9)
    first = [_usage(rng, i, "NE0", "NE0_a", i, t, t + timedelta(minutes=20)) for i in range(1, 6)]
    analytics.insert("usage", first)
    cache.refresh(client)
    once = _cached(client)
    analytics.insert("usage", list(reversed(first)))                   # loader の読み直し(順も違う)
    cache.refresh(client)
    assert _cached(client) == once
    resent = [dict(r, source_file="NE0_b", arrived_at=r["arrived_at"] + timedelta(minutes=5)) for r in first[:2]]
    analytics.insert("usage", resent)                                  # 2件を別のファイル名で、後から再送
    cache.refresh(client)
    end = t + timedelta(hours=1)
    out = analytics.degree_tables(end=end, width=timedelta(hours=1), as_of=end, watch="usage",
                                  measure="records", axis="all")
    assert _rows(out, "records", "all")[0]["now"] == 5
    assert cache.check_against_raw(client, t, end) == []
    before = _cached(client)
    assert cache.rebuild_all(client) > 0 and _cached(client) == before   # 全部作り直しても同じ


def test_refresh_rebuilds_only_the_buckets_that_received_rows(analytics, monkeypatch):
    """リフレッシュは、前回より後にストアに入った行の区切りだけを作り直す。遅れて届いた古い時刻の記録の区切りも拾う。"""
    monkeypatch.setattr(cache, "OVERLAP", timedelta(0))
    rng = random.Random(2)
    client = analytics._client
    t = LAST + timedelta(hours=9)
    analytics.insert("usage", [_usage(rng, i, "NE0", "NE0_a", i, t + timedelta(minutes=i), t + timedelta(minutes=30))
                               for i in range(1, 4)])
    assert cache.refresh(client)["buckets"] >= 3
    assert cache.refresh(client)["buckets"] == 0                        # 何も入っていなければ何もしない
    late = _usage(rng, 99, "NE3", "NE3_old", 1, t - timedelta(hours=5), t + timedelta(hours=1))
    late["start_time"] = t - timedelta(hours=5)                         # 5時間前に起きた記録が、いま届く
    analytics.insert("usage", [late])
    out = cache.refresh(client)
    assert out["buckets"] == 1
    bucket = client.query("SELECT DISTINCT bucket FROM usage_bucket FINAL WHERE val = 'NE3'").result_rows
    assert [b[0].replace(tzinfo=timezone.utc) for b in bucket] == [t - timedelta(hours=5)]


def _file_events(ne: str, created: datetime, arrived: datetime, trailer: bool) -> list[dict]:
    f = f"{ne}_{created:%Y%m%d%H%M}"
    base = {"source_file": f, "stream": "usage.csv", "ne_token": ne, "partner_id": None, "file_seq": None,
            "created_at": created, "arrived_at": arrived}
    rows = [dict(base, event_id=f"{f}:HEADER", kind="HEADER", declared_count=None, arrived_count=None)]
    if trailer:
        rows.append(dict(base, event_id=f"{f}:TRAILER", kind="TRAILER", declared_count=6, arrived_count=6))
    return rows


def test_files_show_unfinished_files_and_a_backlog_arriving(analytics):
    """確定側で拾えない2つ: 締めの行が来ないファイル(NE1)と、溜まっていたファイルがまとめて届く(NE0、D7)。
    3週間、15分ごとにファイルが作られ、ふだんは5分で届く。最後の日の 8:00 から、NE1 のファイルは締めの行が来ず、
    NE0 のファイルは作られてから3時間たって届く。"""
    rows, t = [], LAST - timedelta(days=21)
    while t < LAST + timedelta(hours=12):
        if t.hour in range(4, 12):
            for ne in ("NE0", "NE1", "NE2"):
                late = ne == "NE0" and t >= LAST + timedelta(hours=8)
                arrived = t + timedelta(hours=3 if late else 0, minutes=5)
                rows += _file_events(ne, t, arrived, trailer=not (ne == "NE1" and t >= LAST + timedelta(hours=8)))
        t += timedelta(minutes=15)
    analytics.insert("file_event", rows)
    end = LAST + timedelta(hours=11, minutes=30)
    out = analytics.degree_tables(end=end, width=timedelta(hours=1), as_of=end, watch="files")
    completed = {r["value"]: r for r in _rows(out, "completed", "ne_token")}
    started = {r["value"]: r for r in _rows(out, "files", "ne_token")}
    # NE1: 届き始めたファイルの数はふだんどおりで、締めの行まで届いたものだけが 0
    assert started["NE1"]["now"] == 4 and started["NE1"]["week"]["z"] == 0
    assert completed["NE1"]["now"] == 0 and completed["NE1"]["week"]["median"] == 4 and completed["NE1"]["week"]["beyond"]
    # NE0: 3時間遅れなので、この1時間に届いたファイルが少ない(届き始めも締めも)
    assert started["NE0"]["now"] < 4 and started["NE0"]["week"]["beyond"]
    assert completed["NE2"]["week"]["z"] == 0
    transfer = _rows(out, "transfer_seconds", "ne_token")
    assert transfer[0]["value"] == "NE0" and transfer[0]["now"] == 3 * 3600 + 300
    assert transfer[0]["week"]["median"] == 300 and transfer[0]["week"]["beyond"]


def _load(analytics, rows: list[dict]) -> None:
    analytics.insert("usage", rows)
    cache.refresh(analytics._client)


def test_d2_late_element_looks_short_until_it_arrives_then_late(analytics):
    """D2: NE4 のふだんの遅れは5分。最後の日の 9:00〜10:00 の分だけ、3時間遅れて届く。
    10:30 の時点で見ると、届いていないので少なく見える(止まったのと同じ見え方)。13:30 の時点で同じ1時間を見直すと、
    件数はふだんどおりに戻り、届くまでの時間だけが外れる。遅れか欠けかは、時点を変えて見直して分かる。"""
    rng, rows, n = random.Random(3), [], 0
    for day in range(15):
        t0 = LAST - timedelta(days=14 - day) + timedelta(hours=9)
        for j in range(12):
            n += 1
            t = t0 + timedelta(minutes=5 * j)
            delay = timedelta(hours=3) if day == 14 else timedelta(minutes=5)
            rows.append(dict(_usage(rng, n, "NE4", f"NE4_{t:%Y%m%d%H%M}", 1, t, t + delay), start_time=t))
    _load(analytics, rows)
    end = LAST + timedelta(hours=10)
    early = analytics.degree_tables(end=end, width=timedelta(hours=1), as_of=end + timedelta(minutes=30), watch="usage",
                                    measure="records", axis="ne_token")
    short = _rows(early, "records", "ne_token")[0]
    assert short["now"] == 0 and short["day"]["median"] == 12
    later = analytics.degree_tables(end=end, width=timedelta(hours=1), as_of=end + timedelta(hours=3, minutes=30),
                                    watch="usage", axis="ne_token")
    assert _rows(later, "records", "ne_token")[0]["now"] == 12 and _rows(later, "records", "ne_token")[0]["day"]["z"] == 0
    lag = _rows(later, "lag_seconds", "ne_token")[0]
    assert lag["now"] == 3 * 3600 and lag["day"]["median"] == 300 and lag["day"]["beyond"]


def test_d6_slow_decline_shows_on_daily_width(analytics):
    """D6: NE5 の1日の件数が、毎日少しずつ減る(1時間ごとでは偶然と区別しにくい)。幅を1日にして前の週の同じ曜日と
    比べると、いまは過去のどの週より少ない。"""
    rng, rows, n = random.Random(4), [], 0
    for day in range(29):
        t0 = LAST - timedelta(days=28 - day)
        for j in range(100 - day):
            n += 1
            t = t0 + timedelta(hours=10, seconds=20 * j)
            rows.append(dict(_usage(rng, n, "NE5", f"NE5_{t0:%Y%m%d}", j + 1, t, t + timedelta(minutes=5)), start_time=t))
    _load(analytics, rows)
    end = LAST + timedelta(days=1)
    out = analytics.degree_tables(end=end, width=timedelta(days=1), watch="usage", measure="records", axis="ne_token")
    row = _rows(out, "records", "ne_token")[0]
    assert out["bases"] == ["day", "week"] and row["now"] == 72
    # 過去は、ストアにある一番古いデータまでの3週(4週前の同じ日は、その日の 10:00 からしかないので入らない)
    assert sorted(row["week"]["past"]) == [79.0, 86.0, 93.0]
    assert row["week"]["pct"] == 0 and row["week"]["z"] < 0


def test_d8_a_file_arriving_after_the_hour_was_judged_changes_that_hour(analytics):
    """D8: ある1時間を見た後で、その1時間のファイルが届く。キャッシュはリフレッシュでその区切りを数え直し、表は問い合わせの
    たびに作るので、同じ1時間をもう一度見ると、届いた分が入っている。"""
    rng = random.Random(5)
    t = LAST + timedelta(hours=9)
    _load(analytics, [_usage(rng, i, "NE6", "NE6_a", i, t + timedelta(minutes=i), t + timedelta(minutes=70))
                      for i in range(1, 6)])
    end, later = t + timedelta(hours=1), t + timedelta(hours=5)
    first = analytics.degree_tables(end=end, width=timedelta(hours=1), as_of=later, watch="usage",
                                    measure="records", axis="all")
    assert _rows(first, "records", "all")[0]["now"] == 5
    _load(analytics, [_usage(rng, i, "NE6", "NE6_b", i, t + timedelta(minutes=i), t + timedelta(hours=4))
                      for i in range(6, 9)])
    again = analytics.degree_tables(end=end, width=timedelta(hours=1), as_of=later, watch="usage",
                                    measure="records", axis="all")
    assert _rows(again, "records", "all")[0]["now"] == 8


def test_an_old_cache_layout_is_dropped_and_counted_again(analytics):
    """人数の数え方が古いキャッシュは消し、見回りで生の記録から全部数え直す。"""
    rng = random.Random(3)
    client = analytics._client
    t = LAST + timedelta(hours=9)
    analytics.insert("usage", [_usage(rng, i, "NE0", "NE0_a", i, t, t + timedelta(minutes=5)) for i in range(1, 4)])
    cache.refresh(client)                                  # 見回りの印が付く
    client.command("DROP TABLE usage_bucket SYNC")         # 古い数え方の表(古い版のコードが作った)
    client.command(f"CREATE TABLE usage_bucket (bucket DateTime('UTC'), arrived_bucket DateTime('UTC'), "
                   f"col LowCardinality(String), val String, records UInt64, quantity Float64, lag_seconds Float64, "
                   f"subscribers AggregateFunction(uniq, String), version UInt64, is_deleted UInt8) "
                   f"ENGINE = ReplacingMergeTree(version, is_deleted) ORDER BY (bucket, col, val, arrived_bucket)")
    assert analytics.degree_ensure_current() is True
    analytics.ensure_schema()
    assert analytics.degree_ensure_current() is False
    cache.refresh(client)                                  # 印が消えたので、全部の区切りを数え直す
    end = t + timedelta(hours=1)
    assert cache.check_against_raw(client, t, end) == []
    out = analytics.degree_tables(end=end, width=timedelta(hours=1), as_of=end, watch="usage", measure="records",
                                  axis="all")
    assert _rows(out, "records", "all")[0]["now"] == 3
