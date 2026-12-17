"""ライブの画面の出来事: ファイルが届いてから、隠され、ストアに入り、検知・アラーム・インシデントになるまで。"""
from __future__ import annotations

import json
import logging
import threading

import pytest

from racopilot.api.live import MASK_HOLD_S, Feed, Hub, _Bounded

F = "USG_med-gw-01_20261216_000341.csv"
T0 = 1797400000.0


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def feed():
    clock = Clock()
    return Feed(clock), clock


def stages(f):
    return [(e["stage"], e.get("file")) for e in f.since(0)]


def header(name=F):
    return {"source_file": name, "kind": "HEADER", "arrived_at": "2026-12-16T10:00:03.200Z"}


def trailer(name=F, arrived=5):
    return {"source_file": name, "kind": "TRAILER", "declared_count": arrived, "arrived_count": arrived,
            "arrived_at": "2026-12-16T10:00:03.200Z"}


def test_a_file_goes_through_arrived_masked_stored():
    f, clock = feed()
    f.on_record("ra.file", header())
    f.on_record("ra.reject", {"source_file": F, "reason": "BAD_FIELD"})
    f.on_record("ra.file", trailer(arrived=5))
    f.tick()
    assert stages(f) == [("arrived", F)]                     # はじいた行を待つ間は、まだ「隠した」を出さない
    clock.now += MASK_HOLD_S
    f.tick()
    masked = f.since(0)[-1]
    assert (masked["stage"], masked["count"], masked["rejected"]) == ("masked", 5, 1)
    assert f.since(0)[0]["t"] == "2026-12-16T10:00:03.200Z"   # 届いた時刻は inbox に置かれた時刻
    f.on_record("ra.loaded", {"source_file": F, "count": 3})
    assert stages(f)[-1] == ("masked", F)                     # 4 件のうち 3 件では、まだ
    f.on_record("ra.loaded", {"source_file": F, "count": 3})  # 読み直しで重なっても、ファイルの件数を超えては出さない
    stored = f.since(0)[-1]
    assert (stored["stage"], stored["count"], stored["expected"]) == ("stored", 4, 4)
    f.on_record("ra.loaded", {"source_file": F, "count": 1})
    assert len(f.since(0)) == 3                               # 「ストアへ」は1回だけ


def masked_file(f, clock, name, arrived, *, header_first=True):
    if header_first:
        f.on_record("ra.file", header(name))
    f.on_record("ra.file", trailer(name, arrived=arrived))
    clock.now += MASK_HOLD_S
    f.tick()


def test_short_file_stays_waiting_and_is_never_called_incomplete():
    """足りないまま止まったファイルは、stored の待ちに残り、待ちの秒数が伸びる(「足りない」とは言わない)。"""
    f, clock = feed()
    masked_file(f, clock, "A.csv", 10)
    f.on_record("ra.loaded", {"source_file": "A.csv", "count": 7})
    masked_file(f, clock, "B.csv", 5)                         # 後のファイルが先に入り終えても(区画ごとに進み方が違う)
    f.on_record("ra.loaded", {"source_file": "B.csv", "count": 5})
    clock.now += 600
    f.tick()
    assert stages(f)[-1] == ("stored", "B.csv")
    assert all(e["stage"] != "stored" or e["file"] != "A.csv" for e in f.since(0))
    assert f.summary()["stages"]["stored"] == {"per_min": 0, "waiting": 1, "oldest_wait_s": 602.0, "rows_per_min": 0}


def test_file_seen_from_its_trailer_is_not_counted_as_waiting():
    """起きたときにファイルの途中だったもの: 起きる前に入った分を数えていないので、stored の待ちに入れない。"""
    f, clock = feed()
    masked_file(f, clock, "A.csv", 10, header_first=False)
    f.on_record("ra.loaded", {"source_file": "A.csv", "count": 4})
    assert stages(f) == [("arrived", "A.csv"), ("masked", "A.csv")]
    assert f.summary()["stages"]["stored"]["waiting"] == 0
    f.on_record("ra.loaded", {"source_file": "A.csv", "count": 6})   # 全部そろえば出す
    assert stages(f)[-1] == ("stored", "A.csv")


def test_findings_are_grouped_and_alarms_opened_once():
    f, _ = feed()
    open_ = {"control": "RATING_MISMATCH", "dims": {"source_file": F}, "detail": {"status": "open"}}
    for _ in range(3):
        f.on_record("ra.finding", open_)
    f.on_record("ra.finding", {**open_, "detail": {"status": "revised"}})       # 出し直しは数えない
    f.on_record("ra.finding", {"control": "RECHARGE_ARITHMETIC", "dims": {}, "detail": {"status": "open"}})
    alarm = {"alarm_id": "A1", "control": "RATING_MISMATCH", "status": "open",
             "first_detected_at": "2026-12-16T10:01:00.000Z", "updated_at": "2026-12-16T10:01:00.000Z"}
    f.on_record("ra.alarm", alarm)
    f.on_record("ra.alarm", {**alarm, "updated_at": "2026-12-16T10:02:00.000Z"})  # 件数が増えた出し直し
    f.on_record("ra.alarm", {**alarm, "status": "cleared", "updated_at": "2026-12-16T10:30:00.000Z"})
    f.on_incident("I1", "Rating mismatch on PP199")
    f.tick()
    got = [(e["stage"], e.get("state") or e.get("control") or e.get("incident_id"), e.get("count")) for e in f.since(0)]
    assert got == [("alarm", "opened", None), ("alarm", "cleared", None), ("incident", "I1", None),
                   ("detected", "RATING_MISMATCH", 3), ("detected", "RECHARGE_ARITHMETIC", 1)]
    assert f.summary()["stages"]["detected"]["per_min"] == 4


