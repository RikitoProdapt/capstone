"""loader の試験。バッチを直接渡す(Kafka のループは薄いラッパーで、ここでは動かさない)。ストアは実物。"""
from __future__ import annotations

import json
from datetime import UTC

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
    return dict(alarm_id="A1", control="RATING_MISMATCH", dims=DIMS,
                bucket_start="2026-12-10T10:00:00Z", count=count, amount_over=1.5 * count, amount_under=0,
                subscribers=1, first_event_time="2026-12-10T10:01:00Z", last_event_time="2026-12-10T10:09:00Z",
                first_detected_at="2026-12-10T10:01:05Z", updated_at=updated, status=status,
                sample_refs=["R1", "R2", "R3", "R4", "R5", "R6"])


def batch() -> list[Message]:
    out = [Message("ra.usage", json.dumps(usage(i)).encode()) for i in range(1, 11)]
    out.append(Message("ra.usage", json.dumps(usage(3)).encode()))                     # バッチの中の重複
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
    assert result.alarm_ids == ["A1"] and result.tariff_changes == 1
    # ファイルごとにストアに入れた件数(ra.loaded に出す)。バッチの中の重複も数える(読む側がファイルの件数で抑える)
    assert result.files == {"USG_a_20261210_000001.csv": 11, "STL_PRT01_20261209.csv": 1}
    # 今日の累計(pipeline_daily)に足す分: ファイルの終わりの印 1 つ(読んだ行 9)、新しく開いた検知
    assert result.daily == {"files": 1, "rows": 9, "findings": 0}
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        assert {r["item"]: r["n"] for r in conn.execute("SELECT item, n FROM pipeline_daily")} == {"files": 1, "rows": 9}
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
    from datetime import datetime
    return datetime(2026, 12, 10, tzinfo=UTC), datetime(2026, 12, 11, tzinfo=UTC)


