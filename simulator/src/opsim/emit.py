"""作ったデータセット(過去の14日)を、出来事の時刻の順に届ける。

    uv run python -m opsim.emit --bootstrap localhost:9092 [--speed N | --max]
        [--from <ts>] [--until <ts>] [--inbox <dir>] [--dry-run <jsonl>]

届け方は本物に合わせる(`docs/contracts.md` 4章):
- 利用ファイルは `created_utc` の時刻に、受け取る側の inbox(`--inbox`)に置く(`opsim.landing`)。
- 精算ファイルは、利用日の翌日 02:00 UTC に inbox に置く。
- ファイルの時刻(mtime)は、置いた(届いた)その時刻にする。速く再生しても、届いた時刻は事業者側の時刻のまま。
  拾って `op.usage.*` `op.settlement` に入れるのは受け取る側(`racopilot.collector`)で、ファイルの時刻を届いた時刻にする。
- チャージは `timestamp`、ログは行頭の時刻に、1件ずつ Kafka の `op.recharge` `op.log` に流す(ファイルを流しながら読む)。キーは msisdn、
  ホスト名。Kafka の記録の時刻を、その時刻にする。ヘッダ `line_no`(元のファイルの中の行番号、1始まり)。
- `--from` 以上 `--until` 未満だけを流せる(段階に分けて再生するため)。
- `--dry-run` は Kafka に送らず、送るはずのメッセージをそのまま JSONL に書く(ファイルは inbox に置く)。
"""

from __future__ import annotations

import argparse
import heapq
import json
import sys
import time
from pathlib import Path
from typing import Iterable, Iterator

from .common import SETTLEMENT_DELAY_S, resolve, to_epoch, ts
from .landing import Inbox

TOPICS = ("op.recharge", "op.log")  # 1件ずつ流すもの


def _read_lines(path: Path) -> list[str]:
    return path.read_bytes().decode("utf-8").splitlines()


def _first_line(path: Path) -> str:
    with open(path, "rb") as f:
        return f.readline().decode("utf-8").rstrip("\r\n")


def _stream(path: Path, order: int, topic: str, when_key, key_of) -> Iterator[tuple]:
    """時刻の順に書かれた1行1件のファイルを、1行ずつ読む。"""
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.rstrip("\n")
            yield (when_key(line), order, ("kafka", topic), key_of(line), [(n, line)])


def _recharge_when(line: str) -> int:
    return to_epoch(json.loads(line)["timestamp"])


def _recharge_key(line: str) -> str:
    return json.loads(line)["msisdn"]


def _log_when(line: str) -> int:
    return to_epoch(line.partition(" ")[0])


def _log_key(line: str) -> str:
    return line.partition(" ")[2].split(" ", 1)[0].removeprefix("host=")


class _Lazy:
    """ファイルの行を、送る時に初めて読む(全部をメモリに載せない)。"""

    def __init__(self, path: Path):
        self.path = path

    def __iter__(self):
        return iter(_read_lines(self.path))


def load_batches(data_dir: Path) -> Iterator[tuple]:
    """→ (時刻, 並べ替え用の番号, 届け先, 名前かキー, 行) を時刻の順に、流しながら。

    届け先は ("file", 種類, 装置) か ("kafka", トピック)。ファイルの行は文字列の並び、Kafka の行は [(line_no, 値)]。
    チャージ(recharges.jsonl)とログ(logs.txt)は時刻の順に書かれている(`opsim.generate`)。
    """
    files = []
    for path in (data_dir / "usage").glob("*/*"):
        head = _first_line(path)
        created = head.split(",")[4] if path.suffix == ".csv" else head[87:107].strip()
        files.append((to_epoch(created), 1, ("file", "usage", path.parent.name), path.name, path))
    for path in (data_dir / "settlement").glob("STL_*.csv"):
        usage_date = _first_line(path).split(",")[3]
        files.append((to_epoch(usage_date) + SETTLEMENT_DELAY_S, 3, ("file", "settlement", ""), path.name, path))
    files.sort(key=lambda b: (b[0], b[1], b[3]))
    file_batches = ((w, o, d, k, _Lazy(p)) for w, o, d, k, p in files)
    streams = [
        file_batches,
        _stream(data_dir / "recharges.jsonl", 0, "op.recharge", _recharge_when, _recharge_key),
        _stream(data_dir / "logs.txt", 2, "op.log", _log_when, _log_key),
    ]
    return heapq.merge(*streams, key=lambda b: (b[0], b[1], b[3]))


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


def replay(batches, sink, inbox, speed: float | None, t_from: int | None, t_until: int | None, sleep=time.sleep,
           topic_prefix: str = "") -> dict:
    """speed は「現実の1秒で進めるデータの秒数」。None なら待たない。"""
    first = None
    wall0 = time.monotonic()
    per_topic: dict[str, int] = {}
    files = 0
    for when, _, dest, key, lines in batches:
        if (t_from is not None and when < t_from) or (t_until is not None and when >= t_until):
            continue
        if first is None:
            first = when
        if speed:
            wait = (when - first) / speed - (time.monotonic() - wall0)
            if wait > 0:
                sleep(wait)
        if dest[0] == "file":
            inbox.put(dest[1], key, list(lines), when, sub=dest[2])
            files += 1
            continue
        topic = topic_prefix + dest[1]
        for line_no, value in lines:
            sink.send(when, topic, key, line_no, value)
            per_topic[topic] = per_topic.get(topic, 0) + 1
    sink.close()
    return {"sent": sink.sent, "errors": sink.errors, "per_topic": per_topic, "files": files,
            "seconds": round(time.monotonic() - wall0, 2)}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="作ったデータ(過去の14日)を届ける")
    ap.add_argument("--bootstrap", default="localhost:9092")
    ap.add_argument("--data", default="data/generated")
    ap.add_argument("--inbox", default="data/runtime/inbox", help="受け取る側の受け口(利用記録と精算のファイルを置く)")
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
    t_from = to_epoch(a.t_from) if a.t_from else None
    t_until = to_epoch(a.t_until) if a.t_until else None
    if a.dry_run:
        sink = JsonlSink(resolve(a.dry_run))
    else:
        created = ensure_topics(a.bootstrap, a.partitions, [a.topic_prefix + t for t in TOPICS])
        if created:
            print(f"created topics: {', '.join(created)}", file=sys.stderr)
        sink = KafkaSink(a.bootstrap)
    result = replay(batches, sink, Inbox(resolve(a.inbox)), None if a.max else a.speed, t_from, t_until,
                    topic_prefix=a.topic_prefix)
    print(json.dumps(result))
    if result["errors"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
