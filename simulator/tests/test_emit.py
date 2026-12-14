"""送出。Kafka なしの確認(--dry-run)と、ブローカーがあるときだけ走る実物の確認。"""

from __future__ import annotations

import json
import os
import socket
import uuid

import pytest

from opsim.common import to_epoch
from opsim.emit import JsonlSink, load_batches, main, replay


def _run(ds, tmp_path, name, t_from=None, t_until=None):
    out = tmp_path / name
    res = replay(load_batches(ds.out), JsonlSink(out), None, t_from, t_until)
    return res, [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]


def test_dry_run_writes_every_line_in_event_time_order(small, tmp_path):
    res, msgs = _run(small, tmp_path, "all.jsonl")
    usage_lines = sum(len(f["lines"]) for f in small.files)
    stl_lines = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in (small.out / "settlement").glob("*.csv"))
    assert res["sent"] == len(msgs) == usage_lines + len(small.recharges) + len(small.log_lines) + stl_lines
    assert set(res["per_topic"]) == {"op.usage.csv", "op.usage.fw", "op.recharge", "op.log", "op.settlement"}
    times = [m["event_time"] for m in msgs]
    assert times == sorted(times)
    # キーごとに、行の順序がそのまま。ファイルは途中にほかのファイルが割り込まない
    by_key = {}
    for m in msgs:
        by_key.setdefault((m["topic"], m["key"]), []).append(int(m["headers"]["line_no"]))
    lines = {f["name"]: f["lines"] for f in small.files}
    for f in small.files:
        topic = "op.usage.csv" if f["fmt"] == "csv" else "op.usage.fw"
        assert by_key[(topic, f["name"])] == list(range(1, len(f["lines"]) + 1))
    for (topic, key), nos in by_key.items():
        if topic != "op.settlement":  # 精算はキーが相手先なので、ファイルごとに 1 から始まる
            assert nos == sorted(nos) and nos[0] >= 1
    sample = next(m for m in msgs if m["topic"] == "op.usage.fw" and m["headers"]["line_no"] == "2")
    assert lines[sample["key"]][1] == sample["value"]
    # キーは取り決めどおり
    rc = next(m for m in msgs if m["topic"] == "op.recharge")
    assert json.loads(rc["value"])["msisdn"] == rc["key"]
    lg = next(m for m in msgs if m["topic"] == "op.log")
    assert f"host={lg['key']} " in lg["value"]
    st = next(m for m in msgs if m["topic"] == "op.settlement")
    assert st["value"].split(",")[2] == st["key"] and st["headers"]["line_no"] == "1"
    # 利用ファイルは created_utc の時刻に出る
    u = next(m for m in msgs if m["topic"] == "op.usage.csv" and m["headers"]["line_no"] == "1")
    assert u["value"].split(",")[4] == u["event_time"]


def test_from_until_split_the_stream(small, tmp_path):
    cut = small.gt["window"]["clean_until"]
    _, everything = _run(small, tmp_path, "all.jsonl")
    _, first = _run(small, tmp_path, "a.jsonl", None, to_epoch(cut))
    _, second = _run(small, tmp_path, "b.jsonl", to_epoch(cut), None)
    assert first and second and first + second == everything
    assert all(m["event_time"] < cut for m in first) and all(m["event_time"] >= cut for m in second)
    # ふだんの10日分には、インシデントの印がひとつもない
    assert not any("INC-GT-" in m["value"] for m in first)


def test_cli_dry_run(small, tmp_path, capsys):
    out = tmp_path / "cli.jsonl"
    main(["--data", str(small.out), "--max", "--from", "2026-12-12", "--until", "2026-12-12T06:00:00Z", "--dry-run", str(out)])
    res = json.loads(capsys.readouterr().out)
    assert res["sent"] == len(out.read_text(encoding="utf-8").splitlines()) > 0 and res["errors"] == 0


def test_speed_paces_by_event_time(small):
    slept = []

    class Null:
        sent = errors = 0

        def send(self, *a):
            self.sent += 1

        def close(self):
            pass

    replay(load_batches(small.out), Null(), 3600.0, to_epoch("2026-12-01"), to_epoch("2026-12-01T06:00:00Z"), sleep=slept.append)
    assert slept and max(slept) <= 6.5  # 6時間分を 1秒=1時間で流す


def _broker() -> str | None:
    addr = os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092")
    host, _, port = addr.partition(":")
    try:
        socket.create_connection((host, int(port or 9092)), timeout=1).close()
        return addr
    except OSError:
        return None


@pytest.mark.kafka
def test_emit_to_real_kafka(small, tmp_path, capsys):
    """実物のブローカーに流し、読み戻して、件数・順序・ヘッダを確かめる。トピックは試験用の接頭辞つき。"""
    bootstrap = _broker()
    if bootstrap is None:
        pytest.skip("Kafka が動いていない")
    from confluent_kafka import Consumer

    prefix = f"opsimtest.{uuid.uuid4().hex[:8]}."
    args = ["--bootstrap", bootstrap, "--data", str(small.out), "--max", "--topic-prefix", prefix,
            "--from", "2026-12-11", "--until", "2026-12-11T12:00:00Z"]
    main(args)
    sent = json.loads(capsys.readouterr().out)
    assert sent["errors"] == 0 and sent["sent"] > 500
    _, expected = _run(small, tmp_path, "exp.jsonl", to_epoch("2026-12-11"), to_epoch("2026-12-11T12:00:00Z"))

    c = Consumer({"bootstrap.servers": bootstrap, "group.id": prefix, "auto.offset.reset": "earliest", "enable.auto.commit": False})
    c.subscribe([prefix + t for t in ("op.usage.csv", "op.usage.fw", "op.recharge", "op.log", "op.settlement")])
    got, idle = [], 0
    while len(got) < sent["sent"] and idle < 30:
        m = c.poll(1.0)
        if m is None or m.error():
            idle += 1
            continue
        idle = 0
        got.append((m.topic()[len(prefix):], m.key().decode(), dict(m.headers())["line_no"].decode(), m.value().decode("utf-8"), m.partition(), m.offset()))
    c.close()
    assert len(got) == sent["sent"] == len(expected)
    assert sorted((t, k, n, v) for t, k, n, v, _, _ in got) == sorted((m["topic"], m["key"], m["headers"]["line_no"], m["value"]) for m in expected)
    # 同じキーは同じパーティションに入り、行の順に並ぶ
    per_key = {}
    for t, k, n, _, part, off in sorted(got, key=lambda g: (g[0], g[4], g[5])):
        per_key.setdefault((t, k), []).append((part, int(n)))
    for (t, k), rows in per_key.items():
        assert len({p for p, _ in rows}) == 1
        if t.startswith("op.usage") or t == "op.settlement":
            assert [n for _, n in rows] == list(range(1, len(rows) + 1))
