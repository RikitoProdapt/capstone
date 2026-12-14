"""分析用の置き場の問い合わせ。

【作り直す】DuckDB の代役と共通にするため、どの方言でも通る SQL だけで書いてある。DuckDB は消したので、この縛りは
もう要らない。ClickHouse を選んだ理由(届いた記録から自動で数えて持つ、幅は問い合わせる側で指定する)を使う形に
書き直す(docs/to-confirm.md「置き場は ClickHouse 一本」)。ここの書き方を、新しく書く問い合わせの手本にしない。

方言の違いは次の4つだけで、下の実装クラスが埋める。
- `_run(sql, params)`: `?` の位置引数つきで流し、行を dict の並びで返す。
- `_table(name)`: 読むときの表の書き方(ClickHouse は `FINAL` を付けて重複を畳む)。
- `insert`: 重複を除く入れ方。
- `ensure_schema`: `store/analytics/*.sql` を流す。
"""
from __future__ import annotations

import json
from abc import abstractmethod
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Sequence

from .base import SLICE_COLUMNS, TABLES, AnalyticsStore, Row, Scope, SliceValue

SCHEMA_DIR = Path(__file__).resolve().parents[4] / "store" / "analytics"
DAY = 86400

# 表 -> [(列, 型)]。型: s 文字列, n 数, i 整数, t 時刻, d 日付, j JSON
COLUMNS: dict[str, list[tuple[str, str]]] = {
    "usage": [("record_id", "s"), ("sub_token", "s"), ("imsi_token", "s"), ("imei_token", "s"), ("circle", "s"),
              ("service", "s"), ("rating_group", "s"), ("unit", "s"), ("start_time", "t"), ("quantity", "n"),
              ("cell_token", "s"), ("cell_cluster", "s"), ("tariff_id", "s"), ("rated_amount", "n"),
              ("partner_id", "s"), ("ne_token", "s"), ("source_file", "s"), ("file_seq", "i"), ("line_no", "i"),
              ("format", "s"), ("arrived_at", "t")],
    "recharge": [("recharge_id", "s"), ("sub_token", "s"), ("circle", "s"), ("channel", "s"), ("amount", "n"),
                 ("balance_before", "n"), ("balance_after", "n"), ("ts", "t"), ("arrived_at", "t")],
    "finding": [("finding_id", "s"), ("control", "s"), ("ref_type", "s"), ("ref_id", "s"), ("sub_token", "s"),
                ("dims", "j"), ("service", "s"), ("rating_group", "s"), ("tariff_id", "s"), ("ne_token", "s"),
                ("circle", "s"), ("cell_cluster", "s"), ("partner_id", "s"), ("source_file", "s"),
                ("event_time", "t"), ("expected", "n"), ("actual", "n"), ("delta", "n"), ("detail", "j"),
                ("detected_at", "t"), ("status", "s"), ("version", "i")],
    "file_event": [("event_id", "s"), ("source_file", "s"), ("stream", "s"), ("ne_token", "s"), ("partner_id", "s"),
                   ("file_seq", "i"), ("kind", "s"), ("declared_count", "i"), ("arrived_count", "i"),
                   ("arrived_at", "t")],
    "settlement_line": [("line_id", "s"), ("partner_id", "s"), ("usage_date", "d"), ("service", "s"),
                        ("rating_group", "s"), ("record_count", "i"), ("settled_amount", "n"), ("source_file", "s"),
                        ("arrived_at", "t")],
    "log_event": [("event_id", "s"), ("ts", "t"), ("ne_token", "s"), ("net_token", "s"), ("level", "s"),
                  ("component", "s"), ("event", "s"), ("attrs", "j"), ("message", "s"), ("arrived_at", "t")],
}
FINDING_DIMS = ("service", "rating_group", "tariff_id", "ne_token", "circle", "cell_cluster", "partner_id",
                "source_file")
# detector が中で使う、足し合わせられる測りもの(lag は lag_sum / count で出す)
INTERNAL_MEASURES = ("count", "quantity", "amount", "lag", "lag_sum", "subscribers")


def to_utc_naive(value: Any) -> datetime | None:
    """ISO 8601 の文字列か datetime を、UTC のタイムゾーンなしにそろえる(置き場の中の形)。"""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    raise TypeError("時刻として読めない値")


def _to_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)
    if len(text) == 8 and text.isdigit():
        return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    return date.fromisoformat(text[:10])


