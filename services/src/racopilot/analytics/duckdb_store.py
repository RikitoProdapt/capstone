"""分析用の置き場の DuckDB 実装(この PC 用の代役)。テストはこの実装で確かめる。"""
from __future__ import annotations

import threading
from typing import Any, Sequence

import duckdb

from .base import TABLES, Row
from .sql_store import SCHEMA_DIR, SqlAnalyticsStore, prepare_rows

_CHUNK = 400


class DuckDBStore(SqlAnalyticsStore):
    """1つの接続を錠で守って使う。DuckDB のファイルに書けるのは1プロセスだけ。"""

    def __init__(self, path: str = ":memory:", max_history_days: int | None = None):
        super().__init__(max_history_days)
        self._conn = duckdb.connect(path)
        self._conn.execute("SET TimeZone = 'UTC'")
        self._lock = threading.RLock()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def ensure_schema(self) -> None:
        with self._lock:
            self._conn.execute((SCHEMA_DIR / "duckdb.sql").read_text(encoding="utf-8"))

    def _run(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        with self._lock:
            cur = self._conn.execute(sql, list(params))
            names = [d[0] for d in cur.description]
            return [dict(zip(names, row)) for row in cur.fetchall()]

    def insert(self, table: str, rows: Sequence[Row]) -> int:
        if table not in TABLES:
            raise ValueError("知らない表")
        columns, values = prepare_rows(table, rows)
        if not values:
            return 0
        if table == "finding":
            return self._insert_findings(columns, values)
        with self._lock:
            before = self._conn.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]
            self._conn.execute("BEGIN")
            try:
                self._bulk(table, columns, values)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            after = self._conn.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]
        return int(after - before)

    def _insert_findings(self, columns: list[str], values: list[tuple]) -> int:
        """finding は同じ ID の後の値で置き換える(version が大きいものだけ)。入れた・置き換えた件数を返す。

        DuckDB は同じトランザクションの中で「消して同じキーを入れ直す」ことができないので、消すのと入れるのを
        別のトランザクションにする。間で落ちても、Kafka のオフセットは進んでいないので、同じ束が届き直して入る。
        """
        id_at, version_at = columns.index("finding_id"), columns.index("version")
        with self._lock:
            known = dict(self._conn.execute(
                "SELECT finding_id, coalesce(version, -1) FROM finding WHERE finding_id IN (SELECT unnest(?))",
                [[v[id_at] for v in values]]).fetchall())
            winners = [v for v in values if v[id_at] not in known or v[version_at] > known[v[id_at]]]
            replaced = [v[id_at] for v in winners if v[id_at] in known]
            if replaced:
                self._conn.execute("DELETE FROM finding WHERE finding_id IN (SELECT unnest(?))", [replaced]).fetchall()
            if winners:
                self._conn.execute("BEGIN")
                try:
                    self._bulk("finding", columns, winners)
                    self._conn.execute("COMMIT")
                except Exception:
                    self._conn.execute("ROLLBACK")
                    raise
        return len(winners)

    def _bulk(self, table: str, columns: list[str], values: list[tuple]) -> None:
        """まとめて入れる。numpy の配列を一時的な表として見せて INSERT … SELECT する(1行ずつ渡すより数十倍速い)。"""
        names = ", ".join(columns)
        try:
            import numpy as np
        except ImportError:                      # numpy が無い環境: 値を並べて渡す(遅いが同じ結果)
            one = "(" + ", ".join("?" for _ in columns) + ")"
            for i in range(0, len(values), _CHUNK):
                chunk = values[i:i + _CHUNK]
                self._conn.execute(f"INSERT OR IGNORE INTO {table} ({names}) VALUES " + ", ".join([one] * len(chunk)),
                                   [v for row in chunk for v in row]).fetchall()
            return
        data = {name: np.array([row[i] for row in values], dtype=object) for i, name in enumerate(columns)}
        self._conn.register("incoming_rows", data)
        try:
            self._conn.execute(f"INSERT OR IGNORE INTO {table} ({names}) SELECT {names} FROM incoming_rows").fetchall()
        finally:
            self._conn.unregister("incoming_rows")
