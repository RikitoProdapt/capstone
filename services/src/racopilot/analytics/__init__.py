"""分析用の置き場(ClickHouse)。`open_store("clickhouse://user:pass@host:8123/ra")` で開く。"""
from __future__ import annotations

from .base import SLICE_COLUMNS, TABLES, AnalyticsStore, Row, Scope

__all__ = ["open_store", "AnalyticsStore", "Scope", "Row", "TABLES", "SLICE_COLUMNS"]


def open_store(url: str) -> AnalyticsStore:
    if not url.startswith("clickhouse://"):
        raise ValueError("ANALYTICS_URL は clickhouse:// で始める")
    from .clickhouse_store import ClickHouseStore

    return ClickHouseStore(url)