def coerce(kind: str, value: Any) -> Any:
    if value is None:
        return None
    if kind == "t":
        return to_utc_naive(value)
    if kind == "d":
        return _to_date(value)
    if kind == "j":
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    if kind == "n":
        return None if value == "" else float(value)
    if kind == "i":
        return None if value == "" else int(value)
    return str(value)


FINDING_STATUS = {"open": 0, "revised": 1, "resolved": 2}


def finding_version(row: Row) -> tuple[str, int]:
    """finding の状態と、後先を決める数。

    同じ finding_id は出し直される(open → revised → resolved)。後の値が勝つ。Kafka の再送で古い値が
    後から届いても戻らないよう、後先は届いた順ではなく、detected_at と状態の順で決める。
    """
    detail = row.get("detail")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            detail = {}
    status = str((detail or {}).get("status") or "open")
    detected = to_utc_naive(row.get("detected_at")) or to_utc_naive(row.get("event_time")) or datetime(1970, 1, 1)
    millis = int((detected - datetime(1970, 1, 1)).total_seconds() * 1000)
    return status, millis * 4 + FINDING_STATUS.get(status, 1)


def prepare_rows(table: str, rows: Sequence[Row]) -> tuple[list[str], list[tuple]]:
    """行を列の順にそろえ、同じ ID は1件だけにする(finding は version の大きいもの、ほかは最初の1件)。"""
    spec = COLUMNS[table]
    key = TABLES[table]
    seen: dict[str, tuple] = {}
    for row in rows:
        ident = row.get(key)
        if ident is None:
            continue
        if table == "finding":
            status, version = finding_version(row)
            dims = row["dims"] if isinstance(row.get("dims"), dict) else {}
            row = {**{d: dims.get(d) for d in FINDING_DIMS}, **row, "status": status, "version": version}
            previous = seen.get(str(ident))
            if previous is not None and previous[-1] > version:
                continue
        elif ident in seen:
            continue
        seen[str(ident)] = tuple(coerce(kind, row.get(name)) for name, kind in spec)
    return [name for name, _ in spec], list(seen.values())


