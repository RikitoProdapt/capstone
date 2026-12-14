"""Kafka から読む薄い輪。中身は core.apply_batch。

この輪は、この PC の Kafka につないで `racopilot.local` から動かした(14日分を一度に流した1回)。
ただし下の「検知をまとめて呼ぶ」部分を入れた後は、Kafka につないでは動かしていない【未検証】。同じ部分を、
Kafka から写し取った同じ入力で `tests/data_real_run_test.py` が通している。

- `isolation.level=read_committed`:Flink が確定した記録だけを読む。
- 自動コミットは切る。置き場に入れ終わってから、同期でオフセットを進める。
  途中で落ちたら同じ束をもう一度読むが、ID で重複を除くので結果は変わらない。
- 利用記録が入ったら程度側の検知を、アラームが変わったら「まとめる」処理を呼ぶ(記録の到着がきっかけ。時計では起こさない)。

## 検知をまとめて呼ぶ(`Detection`)

検知は束ごとには呼ばない。溜まった記録を読んでいる間は、束ごとに検知しても、次の束ですぐ古くなる結果を
作り直すだけになる(14日分を一度に流したとき、3万件のアラームを入れるのに、束ごとの「まとめる」で6分かかった)。
呼ぶのは、追いついたとき(読める記録がもう無い、または束が満杯でなかった)だけ。追いつく前の置き場で検知すると、
取り込み終われば存在しないインシデントを作っては消すことになる(実際の流れで、1回の取り込みの間に 95 個)。
人が決める間隔や件数は無い。検知には、その間に入った利用記録の時間帯をまとめて渡す。
追いつけない状態が続く間は、検知は動かない。その遅れは `pipeline_progress` で見える。
"""
from __future__ import annotations

import inspect
import logging
import threading
import time
from datetime import datetime
from typing import Any, Callable

from ..analytics import AnalyticsStore
from .core import TOPICS, BatchResult, Message, apply_batch

log = logging.getLogger(__name__)
Hook = Callable[..., object]


def default_hooks() -> tuple[Hook, Hook]:
    from ..detector import on_alarms_changed, on_usage_arrived

    return on_usage_arrived, on_alarms_changed


class Detection:
    """入った記録を覚えておき、検知をまとめて呼ぶ。"""

    def __init__(self, store: AnalyticsStore, pg_dsn: str, on_usage: Hook | None, on_alarms: Hook | None):
        self.store, self.pg_dsn, self.on_usage, self.on_alarms = store, pg_dsn, on_usage, on_alarms
        self._takes_touched = on_usage is not None and "touched" in inspect.signature(on_usage).parameters
        self.hours: set[datetime] = set()
        self.usage = False
        self.alarms = False
        self.ingest_seconds = 0.0           # 前回の検知の後、取り込みに使った時間
        self.last_seconds = 0.0             # 前回の検知にかかった時間
        self.runs = 0

    def note(self, result: BatchResult, ingest_seconds: float = 0.0) -> None:
        self.usage = self.usage or result.usage_arrived
        self.hours |= result.usage_hours
        self.alarms = self.alarms or bool(result.alarm_ids)
        self.ingest_seconds += ingest_seconds

    def due(self, caught_up: bool) -> bool:
        """検知を呼ぶのは、届いている分を取り込み終えたときだけ。

        たまった分を取り込んでいる途中の置き場は、途中の姿でしかない(後の束で消えるアラームがまだ開いている、
        過去の日の記録がまだ入っていない)。そこで検知を動かすと、取り込み終われば存在しないインシデントを作っては
        消すことになる。だから、追いつくまで待つ。追いつけない状態が続くと検知は動かない(その遅れは
        `pipeline_progress` に出る。取り込みが追いつかないこと自体が、先に直す障害)。
        """
        return bool(caught_up and (self.usage or self.alarms))

    def run(self) -> None:
        """検知を呼ぶ。検知の失敗で取り込みを止めない(次の到着でもう一度動く)。"""
        started = time.perf_counter()
        usage, alarms, hours = self.usage, self.alarms, self.hours
        self.usage, self.alarms, self.hours, self.ingest_seconds = False, False, set(), 0.0
        try:
            if usage and self.on_usage is not None:     # 程度側。場所が変われば、この中で「まとめる」も動く
                out: Any = (self.on_usage(self.store, self.pg_dsn, touched=hours) if self._takes_touched
                            else self.on_usage(self.store, self.pg_dsn))
                if isinstance(out, dict) and out.get("changed"):
                    alarms = False                      # いま、まとめ直したばかり
            if alarms and self.on_alarms is not None:
                self.on_alarms(self.store, self.pg_dsn)
        except Exception as exc:  # noqa: BLE001
            log.error("detector failed after batch: %s", type(exc).__name__)
        self.last_seconds = time.perf_counter() - started
        self.runs += 1


def after_batch(result: BatchResult, store: AnalyticsStore, pg_dsn: str, on_usage: Hook | None,
                on_alarms: Hook | None) -> None:
    """1つの束のすぐ後に検知を呼ぶ(テストとこの PC 用。Kafka の輪は `Detection` でまとめて呼ぶ)。"""
    detection = Detection(store, pg_dsn, on_usage, on_alarms)
    detection.note(result)
    if detection.due(caught_up=True):
        detection.run()


def run(bootstrap: str, store: AnalyticsStore, pg_dsn: str, *, group_id: str = "racopilot-loader",
        on_usage: Hook | None = None, on_alarms: Hook | None = None, stop: threading.Event | None = None,
        max_batch: int = 2000) -> None:
    from confluent_kafka import Consumer

    if on_usage is None and on_alarms is None:
        on_usage, on_alarms = default_hooks()
    consumer = Consumer({
        "bootstrap.servers": bootstrap, "group.id": group_id, "isolation.level": "read_committed",
        "enable.auto.commit": False, "auto.offset.reset": "earliest",
    })
    consumer.subscribe(list(TOPICS))
    stop = stop or threading.Event()
    detection = Detection(store, pg_dsn, on_usage, on_alarms)
    try:
        while not stop.is_set():
            polled = consumer.consume(num_messages=max_batch, timeout=1.0)
            batch = [Message(m.topic(), m.value(), m.key().decode("utf-8", "replace") if m.key() else None)
                     for m in polled if m.error() is None]
            if batch:
                started = time.perf_counter()
                result = apply_batch(batch, store, pg_dsn)      # 例外ならオフセットを進めずに落ちる(再起動で読み直す)
                consumer.commit(asynchronous=False)
                detection.note(result, time.perf_counter() - started)
            if detection.due(caught_up=len(polled) < max_batch):
                detection.run()
    finally:
        consumer.close()


def main() -> None:
    from ..analytics import open_store
    from ..config import Settings

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    store = open_store(settings.analytics_url)
    store.ensure_schema()
    run(settings.kafka_bootstrap, store, settings.pg_dsn)
