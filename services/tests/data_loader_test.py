"""loader の試験。束を直接渡す(Kafka の輪は薄い包みで、ここでは動かさない)。置き場は実物。"""
from __future__ import annotations

import json

import psycopg
from psycopg.rows import dict_row

from racopilot.loader import Message, apply_batch
from racopilot.loader.kafka_loop import Detection, after_batch

SUB = "98XX-CIRCLE07-SUB_I4LO4P5GFFQE"
DIMS = dict(service="data", rating_group="default", tariff_id="PP199", ne_token="NE_A", circle="CIRCLE07",
            cell_cluster="C-118", partner_id=None, source_file="USG_a_20261210_000001.csv")


def usage(i: int) -> dict:
    return dict(record_id=f"R{i}", sub_token=SUB, imsi_token="IMSI_A", imei_token="IMEI_A", circle="CIRCLE07",
                service="data", rating_group="default", unit="KB", start_time=f"2026-12-10T10:{i:02d}:00Z",
                quantity=2048, cell_token="CELL_A", cell_cluster="C-118", tariff_id="PP199", rated_amount=0.5,
                partner_id=None, ne_token="NE_A", source_file="USG_a_20261210_000001.csv", file_seq=1, line_no=i,
                format="csv", arrived_at=f"2026-12-10T10:{i:02d}:40Z")


def alarm(count: int, updated: str, status: str = "open") -> dict:
    return dict(alarm_id="A1", side="definite", control="RATING_MISMATCH", dims=DIMS,
                bucket_start="2026-12-10T10:00:00Z", count=count, amount_over=1.5 * count, amount_under=0,
                subscribers=1, first_event_time="2026-12-10T10:01:00Z", last_event_time="2026-12-10T10:09:00Z",
                first_detected_at="2026-12-10T10:01:05Z", updated_at=updated, status=status,
                sample_refs=["R1", "R2", "R3", "R4", "R5", "R6"])


def batch() -> list[Message]:
    out = [Message("ra.usage", json.dumps(usage(i)).encode()) for i in range(1, 11)]
    out.append(Message("ra.usage", json.dumps(usage(3)).encode()))                     # 束の中の重複
    out.append(Message("ra.usage", b"{not json"))                                      # 読めない
    out.append(Message("ra.usage", json.dumps({"sub_token": SUB}).encode()))           # ID が無い
    out.append(Message("ra.recharge", dict(recharge_id="RC1", sub_token=SUB, circle="CIRCLE07", channel="wallet",
                                           amount=100, balance_before=5, balance_after=105,
                                           ts="2026-12-10T09:00:00Z", arrived_at="2026-12-10T09:00:02Z")))
    out.append(Message("ra.finding", dict(finding_id="F1", control="RATING_MISMATCH", ref_type="usage", ref_id="R1",
                                          sub_token=SUB, dims=DIMS, event_time="2026-12-10T10:01:00Z", expected=0.5,
                                          actual=2.0, delta=1.5, detail={"unit_size": 1024},
                                          detected_at="2026-12-10T10:01:05Z")))
    for kind, declared, arrived in (("HEADER", None, None), ("TRAILER", 10, 9)):
        out.append(Message("ra.file", dict(source_file="USG_a_20261210_000001.csv", stream="usage.csv", ne_token="NE_A",
                                           partner_id=None, file_seq=1, kind=kind, declared_count=declared,
                                           arrived_count=arrived, arrived_at="2026-12-10T10:20:00Z")))
    out.append(Message("ra.settlement", dict(partner_id="PRT01", usage_date="2026-12-09", service="roaming",
                                             rating_group="roam-data", record_count=120, settled_amount=340.5,
                                             source_file="STL_PRT01_20261209.csv", arrived_at="2026-12-10T02:00:00Z")))
    log_base = dict(ne_token="NE_CHG", net_token="NET_2BDR2ZW4.XAY2", level="INFO", component="charging",
                    arrived_at="2026-12-10T08:00:03Z")
    out.append(Message("ra.log", dict(log_base, ts="2026-12-10T08:00:00Z", event="TARIFF_RELEASE",
                                      attrs={"tariff": "PP199", "config_version": "17", "released_by": "ops-batch"},
                                      message="tariff config released")))
    out.append(Message("ra.log", dict(log_base, ts="2026-12-10T08:05:00Z", event="FILE_CLOSE",
                                      attrs={"file": "USG_a_20261210_000001.csv", "seq": "1", "records_in": "10",
                                             "records_out": "10"}, message="closed")))
    out.append(Message("ra.alarm", alarm(1, "2026-12-10T10:01:05Z")))
    out.append(Message("ra.alarm", alarm(3, "2026-12-10T10:09:05Z")))                  # 同じ ID の後の値
    out.append(Message("ra.alarm", {"alarm_id": "broken"}))
    out.append(Message("ra.reject", {"source": "usage.csv"}))                          # loader の対象外の流れ
    return out