def _out(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _num(value: Any) -> float:
    return float(value) if value is not None else 0.0


class SqlAnalyticsStore(AnalyticsStore):
    """問い合わせの本体。`max_history_days` は「ふだん」に使う日数の上限(None は、あるだけ全部)。"""

    def __init__(self, max_history_days: int | None = None):
        self.max_history_days = max_history_days

    # --- 方言 ---
    @abstractmethod
    def _run(self, sql: str, params: Sequence[Any] = ()) -> list[Row]: ...

    def _table(self, name: str) -> str:
        return name

    def _table_as(self, name: str, alias: str) -> str:
        """別名を付けた表。ClickHouse は別名を FINAL の前に書く。"""
        return f"{self._table(name)} {alias}"

    def close(self) -> None:  # noqa: B027
        pass

    # --- 共通 ---
    def count(self, table: str) -> int:
        """重複を畳んだ後の行数。"""
        if table not in TABLES:
            raise ValueError("知らない表")
        return int(self._run(f"SELECT count(*) AS n FROM {self._table(table)}")[0]["n"])

    def latest_usage_time(self) -> datetime | None:
        rows = self._run(f"SELECT max(start_time) AS t FROM {self._table('usage')}")
        return _out(rows[0]["t"]) if rows and rows[0]["t"] is not None else None

    def earliest_usage_time(self) -> datetime | None:
        rows = self._run(f"SELECT min(start_time) AS t FROM {self._table('usage')}")
        return _out(rows[0]["t"]) if rows and rows[0]["t"] is not None else None

    @staticmethod
    def _column(name: str) -> str:
        if name not in SLICE_COLUMNS:
            raise ValueError("切れないカラム")
        return name

    def _path_sql(self, path: Sequence[tuple[str, str]]) -> tuple[str, list[Any]]:
        sql, params = "", []
        for column, value in path:
            sql += f" AND coalesce({self._column(column)}, '') = ?"
            params.append(value)
        return sql, params

    def history_days(self, window_end: datetime, window_hours: float) -> int:
        """「ふだん」に使える日数。その日の同じ時刻帯が、データのある範囲にまるごと入っている日だけを数える。"""
        earliest = self.earliest_usage_time()
        if earliest is None:
            return 0
        span = (to_utc_naive(window_end) - to_utc_naive(earliest)).total_seconds() - window_hours * 3600
        days = max(0, int(span // DAY))
        return min(days, self.max_history_days) if self.max_history_days else days

    def _windows(self, column: str | None, window_end: datetime, window_hours: float,
                 path: Sequence[tuple[str, str]],
                 exclude: Sequence[Sequence[tuple[str, str]]] = ()) -> tuple[int, dict[str, dict[int, Row]]]:
        """値 -> 何日前か(0 がいま)-> 集計。1回の問い合わせで、すべての測りものを取る。"""
        end = to_utc_naive(window_end)
        days = self.history_days(end, window_hours)
        width = int(round(window_hours * 3600))
        lower = end - timedelta(seconds=days * DAY + width)
        path_sql, path_params = self._path_sql(path)
        for other in exclude:               # 「path の中で、other のどれにも当たらない記録」
            other_sql, other_params = self._path_sql(other)
            if other_sql:
                path_sql += f" AND NOT ({other_sql[5:]})"
                path_params += other_params
        value_sql = f"coalesce({self._column(column)}, '')" if column else "''"
        sql = f"""
            SELECT value, k, count(*) AS n, sum(quantity) AS quantity, sum(amount) AS amount,
                   sum(lag_s) AS lag_sum, count(DISTINCT sub_token) AS subscribers
            FROM (
                SELECT {value_sql} AS value, sub_token, quantity, coalesce(rated_amount, 0) AS amount,
                       date_diff('second', start_time, arrived_at) AS lag_s,
                       CAST(floor(date_diff('second', start_time, ?) / 86400) AS BIGINT) AS k,
                       date_diff('second', start_time, ?) % 86400 AS within
                FROM {self._table('usage')}
                WHERE start_time <= ? AND start_time > ?{path_sql}
            ) u
            WHERE within < ?
            GROUP BY value, k
        """
        out: dict[str, dict[int, Row]] = {}
        for row in self._run(sql, [end, end, end, lower, *path_params, width]):
            out.setdefault(row["value"], {})[int(row["k"])] = row
        return days, out

    def usage_cube(self, window_end: datetime, window_hours: float,
                   columns: Sequence[str]) -> tuple[int, list[Row]]:
        """(過去の日数, 行)。行は、切るカラムすべての値の組み合わせ × 何日前か(k。0 がいま)ごとの
        件数 n・量 quantity・金額 amount・遅れの合計 lag_sum。detector はこれを1回だけ取り、後は手元で切る。
        `*_sq` は記録ごとの値の2乗の合計、`*_nz` は値が 0 でない記録の件数(少ない記録の合計がどれだけ
        ぶれるかを見積もるのに使う)。`*_max` は記録1件の最大(1件だけで合計が動いていないかを見るのに使う)。"""
        end = to_utc_naive(window_end)
        days = self.history_days(end, window_hours)
        width = int(round(window_hours * 3600))
        lower = end - timedelta(seconds=days * DAY + width)
        names = [self._column(c) for c in columns]
        inner = "".join(f"coalesce({c}, '') AS {c}, " for c in names)
        outer = "".join(f"{c}, " for c in names)
        sql = f"""
            SELECT {outer}k, count(*) AS n, sum(quantity) AS quantity, sum(amount) AS amount, sum(lag_s) AS lag_sum,
                   sum(quantity * quantity) AS quantity_sq, sum(amount * amount) AS amount_sq,
                   sum(lag_s * lag_s) AS lag_sq,
                   sum(CASE WHEN quantity <> 0 THEN 1 ELSE 0 END) AS quantity_nz,
                   sum(CASE WHEN amount <> 0 THEN 1 ELSE 0 END) AS amount_nz,
                   max(quantity) AS quantity_max, max(amount) AS amount_max
            FROM (
                SELECT {inner}CAST(quantity AS DOUBLE) AS quantity, CAST(coalesce(rated_amount, 0) AS DOUBLE) AS amount,
                       CAST(date_diff('second', start_time, arrived_at) AS DOUBLE) AS lag_s,
                       CAST(floor(date_diff('second', start_time, ?) / 86400) AS BIGINT) AS k,
                       date_diff('second', start_time, ?) % 86400 AS within
                FROM {self._table('usage')}
                WHERE start_time <= ? AND start_time > ?
            ) u
            WHERE within < ?
            GROUP BY {outer}k
        """
        return days, self._run(sql, [end, end, end, lower, width])

    @staticmethod
    def _measure(row: Row | None, measure: str) -> float:
        if row is None:
            return 0.0
        if measure == "count":
            return _num(row["n"])
        if measure == "lag":
            return _num(row["lag_sum"]) / _num(row["n"]) if row["n"] else 0.0
        return _num(row[measure])

    def _series(self, value: str, by_day: dict[int, Row], days: int, measure: str) -> SliceValue:
        history = tuple(self._measure(by_day.get(k), measure) for k in range(days, 0, -1))
        return SliceValue(value=value, now=self._measure(by_day.get(0), measure), history=history)

    def slice_all(self, column: str, window_end: datetime, window_hours: float,
                  path: Sequence[tuple[str, str]] = ()) -> dict[str, list[SliceValue]]:
        """測りもの -> 値ごとの SliceValue。`slice_values` をまとめて1回で取る版。"""
        days, data = self._windows(column, window_end, window_hours, path)
        return {m: [self._series(v, by_day, days, m) for v, by_day in sorted(data.items())]
                for m in INTERNAL_MEASURES}

    def total_all(self, window_end: datetime, window_hours: float, path: Sequence[tuple[str, str]] = (),
                  exclude: Sequence[Sequence[tuple[str, str]]] = ()) -> dict[str, SliceValue]:
        """path の中の合計。`exclude` に場所の並びを渡すと、それらに当たる記録を除いた残りの合計。"""
        days, data = self._windows(None, window_end, window_hours, path, exclude)
        return {m: self._series("", data.get("", {}), days, m) for m in INTERNAL_MEASURES}

    def slice_values(self, measure: str, column: str, window_end: datetime, window_hours: float,
                     path: Sequence[tuple[str, str]] = ()) -> list[SliceValue]:
        if measure not in INTERNAL_MEASURES:
            raise ValueError("知らない測りもの")
        return self.slice_all(column, window_end, window_hours, path)[measure]

    def slice_total(self, measure: str, window_end: datetime, window_hours: float,
                    path: Sequence[tuple[str, str]] = ()) -> SliceValue:
        if measure not in INTERNAL_MEASURES:
            raise ValueError("知らない測りもの")
        return self.total_all(window_end, window_hours, path)[measure]

    # --- 明細(start <= 時刻 < end) ---
    def _for_subscriber(self, table: str, time_column: str, sub_token: str, start: datetime,
                        end: datetime) -> list[Row]:
        columns = ", ".join(name for name, _ in COLUMNS[table])
        live = f" AND {self._LIVE}" if table == "finding" else ""
        rows = self._run(
            f"SELECT {columns} FROM {self._table(table)} "
            f"WHERE sub_token = ? AND {time_column} >= ? AND {time_column} < ?{live} ORDER BY {time_column}",
            [sub_token, to_utc_naive(start), to_utc_naive(end)])
        return [self._decode(table, r) for r in rows]

    @staticmethod
    def _decode(table: str, row: Row) -> Row:
        out = {k: _out(v) for k, v in row.items()}
        for name, kind in COLUMNS[table]:
            if kind == "j" and isinstance(out.get(name), str):
                out[name] = json.loads(out[name])
        return out

    def usage_for_subscriber(self, sub_token: str, start: datetime, end: datetime) -> list[Row]:
        return self._for_subscriber("usage", "start_time", sub_token, start, end)

    def recharges_for_subscriber(self, sub_token: str, start: datetime, end: datetime) -> list[Row]:
        return self._for_subscriber("recharge", "ts", sub_token, start, end)

    def findings_for_subscriber(self, sub_token: str, start: datetime, end: datetime) -> list[Row]:
        return self._for_subscriber("finding", "event_time", sub_token, start, end)

    def subscriber_circle(self, sub_token: str) -> str | None:
        for table, column in (("usage", "start_time"), ("recharge", "ts")):
            rows = self._run(f"SELECT circle FROM {self._table(table)} WHERE sub_token = ? AND circle IS NOT NULL "
                             f"ORDER BY {column} DESC LIMIT 1", [sub_token])
            if rows:
                return rows[0]["circle"]
        return None

    # --- 影響(start <= event_time <= end) ---
    @staticmethod
    def merge_scopes(scopes: Iterable[Scope]) -> list[Scope]:
        """control と dims が同じで、時刻がつながっている範囲を1つにまとめる(条件の数を減らすため)。"""
        groups: dict[tuple, list[Scope]] = {}
        for s in scopes:
            dims = tuple(sorted((k, v) for k, v in s.dims.items() if v not in (None, "")))
            groups.setdefault((tuple(sorted(s.controls)), dims), []).append(s)
        merged: list[Scope] = []
        for (controls, dims), members in groups.items():
            members.sort(key=lambda s: to_utc_naive(s.start))
            start, end = to_utc_naive(members[0].start), to_utc_naive(members[0].end)
            for s in members[1:]:
                s_start, s_end = to_utc_naive(s.start), to_utc_naive(s.end)
                if s_start <= end + timedelta(seconds=1):
                    end = max(end, s_end)
                else:
                    merged.append(Scope(controls, dict(dims), start, end))
                    start, end = s_start, s_end
            merged.append(Scope(controls, dict(dims), start, end))
        return merged

    def _scope_sql(self, scopes: Iterable[Scope]) -> tuple[str, list[Any]]:
        clauses, params = [], []
        for s in self.merge_scopes(scopes):
            parts = ["event_time >= ? AND event_time <= ?"]
            params += [to_utc_naive(s.start), to_utc_naive(s.end)]
            if s.controls:
                parts.append("control IN (" + ", ".join("?" for _ in s.controls) + ")")
                params += list(s.controls)
            for column, value in s.dims.items():
                if column not in FINDING_DIMS:
                    raise ValueError("finding に無いカラム")
                parts.append(f"{column} = ?")
                params.append(value)
            clauses.append("(" + " AND ".join(parts) + ")")
        if not clauses:
            return "", params
        return "(" + " OR ".join(clauses) + f") AND {self._LIVE}", params

    # 解消済み(最新の状態が resolved)の finding は、影響にも請求の明細にも数えない
    _LIVE = "coalesce(status, 'open') <> 'resolved'"

    _IMPACT = ("count(DISTINCT sub_token) AS subscribers, "
               "sum(CASE WHEN delta > 0 THEN delta ELSE 0 END) AS amount_over, "
               "sum(CASE WHEN delta < 0 THEN -delta ELSE 0 END) AS amount_under, count(*) AS findings")

    # 記録をまとめて指す finding(精算の行)。同じお金を、記録1件ずつの finding が別の側から指していることがある
    _LINE = "coalesce(ref_type, '') = 'settlement'"

    def line_findings(self, scopes: Iterable[Scope]) -> list[Row]:
        where, params = self._scope_sql(scopes)
        if not where:
            return []
        rows = self._run(
            f"SELECT ref_id, coalesce(partner_id, '') AS partner_id, coalesce(service, '') AS service, "
            f"coalesce(rating_group, '') AS rating_group, CAST(event_time AS DATE) AS day, delta, detail "
            f"FROM {self._table('finding')} WHERE {where} AND {self._LINE} ORDER BY ref_id", params)
        return [{**r, "day": str(r["day"])[:10], "delta": _num(r["delta"])} for r in rows]

    def record_sums(self, scopes: Iterable[Scope]) -> list[Row]:
        where, params = self._scope_sql(scopes)
        if not where:
            return []
        rows = self._run(
            f"SELECT coalesce(partner_id, '') AS partner_id, coalesce(service, '') AS service, "
            f"coalesce(rating_group, '') AS rating_group, CAST(event_time AS DATE) AS day, "
            f"sum(CASE WHEN delta > 0 THEN delta ELSE 0 END) AS amount_over, "
            f"sum(CASE WHEN delta < 0 THEN -delta ELSE 0 END) AS amount_under, count(*) AS findings "
            f"FROM {self._table('finding')} WHERE {where} AND NOT ({self._LINE}) "
            f"GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4", params)
        return [{**r, "day": str(r["day"])[:10], "amount_over": round(_num(r["amount_over"]), 2),
                 "amount_under": round(_num(r["amount_under"]), 2), "findings": int(r["findings"])} for r in rows]

    def first_arrival(self, scopes: Iterable[Scope]) -> datetime | None:
        where, params = self._scope_sql(scopes)
        if not where:
            return None
        found = f"(SELECT ref_type, ref_id, source_file FROM {self._table('finding')} WHERE {where}) f"
        # ClickHouse の min() は、行が無いと NULL ではなく 1970 年を返す。種類ごとの最小は minOrNull で取る
        joins = (("usage", "usage", "t.record_id = f.ref_id"), ("recharge", "recharge", "t.recharge_id = f.ref_id"),
                 ("settlement", "settlement_line", "t.source_file = f.source_file"),
                 ("file", "file_event", "t.source_file = f.source_file"))
        sql = " UNION ALL ".join(
            f"SELECT minOrNull(t.arrived_at) AS first_at FROM {found} JOIN {self._table_as(table, 't')} ON {on} "
            f"WHERE f.ref_type = '{ref_type}'" for ref_type, table, on in joins)
        rows = self._run(f"SELECT min(first_at) AS first_at FROM ({sql}) x", list(params) * len(joins))
        return rows[0]["first_at"] if rows and rows[0]["first_at"] is not None else None

    def impact(self, scopes: Iterable[Scope], *, records_only: bool = False) -> Row:
        where, params = self._scope_sql(scopes)
        if where and records_only:
            where = f"{where} AND NOT ({self._LINE})"
        empty = {"subscribers": 0, "amount_over": 0.0, "amount_under": 0.0, "findings": 0, "by_circle": []}
        if not where:
            return empty
        table = self._table("finding")
        total = self._run(f"SELECT {self._IMPACT} FROM {table} WHERE {where}", params)[0]
        if not total["findings"]:
            return empty
        by_circle = self._run(f"SELECT coalesce(circle, '') AS circle, {self._IMPACT} FROM {table} WHERE {where} "
                              f"GROUP BY 1 ORDER BY amount_over DESC, 1", params)

        def fix(row: Row) -> Row:
            return {**row, "subscribers": int(row["subscribers"]), "findings": int(row["findings"]),
                    "amount_over": round(_num(row["amount_over"]), 2),
                    "amount_under": round(_num(row["amount_under"]), 2)}

        return {**fix(total), "by_circle": [fix(r) for r in by_circle]}

    def affected_subscribers(self, scopes: Iterable[Scope]) -> list[Row]:
        where, params = self._scope_sql(scopes)
        if not where:
            return []
        rows = self._run(
            f"SELECT sub_token, max(circle) AS circle, "
            f"sum(CASE WHEN delta > 0 THEN delta ELSE 0 END) AS amount_over, "
            f"sum(CASE WHEN delta < 0 THEN -delta ELSE 0 END) AS amount_under, count(*) AS findings "
            f"FROM {self._table('finding')} WHERE sub_token IS NOT NULL AND ({where}) "
            f"GROUP BY sub_token ORDER BY amount_over DESC, amount_under DESC, sub_token", params)
        return [{"sub_token": r["sub_token"], "circle": r["circle"], "amount_over": round(_num(r["amount_over"]), 2),
                 "amount_under": round(_num(r["amount_under"]), 2), "findings": int(r["findings"])} for r in rows]

    def usage_summary(self, start: datetime, end: datetime, group_by: Sequence[str],
                      path: Sequence[tuple[str, str]] = ()) -> list[Row]:
        columns = [self._column(c) for c in group_by]
        path_sql, path_params = self._path_sql(path)
        select = "".join(f"coalesce({c}, '') AS {c}, " for c in columns)
        # GROUP BY と ORDER BY は位置で書く。別名が列と同じ名前なので、名前で書くと ClickHouse では
        # 別名と列のどちらに読まれても、集計していない列を指すことになって通らない
        positions = ", ".join(str(i) for i in range(1, len(columns) + 1))
        group = f" GROUP BY {positions}" if columns else ""
        order = f" ORDER BY {positions}" if columns else ""
        rows = self._run(
            f"SELECT {select}count(*) AS count, sum(quantity) AS quantity, sum(coalesce(rated_amount, 0)) AS amount, "
            f"count(DISTINCT sub_token) AS subscribers FROM {self._table('usage')} "
            f"WHERE start_time >= ? AND start_time < ?{path_sql}{group}{order}",
            [to_utc_naive(start), to_utc_naive(end), *path_params])
        return [{**{c: r[c] for c in columns}, "count": int(r["count"]), "quantity": _num(r["quantity"]),
                 "amount": round(_num(r["amount"]), 2), "subscribers": int(r["subscribers"])} for r in rows]

    # --- 原因の根拠に使う ---
    def log_events(self, event: str, start: datetime, end: datetime) -> list[Row]:
        """ログの出来事(start <= ts <= end)。本文はマスク済み。"""
        columns = ", ".join(name for name, _ in COLUMNS["log_event"])
        rows = self._run(f"SELECT {columns} FROM {self._table('log_event')} WHERE event = ? AND ts >= ? AND ts <= ? "
                         f"ORDER BY ts", [event, to_utc_naive(start), to_utc_naive(end)])
        return [self._decode("log_event", r) for r in rows]
