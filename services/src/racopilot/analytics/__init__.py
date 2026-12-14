"""分析用の置き場。`open_store(url)` で開く。

- `duckdb:///path/ra.duckdb`(`duckdb:///:memory:` はメモリ上)→ DuckDB
- `clickhouse://user:pass@host:8123/ra` → ClickHouse
"""
from __future__ import annotations

from pathlib import Path

from .base import MEASURES, SLICE_COLUMNS, TABLES, AnalyticsStore, Row, Scope, SliceValue

__all__ = ["open_store", "AnalyticsStore", "Scope", "SliceValue", "Row", "TABLES", "SLICE_COLUMNS", "MEASURES"]


def open_store(url: str, max_history_days: int | None = None) -> AnalyticsStore:
    if url.startswith("duckdb://"):
        from .duckdb_store import DuckDBStore

        path = url[len("duckdb://"):]
        path = path[1:] if path.startswith("/") else path     # duckdb:///rel/path と duckdb:///:memory:
        if path in ("", ":memory:"):
            return DuckDBStore(":memory:", max_history_days)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        return DuckDBStore(path, max_history_days)
    if url.startswith("clickhouse://"):
        from .clickhouse_store import ClickHouseStore

        return ClickHouseStore(url, max_history_days)
    raise ValueError("ANALYTICS_URL は duckdb:// か clickhouse:// で始める")
