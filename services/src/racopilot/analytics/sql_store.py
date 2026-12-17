"""分析用のストアの問い合わせ。

【作り直す】DuckDB の代役と共通にするため、どの方言でも通る SQL だけで書いてある。DuckDB は消したので、この縛りは
もう要らない。ClickHouse を選んだ理由(届いた記録から自動で数えて持つ、幅は問い合わせる側で指定する)を使う形に
書き直す(_scratch/to-confirm.md「ストアは ClickHouse 一本」)。ここの書き方を、新しく書く問い合わせの手本にしない。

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

from .base import SLICE_COLUMNS, TABLES, AnalyticsStore, Row, Scope

SCHEMA_DIR = Path(__file__).resolve().parents[4] / "store" / "analytics"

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
                   ("created_at", "t"), ("arrived_at", "t")],
    "settlement_line": [("line_id", "s"), ("partner_id", "s"), ("usage_date", "d"), ("service", "s"),
                        ("rating_group", "s"), ("record_count", "i"), ("settled_amount", "n"), ("source_file", "s"),
                        ("arrived_at", "t")],
    "log_event": [("event_id", "s"), ("ts", "t"), ("ne_token", "s"), ("net_token", "s"), ("level", "s"),
                  ("component", "s"), ("event", "s"), ("attrs", "j"), ("message", "s"), ("arrived_at", "t")],
}
FINDING_DIMS = ("service", "rating_group", "tariff_id", "ne_token", "circle", "cell_cluster", "partner_id",
                "source_file")
# detector が中で使う、足し合わせられる測りもの(lag は lag_sum / count で出す)


def to_utc_naive(value: Any) -> datetime | None:
    """ISO 8601 の文字列か datetime を、UTC のタイムゾーンなしにそろえる(ストアの中の形)。"""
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
    """問い合わせの本体。"""

    # --- 方言 ---
    @abstractmethod
    def _run(self, sql: str, params: Sequence[Any] = (), scopes: Sequence[tuple] | None = None) -> list[Row]:
        """scopes: 範囲の表(`_scope_sql` が返す行)。渡されたら、問い合わせの中から表 `scopes` として読める。"""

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
        # 最大は、同じ記録が重なっていても変わらない。FINAL を付けると全部を読み合わせて 12 秒かかった(VM)
        rows = self._run("SELECT max(start_time) AS t FROM usage")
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
    # 範囲の表の列。dims は FINDING_DIMS の順で、'' はその列を問わない
    SCOPE_STRUCTURE = ("control String, bucket DateTime64(3, 'UTC'), start DateTime64(3, 'UTC'), end DateTime64(3, 'UTC'), "
                       + ", ".join(f"{c} String" for c in FINDING_DIMS) + ", pattern String")

    def _scope_sql(self, scopes: Iterable[Scope]) -> tuple[str, list[Any], list[tuple]]:
        """範囲(アラームが指す finding)の条件。→ (WHERE の条件, 引数, 範囲の表)。

        範囲は SQL の文に書かず、表(外部データ `scopes`)にして渡し、finding と control・1時間の区切りで突き合わせる。
        文に OR で並べると、アラームの数に比例して文が大きくなり、何万件のアラームでは ClickHouse が断った(2026-12-16)。
        1つの範囲が何時間にもまたがるときは、1時間ごとの行に分ける(突き合わせを等号の join にするため)。
        範囲が値を決めているカラムの組(pattern)ごとに、そのカラムも join の等号に入れる。control と時間だけで突き合わせると、
        同じ時間の範囲全部と finding を1件ずつ比べることになり、6,500 件のアラームで1回の問い合わせが数分かかった
        (2026-12-16 VM)。組はアラームの種類ごとに決まるので、数は少ない。
        """
        table: list[tuple] = []
        for s in scopes:
            for c in s.dims:
                if c not in FINDING_DIMS:
                    raise ValueError("finding に無いカラム")
            start, end = to_utc_naive(s.start), to_utc_naive(s.end)
            hour = start.replace(minute=0, second=0, microsecond=0)
            dims = tuple(str(s.dims.get(c) or "") for c in FINDING_DIMS)
            pattern = ",".join(c for c, v in zip(FINDING_DIMS, dims) if v)
            while hour <= end:
                for control in s.controls:
                    table.append((control, hour, start, end, *dims, pattern))
                hour += timedelta(hours=1)
        if not table:
            return "", [], []
        parts = []
        for pattern in sorted({row[-1] for row in table}):
            keys = "".join(f" AND coalesce(f.{c}, '') = s.{c}" for c in pattern.split(",") if c)
            parts.append(
                f"SELECT f.finding_id FROM {self._table_as('finding', 'f')} "
                f"INNER JOIN (SELECT * FROM scopes WHERE pattern = '{pattern}') AS s "
                f"ON f.control = s.control AND toStartOfHour(f.event_time) = s.bucket{keys} "
                f"WHERE f.event_time >= s.start AND f.event_time <= s.end")
        where = f"finding_id IN ({' UNION ALL '.join(parts)}) AND {self._LIVE}"
        return where, [], table

    # 解消済み(最新の状態が resolved)の finding は、影響にも請求の明細にも数えない
    _LIVE = "coalesce(status, 'open') <> 'resolved'"

    _IMPACT = ("count(DISTINCT sub_token) AS subscribers, "
               "sum(CASE WHEN delta > 0 THEN delta ELSE 0 END) AS amount_over, "
               "sum(CASE WHEN delta < 0 THEN -delta ELSE 0 END) AS amount_under, count(*) AS findings")

    # 記録をまとめて指す finding(精算の行)。同じお金を、記録1件ずつの finding が別の側から指していることがある
    _LINE = "coalesce(ref_type, '') = 'settlement'"

    def line_findings(self, scopes: Iterable[Scope]) -> list[Row]:
        where, params, scope_rows = self._scope_sql(scopes)
        if not where:
            return []
        rows = self._run(
            f"SELECT ref_id, coalesce(partner_id, '') AS partner_id, coalesce(service, '') AS service, "
            f"coalesce(rating_group, '') AS rating_group, CAST(event_time AS DATE) AS day, delta, detail "
            f"FROM {self._table('finding')} WHERE {where} AND {self._LINE} ORDER BY ref_id", params, scope_rows)
        return [{**r, "day": str(r["day"])[:10], "delta": _num(r["delta"])} for r in rows]

    def record_sums(self, scopes: Iterable[Scope]) -> list[Row]:
        where, params, scope_rows = self._scope_sql(scopes)
        if not where:
            return []
        rows = self._run(
            f"SELECT coalesce(partner_id, '') AS partner_id, coalesce(service, '') AS service, "
            f"coalesce(rating_group, '') AS rating_group, CAST(event_time AS DATE) AS day, "
            f"sum(CASE WHEN delta > 0 THEN delta ELSE 0 END) AS amount_over, "
            f"sum(CASE WHEN delta < 0 THEN -delta ELSE 0 END) AS amount_under, count(*) AS findings "
            f"FROM {self._table('finding')} WHERE {where} AND NOT ({self._LINE}) "
            f"GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4", params, scope_rows)
        return [{**r, "day": str(r["day"])[:10], "amount_over": round(_num(r["amount_over"]), 2),
                 "amount_under": round(_num(r["amount_under"]), 2), "findings": int(r["findings"])} for r in rows]

    # 届かなかった記録を指す finding。相手先の分は精算の行の差額で見積もるので、ここでは自社の装置の分だけ
    LOSS_CONTROLS = ("MEDIATION_IN_OUT_DIFF", "FILE_COUNT_MISMATCH", "FILE_SEQUENCE_GAP")

    def loss_findings(self, scopes: Iterable[Scope]) -> list[Row]:
        where, params, scope_rows = self._scope_sql(scopes)
        if not where:
            return []
        marks = ", ".join("?" for _ in self.LOSS_CONTROLS)
        return self._run(
            f"SELECT control, coalesce(ne_token, '') AS ne_token, coalesce(source_file, '') AS source_file, event_time, detail "
            f"FROM {self._table('finding')} WHERE {where} AND control IN ({marks}) "
            f"AND coalesce(partner_id, '') = '' AND coalesce(ne_token, '') <> '' ORDER BY event_time",
            [*params, *self.LOSS_CONTROLS], scope_rows)

    def ne_rates(self, ne_tokens: Sequence[str], start: datetime, end: datetime) -> list[Row]:
        tokens = sorted(set(ne_tokens))
        if not tokens:
            return []
        marks = ", ".join("?" for _ in tokens)
        usage = self._run(
            f"SELECT ne_token, EXTRACT(HOUR FROM start_time) AS hour, count(rated_amount) AS rated_records, "
            f"sum(coalesce(rated_amount, 0)) AS rated_amount FROM {self._table('usage')} "
            f"WHERE start_time >= ? AND start_time < ? AND ne_token IN ({marks}) GROUP BY 1, 2",
            [start, end, *tokens])
        files = self._run(
            f"SELECT ne_token, count(*) AS files, sum(coalesce(declared_count, 0)) AS declared_records "
            f"FROM {self._table('file_event')} WHERE kind = 'TRAILER' AND arrived_at >= ? AND arrived_at < ? "
            f"AND ne_token IN ({marks}) GROUP BY ne_token", [start, end, *tokens])
        by_ne = {t: {"ne_token": t, "files": 0, "declared_records": 0, "by_hour": {}} for t in tokens}
        for r in usage:
            by_ne[r["ne_token"]]["by_hour"][int(r["hour"])] = {
                "rated_records": int(r["rated_records"]), "rated_amount": round(_num(r["rated_amount"]), 2)}
        for r in files:
            by_ne[r["ne_token"]].update(files=int(r["files"]), declared_records=int(r["declared_records"]))
        return list(by_ne.values())

    def first_arrival(self, scopes: Iterable[Scope]) -> datetime | None:
        where, params, scope_rows = self._scope_sql(scopes)
        if not where:
            return None
        found = f"(SELECT ref_type, ref_id, source_file, event_time FROM {self._table('finding')} WHERE {where})"
        # 記録の表は (時刻, ID) の順に並んでいる。finding の event_time は記録の時刻(利用は開始時刻、チャージは ts)なので、
        # 組で探すと索引が効き、当たる行だけを読む。ID だけで join すると、記録の表を全部読んで1回に2分かかった
        # (2026-12-17 VM、利用 2.2 億行)。ClickHouse の min() は、行が無いと NULL ではなく 1970 年を返すので minOrNull
        keyed = (("usage", "usage", "(start_time, record_id)"), ("recharge", "recharge", "(ts, recharge_id)"))
        by_file = (("settlement", "settlement_line"), ("file", "file_event"))
        sql = " UNION ALL ".join(
            [f"SELECT minOrNull(arrived_at) AS first_at FROM {self._table(table)} WHERE {key} IN "
             f"(SELECT event_time, assumeNotNull(ref_id) FROM {found} WHERE ref_type = '{ref_type}')"
             for ref_type, table, key in keyed]
            + [f"SELECT minOrNull(arrived_at) AS first_at FROM {self._table(table)} WHERE source_file IN "
               f"(SELECT assumeNotNull(source_file) FROM {found} WHERE ref_type = '{ref_type}')"
               for ref_type, table in by_file])
        joins = keyed + by_file
        rows = self._run(f"SELECT min(first_at) AS first_at FROM ({sql}) x", list(params) * len(joins), scope_rows)
        return rows[0]["first_at"] if rows and rows[0]["first_at"] is not None else None

    def impact(self, scopes: Iterable[Scope], *, records_only: bool = False) -> Row:
        where, params, scope_rows = self._scope_sql(scopes)
        if where and records_only:
            where = f"{where} AND NOT ({self._LINE})"
        empty = {"subscribers": 0, "amount_over": 0.0, "amount_under": 0.0, "findings": 0, "by_circle": []}
        if not where:
            return empty
        table = self._table("finding")
        total = self._run(f"SELECT {self._IMPACT} FROM {table} WHERE {where}", params, scope_rows)[0]
        if not total["findings"]:
            return empty
        by_circle = self._run(f"SELECT coalesce(circle, '') AS circle, {self._IMPACT} FROM {table} WHERE {where} "
                              f"GROUP BY 1 ORDER BY amount_over DESC, 1", params, scope_rows)

        def fix(row: Row) -> Row:
            return {**row, "subscribers": int(row["subscribers"]), "findings": int(row["findings"]),
                    "amount_over": round(_num(row["amount_over"]), 2),
                    "amount_under": round(_num(row["amount_under"]), 2)}

        return {**fix(total), "by_circle": [fix(r) for r in by_circle]}

    def affected_subscribers(self, scopes: Iterable[Scope]) -> list[Row]:
        return self._affected(scopes, "", [], "amount_over DESC, amount_under DESC, sub_token")

    def affected_page(self, scopes: Iterable[Scope], after: str | None, limit: int, *,
                      by_amount: bool = False, after_amount: Decimal | None = None) -> list[Row]:
        if by_amount:
            # 集計した額で続きを決めるので HAVING。額は Decimal のまま比べる(浮動小数にすると同じ額が割れる)
            having = (" HAVING amount_over < toDecimal128(?, 2) OR "
                      "(amount_over = toDecimal128(?, 2) AND sub_token > ?)")
            args = [str(after_amount), str(after_amount), after]
            if not (after and after_amount is not None):
                having, args = "", []
            return self._affected(scopes, "", [], f"amount_over DESC, sub_token LIMIT {int(limit)}", having, args)
        extra, args = (" AND sub_token > ?", [after]) if after else ("", [])
        return self._affected(scopes, extra, args, f"sub_token LIMIT {int(limit)}")

    def _affected(self, scopes: Iterable[Scope], extra: str, extra_params: list[Any], order: str,
                  having: str = "", having_params: Sequence[Any] = ()) -> list[Row]:
        where, params, scope_rows = self._scope_sql(scopes)
        if not where:
            return []
        rows = self._run(
            f"SELECT sub_token, max(circle) AS circle, "
            f"sum(CASE WHEN delta > 0 THEN delta ELSE 0 END) AS amount_over, "
            f"sum(CASE WHEN delta < 0 THEN -delta ELSE 0 END) AS amount_under, count(*) AS findings, "
            f"min(CASE WHEN delta > 0 THEN event_time END) AS first_over_at "
            f"FROM {self._table('finding')} WHERE sub_token IS NOT NULL AND ({where}){extra} "
            f"GROUP BY sub_token{having} ORDER BY {order}", [*params, *extra_params, *having_params], scope_rows)
        return [{"sub_token": r["sub_token"], "circle": r["circle"], "amount_over": round(_num(r["amount_over"]), 2),
                 "amount_under": round(_num(r["amount_under"]), 2), "findings": int(r["findings"]),
                 "first_over_at": _out(r["first_over_at"])} for r in rows]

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
            # 加入者の数は近似(誤差 1% ほど)。正確に数えると 1 日分で 30〜60 秒かかり、copilot の答えが遅れた(VM)
            f"uniq(sub_token) AS subscribers FROM {self._table('usage')} "
            f"WHERE start_time >= ? AND start_time < ?{path_sql}{group}{order}",
            [to_utc_naive(start), to_utc_naive(end), *path_params])
        return [{**{c: r[c] for c in columns}, "count": int(r["count"]), "quantity": _num(r["quantity"]),
                 "amount": round(_num(r["amount"]), 2), "subscribers": int(r["subscribers"])} for r in rows]

    def usage_counts(self, start: datetime, end: datetime, group_by: Sequence[str]) -> list[Row]:
        # 加入者の数(count DISTINCT)を数えないぶん軽い。まとめ直しのたびに 1 日分を読むので、ここが重いと
        # インシデントが出るまでの時間に効く(2026-12-17 VM、加入者まで数えると 1 回 70〜84 秒)
        columns = [self._column(c) for c in group_by]
        select = "".join(f"coalesce({c}, '') AS {c}, " for c in columns)
        positions = ", ".join(str(i) for i in range(1, len(columns) + 1))
        group = f" GROUP BY {positions}" if columns else ""
        rows = self._run(f"SELECT {select}count(*) AS count FROM {self._table('usage')} "
                         f"WHERE start_time >= ? AND start_time < ?{group}", [to_utc_naive(start), to_utc_naive(end)])
        return [{**{c: r[c] for c in columns}, "count": int(r["count"])} for r in rows]

    # --- 原因の根拠に使う ---
    def log_events(self, event: str, start: datetime, end: datetime) -> list[Row]:
        """ログの出来事(start <= ts <= end)。本文はマスク済み。"""
        columns = ", ".join(name for name, _ in COLUMNS["log_event"])
        rows = self._run(f"SELECT {columns} FROM {self._table('log_event')} WHERE event = ? AND ts >= ? AND ts <= ? "
                         f"ORDER BY ts", [event, to_utc_naive(start), to_utc_naive(end)])
        return [self._decode("log_event", r) for r in rows]
