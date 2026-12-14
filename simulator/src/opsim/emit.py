"""作ったデータを Kafka の `op.*` に、出来事の時刻の順に流す。

    uv run python -m opsim.emit --bootstrap localhost:9092 [--speed N | --max]
        [--from <ts>] [--until <ts>] [--dry-run <jsonl>]

- 利用ファイルは `created_utc` の時刻に、1ファイルをまとめて(行の順に)流す。キーはファイル名。
- チャージは `timestamp`、ログは行頭の時刻。キーは msisdn、ホスト名。
- 精算ファイルは利用日の翌日 02:00 UTC。キーは partner_id。
- どのメッセージにも、Kafka の記録の時刻として着地した時刻(上の時刻)を付ける。速く再生しても、
  届いた時刻は事業者側の時刻のままになる。
- どのメッセージにもヘッダ `line_no`(元のファイルの中の行番号、1始まり)を付ける。
- `--from` 以上 `--until` 未満だけを流せる(段階に分けて再生するため)。
- `--dry-run` は Kafka に送らず、送るはずのメッセージをそのまま JSONL に書く。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Iterable, Iterator

from .common import SETTLEMENT_DELAY_S, resolve, to_epoch, ts

TOPICS = ("op.usage.csv", "op.usage.fw", "op.recharge", "op.log", "op.settlement")


def _read_lines(path: Path) -> list[str]:
    return path.read_bytes().decode("utf-8").splitlines()


def load_batches(data_dir: Path) -> list[tuple[int, int, str, str, list[tuple[int, str]]]]:
    """→ [(時刻, 並べ替え用の番号, トピック, キー, [(line_no, 値)])] を時刻の順に。"""
    batches = []
    for path in sorted((data_dir / "usage").glob("*/*")):
        lines = _read_lines(path)
        if path.suffix == ".csv":
            created = lines[0].split(",")[4]
            topic = "op.usage.csv"
        else:
            created = lines[0][87:107].strip()
            topic = "op.usage.fw"
        batches.append((to_epoch(created), 1, topic, path.name, list(enumerate(lines, 1))))
    for n, line in enumerate(_read_lines(data_dir / "recharges.jsonl"), 1):
        d = json.loads(line)
        batches.append((to_epoch(d["timestamp"]), 0, "op.recharge", d["msisdn"], [(n, line)]))
    for n, line in enumerate(_read_lines(data_dir / "logs.txt"), 1):
        when, _, rest = line.partition(" ")
        host = rest.split(" ", 1)[0].removeprefix("host=")
        batches.append((to_epoch(when), 2, "op.log", host, [(n, line)]))
    for path in sorted((data_dir / "settlement").glob("STL_*.csv")):
        lines = _read_lines(path)
        _, _, partner, usage_date = lines[0].split(",")
        batches.append((to_epoch(usage_date) + SETTLEMENT_DELAY_S, 3, "op.settlement", partner, list(enumerate(lines, 1))))
    batches.sort(key=lambda b: (b[0], b[1], b[3]))
    return batches


def messages(batches: Iterable, t_from: int | None, t_until: int | None) -> Iterator[tuple[int, str, str, int, str]]:
    """→ (時刻, トピック, キー, line_no, 値)"""
    for when, _, topic, key, lines in batches:
        if (t_from is not None and when < t_from) or (t_until is not None and when >= t_until):
            continue
        for line_no, value in lines:
            yield when, topic, key, line_no, value


def ensure_topics(bootstrap: str, partitions: int, topics: Iterable[str] = TOPICS) -> list[str]:
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": bootstrap})
    existing = set(admin.list_topics(timeout=10).topics)
    new = [NewTopic(t, num_partitions=partitions, replication_factor=1) for t in topics if t not in existing]
    created = []
    for topic, fut in admin.create_topics(new).items() if new else ():
        try:
            fut.result(timeout=30)
            created.append(topic)
        except Exception as e:  # ほかの人が同時に作った場合は気にしない
            if "TOPIC_ALREADY_EXISTS" not in str(e):
                raise
    return created


class KafkaSink:
    """冪等なプロデューサ。同じキーは同じパーティションに入るので、ファイルの中の順序が保たれる。"""

    def __init__(self, bootstrap: str, extra: dict | None = None):
        from confluent_kafka import Producer

        self.errors = 0
        self.sent = 0
        self.producer = Producer(
            {
                "bootstrap.servers": bootstrap,
                "enable.idempotence": True,
                "acks": "all",
                "linger.ms": 20,
                "client.id": "opsim-emit",
                **(extra or {}),
            }
        )

    def _done(self, err, _msg) -> None:
        if err is not None:
            self.errors += 1

    def send(self, when: int, topic: str, key: str, line_no: int, value: str) -> None:
        while True:
            try:
                self.producer.produce(
                    topic, key=key.encode(), value=value.encode("utf-8"),
                    headers=[("line_no", str(line_no).encode())], on_delivery=self._done,
                    timestamp=when * 1000,      # 事業者側で着地した時刻。取り込みは、これを届いた時刻にする
                )
                break
            except BufferError:
                self.producer.poll(0.5)
        self.sent += 1
        self.producer.poll(0)

    def close(self) -> None:
        self.producer.flush(60)


class JsonlSink:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(path, "w", encoding="utf-8", newline="\n")
        self.sent = 0
        self.errors = 0

    def send(self, when: int, topic: str, key: str, line_no: int, value: str) -> None:
        self.f.write(
            json.dumps(
                {"topic": topic, "key": key, "headers": {"line_no": str(line_no)}, "value": value, "event_time": ts(when)},
                ensure_ascii=False,
            )
            + "\n"
        )
        self.sent += 1

    def close(self) -> None:
        self.f.close()


def replay(batches, sink, speed: float | None, t_from: int | None, t_until: int | None, sleep=time.sleep) -> dict:
    """speed は「現実の1秒で進めるデータの秒数」。None なら待たない。"""
    first = None
    wall0 = time.monotonic()
    per_topic: dict[str, int] = {}
    for when, topic, key, line_no, value in messages(batches, t_from, t_until):
        if first is None:
            first = when
        if speed:
            wait = (when - first) / speed - (time.monotonic() - wall0)
            if wait > 0:
                sleep(wait)
        sink.send(when, topic, key, line_no, value)
        per_topic[topic] = per_topic.get(topic, 0) + 1
    sink.close()
    return {"sent": sink.sent, "errors": sink.errors, "per_topic": per_topic, "seconds": round(time.monotonic() - wall0, 2)}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="作ったデータを op.* に流す")
    ap.add_argument("--bootstrap", default="localhost:9092")
    ap.add_argument("--data", default="data/generated")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--speed", type=float, default=3600.0, help="現実の1秒で進めるデータの秒数(既定 3600 = 1秒で1時間)")
    g.add_argument("--max", action="store_true", help="待たずに流す")
    ap.add_argument("--from", dest="t_from", default=None, help="この時刻以上(YYYY-MM-DDTHH:MM:SSZ か YYYY-MM-DD)")
    ap.add_argument("--until", dest="t_until", default=None, help="この時刻未満")
    ap.add_argument("--partitions", type=int, default=3, help="トピックを作るときのパーティション数")
    ap.add_argument("--dry-run", default=None, metavar="JSONL", help="Kafka に送らず、メッセージをこのファイルに書く")
    ap.add_argument("--topic-prefix", default="", help="トピック名の前に付ける文字列(試験でほかの人のトピックを汚さないため)")
    a = ap.parse_args(argv)

    batches = load_batches(resolve(a.data))
    if a.topic_prefix:
        batches = [(w, o, a.topic_prefix + t, k, lines) for w, o, t, k, lines in batches]
    t_from = to_epoch(a.t_from) if a.t_from else None
    t_until = to_epoch(a.t_until) if a.t_until else None
    if a.dry_run:
        sink = JsonlSink(resolve(a.dry_run))
    else:
        created = ensure_topics(a.bootstrap, a.partitions, [a.topic_prefix + t for t in TOPICS])
        if created:
            print(f"created topics: {', '.join(created)}", file=sys.stderr)
        sink = KafkaSink(a.bootstrap)
    result = replay(batches, sink, None if a.max else a.speed, t_from, t_until)
    print(json.dumps(result))
    if result["errors"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