def counts(analytics) -> dict[str, int]:
    return {t: analytics.count(t) for t in ("usage", "recharge", "finding", "file_event", "settlement_line", "log_event")}


def test_batch_lands_in_both_stores(analytics, pg_dsn):
    result = apply_batch(batch(), analytics, pg_dsn)
    assert counts(analytics) == {"usage": 10, "recharge": 1, "finding": 1, "file_event": 2, "settlement_line": 1,
                                 "log_event": 2}
    assert result.inserted["usage"] == 10 and result.errors == {"ra.usage": 2, "ra.alarm": 1}
    assert result.usage_arrived and result.alarm_ids == ["A1"] and result.tariff_changes == 1
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        a = conn.execute("SELECT * FROM alarm").fetchall()
        assert len(a) == 1 and a[0]["count"] == 3 and float(a[0]["amount_over"]) == 4.5
        assert len(a[0]["sample_refs"]) == 5 and "partner_id" not in a[0]["dims"] and a[0]["dims"]["tariff_id"] == "PP199"
        change = conn.execute("SELECT * FROM tariff_change").fetchone()
        assert (change["tariff_id"], change["kind"], change["version"], change["source"]) == (
            "PP199", "config_release", "17", "NE_CHG")
        assert change["detail"] == {"released_by": "ops-batch"} and change["changed_at"].isoformat().startswith("2026-12-10T08:00")
        progress = {r["component"]: r for r in conn.execute("SELECT * FROM pipeline_progress")}
        assert progress["loader:ra.usage"]["records"] == 10 and progress["loader:ra.usage"]["errors"] == 2
        assert progress["loader:ra.usage"]["last_event_time"].isoformat().startswith("2026-12-10T10:10:00")
        assert progress["loader:ra.usage"]["last_arrived_at"].isoformat().startswith("2026-12-10T10:10:40")
        assert progress["loader:ra.alarm"]["records"] == 1
    finding = analytics.findings_for_subscriber(SUB, *_day())[0]
    assert finding["tariff_id"] == "PP199" and finding["dims"]["ne_token"] == "NE_A" and finding["delta"] == 1.5


def _day():
    from datetime import datetime, timezone
    return datetime(2026, 12, 10, tzinfo=timezone.utc), datetime(2026, 12, 11, tzinfo=timezone.utc)


