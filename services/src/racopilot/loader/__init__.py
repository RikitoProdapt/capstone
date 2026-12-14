"""ra.* → 置き場。中身は core(Kafka を知らない関数)、Kafka の輪は kafka_loop。"""
from .core import TOPICS, BatchResult, Message, apply_batch, as_messages

__all__ = ["TOPICS", "BatchResult", "Message", "apply_batch", "as_messages"]
