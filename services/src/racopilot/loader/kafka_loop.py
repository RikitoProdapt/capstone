"""Kafka から読む薄い輪。中身は core.apply_batch。

【未検証】この輪は Kafka につないで動かしていない(テストは apply_batch に束を直接渡している)。

- `isolation.level=read_committed`:Flink が確定した記録だけを読む。
- 自動コミットは切る。置き場に入れ終わってから、同期でオフセットを進める。
  途中で落ちたら同じ束をもう一度読むが、ID で重複を除くので結果は変わらない。
- 利用記録が入ったら程度側の検知を、アラームが変わったら「まとめる」処理を呼ぶ(記録の到着がきっかけ。時計では起こさない)。
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from ..analytics import AnalyticsStore
from .core import TOPICS, BatchResult, Message, apply_batch

log = logging.getLogger(__name__)
Hook = Callable[[AnalyticsStore, str], object]


def default_hooks() -> tuple[Hook, Hook]:
    from ..detector import on_alarms_changed, on_usage_arrived

    return on_usage_arrived, on_alarms_changed


def after_batch(result: BatchResult, store: AnalyticsStore, pg_dsn: str, on_usage: Hook | None,
                on_alarms: Hook | None) -> None:
    """検知を呼ぶ。検知の失敗で取り込みを止めない(次の到着でもう一度動く)。"""
    try:
        if result.usage_arrived and on_usage is not None:
            on_usage(store, pg_dsn)             # 程度側。場所が変われば、この中で「まとめる」も動く
        if result.alarm_ids and on_alarms is not None:
            on_alarms(store, pg_dsn)
    except Exception as exc:  # noqa: BLE001
        log.error("detector failed after batch: %s", type(exc).__name__)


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
    try:
        while not stop.is_set():
            polled = consumer.consume(num_messages=max_batch, timeout=1.0)
            batch = [Message(m.topic(), m.value(), m.key().decode("utf-8", "replace") if m.key() else None)
                     for m in polled if m.error() is None]
            if not batch:
                continue
            result = apply_batch(batch, store, pg_dsn)      # 例外ならオフセットを進めずに落ちる(再起動で読み直す)
            consumer.commit(asynchronous=False)
            after_batch(result, store, pg_dsn, on_usage, on_alarms)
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