def test_stream_sends_summary_then_continues_after_seq():
    f, _ = feed()
    f.on_record("ra.file", header("A.csv"))
    f.on_record("ra.file", header("B.csv"))
    first = f.since(0)[0]["seq"]
    stop = threading.Event()
    lines = f.stream(after=first, summary_every=60, stop=stop)
    assert json.loads(next(lines))["type"] == "summary"
    assert json.loads(next(lines))["file"] == "B.csv"         # 続きから
    f.on_record("ra.file", header("C.csv"))
    assert json.loads(next(lines))["file"] == "C.csv"         # 来たらすぐ送る
    assert f.since(10_000) == []                              # 手元に無い番号なら今から


def test_hub_backs_off_and_logs_once_while_kafka_is_missing(caplog):
    """Kafka の無い所(画面の確かめ用の環境): 間隔を 5 秒から 60 秒まで延ばし、失敗の記録は1回だけ。"""
    class Stop(Exception):
        pass

    waits = []

    def sleep(s):
        waits.append(s)
        if len(waits) == 6:
            raise Stop

    def loop(on_ok):
        raise RuntimeError("no kafka")

    hub = Hub("kafka:9092", pool=None)
    hub._sleep, hub._loop = sleep, loop
    with caplog.at_level(logging.INFO, logger="racopilot.api.live"), pytest.raises(Stop):
        hub._run()
    assert waits == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0]
    assert [r.levelname for r in caplog.records] == ["ERROR"]


def _incident(conn, incident_id, created_at):
    from psycopg.types.json import Jsonb

    conn.execute("INSERT INTO incident (incident_id, status, signature, title, opened_at, first_alarm_at, updated_at, "
                 "created_at) VALUES (%s, 'open', %s, %s, %s, %s, %s, %s)",
                 (incident_id, Jsonb([]), f"title {incident_id}", created_at, created_at, created_at, created_at))


def test_hub_reports_incidents_created_after_it_started(pg_dsn):
    """業務のストアを実物で読む: 起きる前に作られたものは出さない。作った時刻(取引の始まり)が少し前でも拾い、2回は出さない。"""
    from datetime import UTC, datetime, timedelta

    from racopilot import db

    started = datetime.now(UTC)
    pool = db.open_pool(pg_dsn, min_size=1, max_size=2)
    try:
        with pool.connection() as conn:
            _incident(conn, "I-old", started - timedelta(minutes=5))
            _incident(conn, "I-new", started + timedelta(seconds=1))
        hub = Hub("kafka:9092", pool)
        seen = _Bounded(10)
        since = hub._new_incidents(seen, started, started)
        with pool.connection() as conn:          # 前の読みより前の時刻で、後から見えたもの(長い取引)
            _incident(conn, "I-late", started)                      # 起きた時刻と同じ(前の読みの時刻より前)
        hub._new_incidents(seen, since, started)
        got = [(e["stage"], e["incident_id"], e["title"]) for e in hub.feed.since(0)]
        assert got == [("incident", "I-new", "title I-new"), ("incident", "I-late", "title I-late")]
    finally:
        pool.close()


def test_summary_carries_rows_per_minute():
    """毎分の行数: 届いた(送り手が終わりの印に書いた件数)、隠した(読めた行)、ストアへ。差が、届かなかった行。"""
    f, clock = feed()
    f.on_record("ra.file", header("A.csv"))
    f.on_record("ra.file", {**trailer("A.csv", arrived=198), "declared_count": 200})
    clock.now += MASK_HOLD_S
    f.tick()
    f.on_record("ra.loaded", {"source_file": "A.csv", "count": 198})
    stages_ = f.summary()["stages"]
    assert stages_["arrived"]["per_min"] == 1                     # ファイルの数は変わらない
    assert [stages_[s]["rows_per_min"] for s in ("arrived", "masked", "stored")] == [200, 198, 198]
    assert "totals" not in f.summary()


def test_hub_counts_what_is_still_open(pg_dsn):
    """いま解決していない数: 開いているアラームとその検知(アラームの count)、open と confirmed のインシデント。"""
    from datetime import UTC, datetime

    from psycopg.types.json import Jsonb

    from racopilot import db

    pool = db.open_pool(pg_dsn, min_size=1, max_size=2)
    now = datetime.now(UTC)
    try:
        with pool.connection() as conn:
            for alarm_id, status, count in (("A1", "open", 3), ("A2", "open", 4), ("A3", "cleared", 9)):
                conn.execute("INSERT INTO alarm (alarm_id, control, dims, bucket_start, count, first_detected_at, updated_at, "
                             "status) VALUES (%s, 'RATING_MISMATCH', %s, %s, %s, %s, %s, %s)",
                             (alarm_id, Jsonb({}), now, count, now, now, status))
            for incident_id, status in (("I1", "open"), ("I2", "confirmed"), ("I3", "closed")):
                _incident(conn, incident_id, now)
                conn.execute("UPDATE incident SET status = %s WHERE incident_id = %s", (status, incident_id))
        assert Hub("kafka:9092", pool)._open_counts() == {"findings": 7, "alarms": 2, "incidents": 2}
    finally:
        pool.close()
    f, _ = feed()
    f.set_open({"findings": 7, "alarms": 2, "incidents": 2})
    assert f.summary()["open"] == {"findings": 7, "alarms": 2, "incidents": 2}
