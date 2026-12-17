"""分析用のストアの ClickHouse 実装(提出物の本体)。

問い合わせは sql_store.py のもの(作り直す予定。そちらの冒頭を見る)をそのまま使い、違いは次だけにしてある。
- 読むときは `FINAL` を付けて、同じ ID の行を1件に畳む(ReplacingMergeTree)。
- `?` の引数は clickhouse-connect の `%(pN)s` に書き換える。日時は `toDateTime64(…, 6, 'UTC')` で包む。
- 別名が列と同じ名前でも列として読ませる(`prefer_column_name_to_alias`)。
- finding は同じ finding_id で出し直される。`version` の大きい行が残る(ReplacingMergeTree(version) と FINAL)。
- 挿入は重複を除かずに送る。同じ ID は ClickHouse が後で畳み、読む側は畳んで読む(冪等はここで守る)。返す件数は送った件数。
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Sequence
from urllib.parse import urlparse

from .base import TABLES, Row
from .sql_store import SCHEMA_DIR, SqlAnalyticsStore, prepare_rows


class ClickHouseStore(SqlAnalyticsStore):
    def __init__(self, url: str):
        import clickhouse_connect

        u = urlparse(url)
        self._client = clickhouse_connect.get_client(
            host=u.hostname or "localhost", port=u.port or 8123, username=u.username or "default",
            password=u.password or "", database=(u.path or "/default").lstrip("/") or "default",
            # API は1つの接続を、要求を受けるスレッドの全部で使う。ClickHouse のセッションがあると、同じセッションでの
            # 同時の問い合わせを断る(複数の人が同時に使うと 500 になった。copilot の 50 人の負荷試験で見つけた)。
            # 一時表や SET などセッションに頼るものは使っていないので、セッションを持たない
            autogenerate_session_id=False,
            # 共通の問い合わせは別名に列と同じ名前を付ける(coalesce(circle, '') AS circle)。ClickHouse は既定で
            # WHERE の中の名前も別名の側に読むので、集計の別名が WHERE に入って通らない。列の名前を先に読ませる。
            # インシデントの範囲(アラームの一覧)は文に書かず外部データで渡すので(SqlAnalyticsStore._scope_sql)、
            # 文の長さの上限は既定のままでよい
            settings={"prefer_column_name_to_alias": 1})

    def close(self) -> None:
        self._client.close()

    # --- 程度側(racopilot.degree) ---
    def degree_refresh(self) -> dict[str, Any]:
        """程度側のキャッシュのリフレッシュ。新しく入った行の区切りを、生の記録から作り直す(冪等)。"""
        from ..degree import cache

        return cache.refresh(self._client)

    def degree_ensure_current(self) -> bool:
        """キャッシュの作りが今のコードと違えば消す(`racopilot.degree.cache.ensure_current`)。"""
        from ..degree import cache

        return cache.ensure_current(self._client)

    def degree_tables(self, **kwargs: Any) -> dict[str, Any]:
        """見るもの × 軸 ごとに、過去と比べて並べた表。引数は racopilot.degree.tables.tables と同じ。"""
        from ..degree import tables

        return tables.tables(self._client, **kwargs)

    def ensure_schema(self) -> None:
        """表の作り(clickhouse.sql)を流す。ANALYTICS_RETENTION=on なら、続けて古い記録を消す決まり(retention.sql)も。"""
        self._run_script("clickhouse.sql")
        if os.environ.get("ANALYTICS_RETENTION", "off") == "on":
            self._run_script("retention.sql")

    def _run_script(self, name: str) -> None:
        text = (SCHEMA_DIR / name).read_text(encoding="utf-8")
        lines = [line for line in text.splitlines() if not line.strip().startswith("--")]
        for statement in "\n".join(lines).split(";"):
            if statement.strip():
                self._client.command(statement)

    def _table(self, name: str) -> str:
        return f"{name} FINAL"

    def _table_as(self, name: str, alias: str) -> str:
        return f"{name} AS {alias} FINAL"

    def _run(self, sql: str, params: Sequence[Any] = (), scopes: Sequence[tuple] | None = None) -> list[Row]:
        parts = sql.split("?")
        if len(parts) - 1 != len(params):
            raise ValueError("引数の数が合わない")
        external = self._scopes_data(scopes) if scopes else None
        if not params:
            return self._rows(self._client.query(sql, external_data=external))
        # clickhouse-connect は引数を % で埋め込むので、SQL の中の % (剰余) は %% にしておく
        parts = [part.replace("%", "%%") for part in parts]
        values: dict[str, Any] = {}
        text = parts[0]
        for i, (part, value) in enumerate(zip(parts[1:], params)):
            if isinstance(value, datetime):
                # clickhouse-connect は日時を秒までの文字列にする(小数を落とし、型も String になる)ので、自分で書く
                if value.tzinfo is not None:
                    value = value.astimezone(timezone.utc).replace(tzinfo=None)
                text += f"toDateTime64(%(p{i})s, 6, 'UTC')" + part
                value = value.strftime("%Y-%m-%d %H:%M:%S.%f")
            else:
                text += f"%(p{i})s" + part
            values[f"p{i}"] = value
        return self._rows(self._client.query(text, parameters=values, external_data=external))

    def _scopes_data(self, scopes: Sequence[tuple]) -> Any:
        """範囲の表を、問い合わせに添える外部データ `scopes` にする(TSV)。"""
        from clickhouse_connect.driver.external import ExternalData

        def cell(v: Any) -> str:
            if isinstance(v, datetime):
                if v.tzinfo is not None:
                    v = v.astimezone(timezone.utc).replace(tzinfo=None)
                return v.strftime("%Y-%m-%d %H:%M:%S.%f")[:23]
            return str(v).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")

        body = "".join("\t".join(cell(v) for v in row) + "\n" for row in scopes)
        return ExternalData(file_name="scopes", data=body.encode("utf-8"), fmt="TabSeparated",
                            structure=self.SCOPE_STRUCTURE)

    @staticmethod
    def _rows(result: Any) -> list[Row]:
        return [dict(zip(result.column_names, row)) for row in result.result_rows]

    def insert(self, table: str, rows: Sequence[Row]) -> int:
        if table not in TABLES:
            raise ValueError("知らない表")
        columns, values = prepare_rows(table, rows)
        if not values:
            return 0
        # 時刻は UTC と明示して渡す。地域の無い日時は、接続のコンポーネントが動いている機械の地域の時刻と解釈される
        # (インド時間の PC から入れると 5 時間半ずれた)。
        data = [[x.replace(tzinfo=timezone.utc) if isinstance(x, datetime) and x.tzinfo is None else x for x in v]
                for v in values]
        self._client.insert(table, data, column_names=columns)
        return len(values)
