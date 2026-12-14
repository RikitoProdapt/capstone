"""送出(過去の14日)。ファイルは inbox に置き、チャージとログは Kafka に流す。
Kafka なしの確認(--dry-run)と、ブローカーがあるときだけ走る実物の確認。"""

from __future__ import annotations

import json
import os
import socket
import uuid

import pytest

from opsim.common import to_epoch
from opsim.emit import JsonlSink, load_batches, main, replay
from opsim.landing import Inbox


def _run(ds, tmp_path, name, t_from=None, t_until=None):
    out = tmp_path / name
    inbox = tmp_path / f"{name}.inbox"
    res = replay(load_batches(ds.out), JsonlSink(out), Inbox(inbox), None, t_from, t_until)
    return res, [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()], inbox


def _placed(inbox):
    """inbox の完成したファイル → (種類, 名前) → (中身, ファイルの時刻)"""
    out = {}
    for p in inbox.rglob("*"):
        if p.is_file():
            assert not p.name.startswith(".")  # 書きかけの名前が残らない
            out[(p.relative_to(inbox).parts[0], p.name)] = (p.read_text(encoding="utf-8"), int(p.stat().st_mtime), p)
    return out


def test_dry_run_files_to_inbox_and_streams_to_kafka(small, tmp_path):
    res, msgs, inbox = _run(small, tmp_path, "all.jsonl")
    assert res["sent"] == len(msgs) == len(small.recharges) + len(small.log_lines)
    assert set(res["per_topic"]) == {"op.recharge", "op.log"}
    times = [m["event_time"] for m in msgs]
    assert times == sorted(times)
    rc = next(m for m in msgs if m["topic"] == "op.recharge")
    assert json.loads(rc["value"])["msisdn"] == rc["key"]
    lg = next(m for m in msgs if m["topic"] == "op.log")
    assert f"host={lg['key']} " in lg["value"]
    # 利用ファイルは、元のファイルと同じ中身で、装置ごとの場所に、created_utc の時刻で置く
    placed = _placed(inbox)
    stl = sorted((small.out / "settlement").glob("*.csv"))
    assert res["files"] == len(placed) == len(small.files) + len(stl)
    for f in small.files:
        text, mtime, path = placed[("usage", f["name"])]
        assert text == f["path"].read_text(encoding="utf-8")
        assert path.parent.name == f["header"]["ne_host"].split(".")[0]
        assert mtime == to_epoch(f["header"]["created_utc"])
    # 精算ファイルは利用日の翌日 02:00
    for p in stl:
        text, mtime, _ = placed[("settlement", p.name)]
        assert text == p.read_text(encoding="utf-8")
        assert mtime == to_epoch(text.splitlines()[0].split(",")[3]) + 26 * 3600


def test_from_until_split_the_stream(small, tmp_path):
    cut = small.gt["window"]["clean_until"]
    _, everything, all_in = _run(small, tmp_path, "all.jsonl")
    _, first, a_in = _run(small, tmp_path, "a.jsonl", None, to_epoch(cut))
    _, second, b_in = _run(small, tmp_path, "b.jsonl", to_epoch(cut), None)
    assert first and second and first + second == everything
    assert all(m["event_time"] < cut for m in first) and all(m["event_time"] >= cut for m in second)
    a, b = _placed(a_in), _placed(b_in)
    assert a and b and not set(a) & set(b) and set(a) | set(b) == set(_placed(all_in))
    assert all(m < to_epoch(cut) for _, m, _ in a.values())
    # ふだんの10日分には、インシデントのラベルがひとつもない
    assert not any("INC-GT-" in t for t, _, _ in a.values())


def test_cli_dry_run(small, tmp_path, capsys):
    out = tmp_path / "cli.jsonl"
    main(["--data", str(small.out), "--max", "--from", "2026-12-12", "--until", "2026-12-12T06:00:00Z", "--dry-run", str(out),
          "--inbox", str(tmp_path / "inbox")])
    res = json.loads(capsys.readouterr().out)
    assert res["sent"] == len(out.read_text(encoding="utf-8").splitlines()) > 0 and res["errors"] == 0
    assert res["files"] == len(_placed(tmp_path / "inbox")) > 0


def test_speed_paces_by_event_time(small, tmp_path):
    slept = []

    class Null:
        sent = errors = 0

        def send(self, *a):
            self.sent += 1

        def close(self):
            pass

    replay(load_batches(small.out), Null(), Inbox(tmp_path), 3600.0, to_epoch("2026-12-01"),
           to_epoch("2026-12-01T06:00:00Z"), sleep=slept.append)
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
    main(["--bootstrap", bootstrap, "--data", str(small.out), "--max", "--topic-prefix", prefix, "--inbox", str(tmp_path / "in"),
          "--from", "2026-12-11", "--until", "2026-12-11T12:00:00Z"])
    sent = json.loads(capsys.readouterr().out)
    assert sent["errors"] == 0 and sent["sent"] > 100
    _, expected, _ = _run(small, tmp_path, "exp.jsonl", to_epoch("2026-12-11"), to_epoch("2026-12-11T12:00:00Z"))

    c = Consumer({"bootstrap.servers": bootstrap, "group.id": prefix, "auto.offset.reset": "earliest", "enable.auto.commit": False})
    c.subscribe([prefix + t for t in ("op.recharge", "op.log")])
    got, idle = [], 0
    while len(got) < sent["sent"] and idle < 30:
        m = c.poll(1.0)
        if m is None or m.error():
            idle += 1
            continue
        idle = 0
        got.append((m.topic()[len(prefix):], m.key().decode(), dict(m.headers())["line_no"].decode(), m.value().decode("utf-8"),
                    m.timestamp()[1]))
    c.close()
    assert len(got) == sent["sent"] == len(expected)
    assert sorted(g[:4] for g in got) == sorted((m["topic"], m["key"], m["headers"]["line_no"], m["value"]) for m in expected)
    when = {(m["topic"], m["key"], m["headers"]["line_no"]): to_epoch(m["event_time"]) * 1000 for m in expected}
    assert all(when[g[:3]] == g[4] for g in got)  # 記録の時刻は出来事の時刻
