"""分析用の置き場(ClickHouse)。`open_store("clickhouse://user:pass@host:8123/ra")` で開く。"""
from __future__ import annotations

from .base import MEASURES, SLICE_COLUMNS, TABLES, AnalyticsStore, Row, Scope, SliceValue

__all__ = ["open_store", "AnalyticsStore", "Scope", "SliceValue", "Row", "TABLES", "SLICE_COLUMNS", "MEASURES"]


def open_store(url: str, max_history_days: int | None = None) -> AnalyticsStore:
    if not url.startswith("clickhouse://"):
        raise ValueError("ANALYTICS_URL は clickhouse:// で始める")
    from .clickhouse_store import ClickHouseStore

    return ClickHouseStore(url, max_history_days)