def test_same_batch_twice_changes_nothing(analytics, pg_dsn):
    apply_batch(batch(), analytics, pg_dsn)
    before = counts(analytics)
    with psycopg.connect(pg_dsn) as conn:
        pg_before = [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("alarm", "tariff_change")]
        alarm_before = conn.execute("SELECT count, updated_at, status FROM alarm").fetchone()
    again = apply_batch(batch(), analytics, pg_dsn)
    assert counts(analytics) == before
    assert again.alarm_ids == [] and again.tariff_changes == 0
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        assert pg_before == [conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"] for t in ("alarm", "tariff_change")]
        assert tuple(conn.execute("SELECT count, updated_at, status FROM alarm").fetchone().values()) == tuple(alarm_before)
        # 運用の画面の数は「処理した件数」なので、読み直した分も数える(ストアの中身とは別のもの)
        assert conn.execute("SELECT records FROM pipeline_progress WHERE component = 'loader:ra.usage'").fetchone()["records"] == 20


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


def test_hooks_follow_alarm_changes_and_do_not_stop_ingestion(analytics, pg_dsn):
    calls = []
    result = apply_batch(batch(), analytics, pg_dsn)
    after_batch(result, analytics, pg_dsn, lambda s, p: calls.append("alarms"))
    assert calls == ["alarms"]
    again = apply_batch(batch(), analytics, pg_dsn)                    # 再送: アラームは何も変わらないので呼ばない
    after_batch(again, analytics, pg_dsn, lambda s, p: calls.append("alarms"))
    assert calls == ["alarms"]

    def boom(store, pg):
        raise RuntimeError("detector broke")

    after_batch(result, analytics, pg_dsn, boom)                        # 検知が落ちても例外を外に出さない
    with psycopg.connect(pg_dsn) as conn:                               # 落ちたことは運用の画面のエラーに出る
        assert conn.execute("SELECT errors FROM pipeline_progress WHERE component = 'detector'").fetchone()[0] == 1


def test_bundling_is_called_once_for_a_backlog(analytics, pg_dsn):
    """たまった分を取り込んでいる間は、「まとめる」をバッチごとには呼ばない。追いついたら1回。"""
    calls = []
    detection = Detection(analytics, pg_dsn, lambda s, p: calls.append("alarms"))
    first = apply_batch([Message("ra.usage", usage(i)) for i in (1, 2)], analytics, pg_dsn)
    detection.note(first)
    assert detection.due(caught_up=True) is False                      # 利用記録だけでは呼ばない(程度側は別のプロセス)
    second = apply_batch([Message("ra.alarm", alarm(1, "2026-12-10T10:01:05Z"))], analytics, pg_dsn)
    detection.note(second, ingest_seconds=60.0)
    assert detection.due(caught_up=False) is False and detection.due(caught_up=True) is True
    detection.run()
    assert calls == ["alarms"] and detection.runs == 1 and detection.due(caught_up=True) is False


def test_bundling_is_retried_after_a_failure_without_waiting_for_new_alarms(analytics, pg_dsn, monkeypatch):
    """まとめ直しが落ちたら、アラームが変わるのを待たずに、間を空けてやり直す(1つのトランザクションなので何も書かれていない)。"""
    from racopilot.loader import kafka_loop

    attempts = []

    def flaky(store, pg):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("ClickHouse refused")

    detection = Detection(analytics, pg_dsn, flaky)
    detection.alarms = True
    assert detection.due(caught_up=True)
    detection.run()
    assert detection.due(caught_up=True) is False          # すぐにはやり直さない
    monkeypatch.setattr(kafka_loop.time, "perf_counter", lambda: detection.retry_at + 1)
    assert detection.due(caught_up=True)                   # 間を空けたら、新しいアラームが無くてもやり直す
    detection.run()
    assert len(attempts) == 2 and detection.due(caught_up=True) is False


def test_detector_runs_and_failures_show_in_the_ops_metrics(analytics, pg_dsn):
    """検知が落ちたら運用の指標に出て、次に成功したら「落ちたまま」ではなくなる(docs/plan.md 24.7)。"""
    from racopilot.api import metrics

    def detector_row():
        with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
            return next(c for c in metrics.collect(conn)["pipeline"] if c["component"] == "detector")

    def boom(store, pg):
        raise RuntimeError("detector broke")

    calls = []
    detection = Detection(analytics, pg_dsn, lambda s, p: calls.append(1))
    detection.run()
    row = detector_row()
    assert (row["records"], row["errors"], row["failing"], row["last_error_at"]) == (1, 0, False, None)

    Detection(analytics, pg_dsn, boom).run()
    row = detector_row()
    assert (row["records"], row["errors"], row["failing"], row["error_rate"]) == (1, 1, True, 0.5)
    assert row["last_error_at"] is not None

    detection.run()                                                     # 直った: エラーの数は残るが、落ちたままではない
    row = detector_row()
    assert (row["records"], row["errors"], row["failing"]) == (2, 1, False)

    # 取り込みの行: 読めない記録を数えた時刻も残る
    apply_batch([Message("ra.usage", b"not json")], analytics, pg_dsn)
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        loader = next(c for c in metrics.collect(conn)["pipeline"] if c["component"] == "loader:ra.usage")
    assert loader["errors"] == 1 and loader["failing"] is True


def test_counts_progress_for_metrics(analytics, pg_dsn):
    """進み具合の数字: 流れごとの件数(入れた/読めなかった)と、書き先ごとの書く時間。"""
    from prometheus_client import REGISTRY

    def value(name, **labels):
        return REGISTRY.get_sample_value(name, labels) or 0.0

    names = [("racopilot_loader_records_total", {"topic": "ra.usage", "outcome": "ok"}),
             ("racopilot_loader_records_total", {"topic": "ra.usage", "outcome": "unreadable"}),
             ("racopilot_loader_alarms_changed_total", {}),
             ("racopilot_loader_write_seconds_count", {"store": "analytics-store"}),
             ("racopilot_loader_write_seconds_count", {"store": "case-db"})]
    before = [value(n, **labels) for n, labels in names]
    apply_batch(batch(), analytics, pg_dsn)
    assert [value(n, **labels) - b for (n, labels), b in zip(names, before)] == [11, 2, 1, 1, 1]   # 同じ記録の再送(1件)も数える
    assert value("racopilot_loader_records_total", topic="ra.reject", outcome="ok") == 0   # 対象外の流れは数えない


def test_incident_builder_rebuilds_on_start_and_on_each_request_without_the_loader_waiting(analytics, pg_dsn):
    """まとめ直しは incident-builder だけが動かす。起動で 1 回、loader が頼むたびに(溜まった知らせは 1 回に)まとめる。
    頼む側は待たない(まとめ直しが長いと、loader が Kafka を読めずに consumer group から外れる。2026-12-16 VM)。"""
    import threading
    import time

    from racopilot.loader import builder

    calls = []
    started = threading.Event()
    release = threading.Event()

    def slow(store, pg):
        calls.append(1)
        started.set()
        release.wait(5)

    stop = threading.Event()
    t = threading.Thread(target=builder.serve, args=(analytics, pg_dsn),
                         kwargs={"on_alarms": slow, "stop": stop, "wait_s": 0.1}, daemon=True)
    t.start()
    assert started.wait(5)                                  # 起動で 1 回
    t0 = time.perf_counter()
    for _ in range(3):
        builder.request(pg_dsn)                             # まとめ直しの途中でも、頼む側はすぐ戻る
    assert time.perf_counter() - t0 < 2
    started.clear()
    release.set()
    assert started.wait(5)                                  # 途中で届いた 3 つの頼みを、終わったあとに 1 回で
    time.sleep(0.5)
    stop.set()
    t.join(5)
    assert len(calls) == 2
