"""Kafka の `ra.*` を、届いた順のまま1つのファイルに写し取る。写したものを同じ順で読み直す。

使い道は2つ。(1) 実際に流した1回分を、Kafka を起こさずに loader と検知へもう一度通して確かめる
(`tests/data_real_run_test.py`)。(2) 取り込みの速さを、同じ入力で測り直す。

    uv run python -m racopilot.loader.record [出力先]      # 既定は data/runtime/ra_stream.jsonl.gz

- 自分専用の consumer group で先頭から読み、読み始めた時点の末尾まで来たら終わる。オフセットは進めない。
- 1行 = 1メッセージ。`{"t": トピック, "p": パーティション, "o": オフセット, "ts": Kafka の時刻(ms), "k": キー, "v": 値}`。
- 中身はマスク済みの記録だけ(`ra.*`)。評価専用の `eval.label` は写さない。
- 読み直すときは Kafka の時刻の順(同じ時刻ならトピック・パーティション・オフセットの順)に並べる。
  パーティションをまたいだ本当の到着順は Kafka には残らないので、書き込まれた時刻で代える。
"""
from __future__ import annotations

import gzip
import json
import sys
import uuid
from pathlib import Path
from typing import Iterator

from .core import TOPICS, Message

DEFAULT_PATH = Path(__file__).resolve().parents[4] / "data" / "runtime" / "ra_stream.jsonl.gz"


def record(bootstrap: str, out: Path, topics: tuple[str, ...] = TOPICS) -> dict[str, int]:
    from confluent_kafka import Consumer, TopicPartition

    consumer = Consumer({"bootstrap.servers": bootstrap, "group.id": f"racopilot-record-{uuid.uuid4().hex[:8]}",
                         "isolation.level": "read_committed", "enable.auto.commit": False,
                         "auto.offset.reset": "earliest"})
    counts: dict[str, int] = {}
    try:
        meta = consumer.list_topics(timeout=10)
        parts = [TopicPartition(t, p) for t in topics if t in meta.topics for p in meta.topics[t].partitions]
        ends = {}
        for tp in parts:
            low, high = consumer.get_watermark_offsets(tp, timeout=10)
            if high > low:
                ends[(tp.topic, tp.partition)] = high
        consumer.assign([TopicPartition(t, p, 0) for (t, p) in ends])
        out.parent.mkdir(parents=True, exist_ok=True)
        idle = 0
        with gzip.open(out, "wt", encoding="utf-8", newline="\n") as f:
            while ends and idle < 10:
                polled = consumer.consume(num_messages=5000, timeout=2.0)
                idle = 0 if polled else idle + 1
                for m in polled:
                    if m.error() is not None:
                        continue
                    key = (m.topic(), m.partition())
                    f.write(json.dumps({"t": m.topic(), "p": m.partition(), "o": m.offset(), "ts": m.timestamp()[1],
                                        "k": m.key().decode("utf-8", "replace") if m.key() else None,
                                        "v": m.value().decode("utf-8")}, ensure_ascii=False) + "\n")
                    counts[m.topic()] = counts.get(m.topic(), 0) + 1
                for key in list(ends):
                    # 末尾の手前にトランザクションのマーカー(記録ではないオフセット)が入ることがあるので、位置で終わりを判定する
                    position = consumer.position([TopicPartition(*key)])[0].offset
                    if position >= ends[key]:
                        del ends[key]
    finally:
        consumer.close()
    return counts


def replay(path: Path = DEFAULT_PATH) -> Iterator[Message]:
    """写し取ったものを、Kafka の時刻の順に返す。"""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        lines = [json.loads(line) for line in f]
    lines.sort(key=lambda r: (r["ts"], r["t"], r["p"], r["o"]))
    for r in lines:
        yield Message(r["t"], r["v"].encode("utf-8"), r["k"])


def main() -> None:
    from ..config import Settings

    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PATH
    counts = record(Settings.from_env().kafka_bootstrap, out)
    print(json.dumps({"file": str(out), "messages": counts}, ensure_ascii=False))


if __name__ == "__main__":
    main()
