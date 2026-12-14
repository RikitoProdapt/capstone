"""分析用の置き場の ClickHouse 実装(提出物の本体)。

【未検証】この PC には ClickHouse が無いので、このファイルは一度も動かしていない。
問い合わせは sql_store.py の共通のもの(DuckDB で確かめたもの)をそのまま使い、違いは次だけにしてある。
- 読むときは `FINAL` を付けて、同じ ID の行を1件に畳む(ReplacingMergeTree)。
- `?` の引数は clickhouse-connect の `%(pN)s` に書き換える。
- finding は同じ finding_id で出し直される。`version` の大きい行が残る(ReplacingMergeTree(version) と FINAL)。
- 挿入は重複を除かずに送る。同じ ID は ClickHouse が後で畳む。返す件数は送った件数。
"""
from __future__ import annotations

from typing import Any, Sequence
from urllib.parse import urlparse

from .base import TABLES, Row
from .sql_store import SCHEMA_DIR, SqlAnalyticsStore, prepare_rows


class ClickHouseStore(SqlAnalyticsStore):
    def __init__(self, url: str, max_history_days: int | None = None):
        super().__init__(max_history_days)
        import clickhouse_connect

        u = urlparse(url)
        self._client = clickhouse_connect.get_client(
            host=u.hostname or "localhost", port=u.port or 8123, username=u.username or "default",
            password=u.password or "", database=(u.path or "/default").lstrip("/") or "default")

    def close(self) -> None:
        self._client.close()

    def ensure_schema(self) -> None:
        text = (SCHEMA_DIR / "clickhouse.sql").read_text(encoding="utf-8")
        lines = [line for line in text.splitlines() if not line.strip().startswith("--")]
        for statement in "\n".join(lines).split(";"):
            if statement.strip():
                self._client.command(statement)

    def _table(self, name: str) -> str:
        return f"{name} FINAL"

    def _run(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        parts = sql.split("?")
        if len(parts) - 1 != len(params):
            raise ValueError("引数の数が合わない")
        text = parts[0]
        for i, part in enumerate(parts[1:]):
            text += f"%(p{i})s" + part
        result = self._client.query(text, parameters={f"p{i}": v for i, v in enumerate(params)})
        return [dict(zip(result.column_names, row)) for row in result.result_rows]

    def insert(self, table: str, rows: Sequence[Row]) -> int:
        if table not in TABLES:
            raise ValueError("知らない表")
        columns, values = prepare_rows(table, rows)
        if not values:
            return 0
        self._client.insert(table, [list(v) for v in values], column_names=columns)
        return len(values)