def test_same_batch_twice_changes_nothing(analytics, pg_dsn):
    apply_batch(batch(), analytics, pg_dsn)
    before = counts(analytics)
    with psycopg.connect(pg_dsn) as conn:
        pg_before = [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("alarm", "tariff_change")]
        alarm_before = conn.execute("SELECT count, updated_at, status FROM alarm").fetchone()
    again = apply_batch(batch(), analytics, pg_dsn)
    assert counts(analytics) == before
    assert again.inserted == {t: 0 for t in before} and not again.usage_arrived
    assert again.alarm_ids == [] and again.tariff_changes == 0
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        assert pg_before == [conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"] for t in ("alarm", "tariff_change")]
        assert tuple(conn.execute("SELECT count, updated_at, status FROM alarm").fetchone().values()) == tuple(alarm_before)
        assert conn.execute("SELECT records FROM pipeline_progress WHERE component = 'loader:ra.usage'").fetchone()["records"] == 10


def test_alarm_updates_replace_but_keep_incident_and_ignore_stale(analytics, pg_dsn):
    apply_batch([Message("ra.alarm", alarm(3, "2026-12-10T10:09:05Z"))], analytics, pg_dsn)
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("UPDATE alarm SET incident_id = 'INC-1'")
    stale = apply_batch([Message("ra.alarm", alarm(1, "2026-12-10T10:01:05Z"))], analytics, pg_dsn)    # 古い値の再送
    assert stale.alarm_ids == []
    newer = apply_batch([Message("ra.alarm", alarm(7, "2026-12-10T10:30:00Z", status="cleared"))], analytics, pg_dsn)
    assert newer.alarm_ids == ["A1"]
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        row = conn.execute("SELECT * FROM alarm").fetchone()
        assert (row["count"], row["status"], row["incident_id"]) == (7, "cleared", "INC-1")


def test_hooks_follow_arrivals_and_do_not_stop_ingestion(analytics, pg_dsn):
    calls = []
    result = apply_batch(batch(), analytics, pg_dsn)
    after_batch(result, analytics, pg_dsn, lambda s, p: calls.append("usage"), lambda s, p: calls.append("alarms"))
    assert calls == ["usage", "alarms"]
    again = apply_batch(batch(), analytics, pg_dsn)                    # 再送: 何も新しく届いていないので呼ばない
    after_batch(again, analytics, pg_dsn, lambda s, p: calls.append("usage"), lambda s, p: calls.append("alarms"))
    assert calls == ["usage", "alarms"]

    def boom(store, pg):
        raise RuntimeError("detector broke")

    after_batch(result, analytics, pg_dsn, boom, boom)                  # 検知が落ちても例外を外に出さない


def test_detection_is_called_once_for_a_backlog_and_gets_the_touched_hours(analytics, pg_dsn):
    """たまった分を取り込んでいる間は、検知を束ごとには呼ばない。追いついたら1回。届いた記録の時間帯を渡す。"""
    calls = []

    def on_usage(store, pg, *, touched=None):
        calls.append(("usage", sorted(t.isoformat() for t in touched)))
        return {"changed": False}

    detection = Detection(analytics, pg_dsn, on_usage, lambda s, p: calls.append(("alarms",)))
    assert detection.due(caught_up=True) is False                      # 何も届いていなければ呼ばない
    first = apply_batch([Message("ra.usage", usage(i)) for i in (1, 2)], analytics, pg_dsn)
    assert {t.isoformat() for t in first.usage_hours} == {"2026-12-10T10:00:00+00:00"}
    detection.note(first, ingest_seconds=0.5)
    detection.last_seconds = 2.0                                        # 前の検知は、取り込みより長くかかった
    assert detection.due(caught_up=False) is False                      # まだたまっている: 取り込みを先に進める
    late = dict(usage(3), start_time="2026-12-09T07:15:00Z")
    second = apply_batch([Message("ra.usage", late), Message("ra.alarm", alarm(1, "2026-12-10T10:01:05Z"))],
                         analytics, pg_dsn)
    detection.note(second, ingest_seconds=0.5)
    assert detection.due(caught_up=False) is False and detection.due(caught_up=True) is True
    detection.run()
    assert calls == [("usage", ["2026-12-09T07:00:00+00:00", "2026-12-10T10:00:00+00:00"]), ("alarms",)]
    assert detection.runs == 1 and detection.due(caught_up=True) is False
    # 取り込みにどれだけ時間を使っても、たまっている間は呼ばない(途中の姿でインシデントを作っては消さない)
    third = apply_batch([Message("ra.usage", usage(4))], analytics, pg_dsn)
    detection.note(third, ingest_seconds=60.0)
    assert detection.due(caught_up=False) is False and detection.due(caught_up=True) is True

