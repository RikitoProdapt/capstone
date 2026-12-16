"""ライブの画面の出来事: ファイルが届いてから、隠され、ストアに入り、検知・アラーム・インシデントになるまで。"""
from __future__ import annotations

import json
import threading

from racopilot.api.live import GRACE_S, MASK_HOLD_S, OVERTAKE_S, Feed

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
    assert (stored["stage"], stored["count"], stored["expected"], "incomplete" in stored) == ("stored", 4, 4, False)
    f.on_record("ra.loaded", {"source_file": F, "count": 1})
    assert len(f.since(0)) == 3                               # 「ストアへ」は1回だけ


def masked_file(f, clock, name, arrived, *, header_first=True):
    if header_first:
        f.on_record("ra.file", header(name))
    f.on_record("ra.file", trailer(name, arrived=arrived))
    clock.now += MASK_HOLD_S
    f.tick()


def test_short_file_is_incomplete_only_after_a_later_file_is_stored():
    f, clock = feed()
    masked_file(f, clock, "A.csv", 10)
    f.on_record("ra.loaded", {"source_file": "A.csv", "count": 7})
    clock.now += 600                                          # loader が溜まった分を読んでいる間は、いくら待っても言わない
    f.tick()
    assert f.summary()["stages"]["stored"] == {"per_min": 0, "waiting": 1, "oldest_wait_s": 600.0}
    clock.now += OVERTAKE_S + 1
    masked_file(f, clock, "B.csv", 5)                         # 後から隠したファイルが入り終えた = loader は A を過ぎた
    f.on_record("ra.loaded", {"source_file": "B.csv", "count": 5})
    f.tick()
    assert stages(f)[-1] == ("stored", "B.csv")
    clock.now += GRACE_S + 1                                  # ra.loaded の届く遅れの分は待つ
    f.tick()
    stored = f.since(0)[-1]
    assert (stored["file"], stored["count"], stored["expected"], stored["incomplete"]) == ("A.csv", 7, 10, True)


def test_file_seen_from_its_trailer_is_never_called_incomplete():
    f, clock = feed()
    masked_file(f, clock, "A.csv", 10, header_first=False)    # 起きたときにファイルの途中: 届いた・隠したは出す
    clock.now += OVERTAKE_S + 1
    masked_file(f, clock, "B.csv", 5)
    f.on_record("ra.loaded", {"source_file": "B.csv", "count": 5})
    f.tick()
    clock.now += GRACE_S + 1
    f.tick()
    assert stages(f) == [("arrived", "A.csv"), ("masked", "A.csv"), ("arrived", "B.csv"), ("masked", "B.csv"),
                         ("stored", "B.csv")]
    assert f.summary()["stages"]["stored"]["waiting"] == 0  # 待ちからは外す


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
