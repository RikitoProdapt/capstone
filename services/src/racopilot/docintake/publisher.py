"""Kafka に出すインターフェース。テストでは `ListPublisher` を差し込む(Kafka なしで動かすため)。"""
from __future__ import annotations

import json
from typing import Any, Protocol


class Publisher(Protocol):
    def publish(self, topic: str, key: str, value: dict[str, Any]) -> None: ...

    def flush(self) -> None: ...


class ListPublisher:
    """出したものを覚えておくだけ。"""

    def __init__(self) -> None:
        self.messages: list[tuple[str, str, dict[str, Any]]] = []

    def publish(self, topic: str, key: str, value: dict[str, Any]) -> None:
        self.messages.append((topic, key, json.loads(json.dumps(value))))

    def flush(self) -> None:
        pass


class KafkaPublisher:
    """confluent-kafka の Producer。【未検証】この実装は Kafka につないで動かしていない。"""

    def __init__(self, bootstrap: str):
        from confluent_kafka import Producer

        self._producer = Producer({"bootstrap.servers": bootstrap, "enable.idempotence": True, "acks": "all"})
        self._failed = 0

    def _done(self, err: Any, _msg: Any) -> None:
        if err is not None:
            self._failed += 1

    def publish(self, topic: str, key: str, value: dict[str, Any]) -> None:
        self._producer.produce(topic, key=key.encode("utf-8"),
                               value=json.dumps(value, ensure_ascii=False).encode("utf-8"), on_delivery=self._done)

    def flush(self) -> None:
        left = self._producer.flush(30)
        if left or self._failed:
            raise RuntimeError("Kafka への送信が完了しなかった")
