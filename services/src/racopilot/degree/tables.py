"""程度側の表: 指定した幅で、見るものごとに、軸の値を過去と比べて並べる。

## 何を比べるか
- いま: `[end - width, end)` に起きた分のうち、`as_of` までに届いていた分。
- 過去: 同じ幅を、比べ方の周期(前の日・前の週の同じ曜日)だけ前にずらした分のうち、同じだけ前の時点
  (`as_of - k × 周期`)までに届いていた分。「その時点で分かっていたこと」どうしで比べるので、ふだんから遅れて
  届く装置の分を、いまだけ 0 として比べることがない(D1)。何も届かなくなれば、いまの値だけが下がる(D2〜D4)。
- 過去の回数は、ストアにある一番古いデータまでの全部。人が決める数は無い。

## 並べ方
線は引かない。軸の値ごとに、比べ方ごとの物差しを並べて返す。
- `median` `min` `max`: 過去の値の中央・最小・最大。
- `z`: 過去の中央からの離れ方を、過去のばらつき(中央からの絶対差の中央。それが 0 なら平均の絶対差)で
  割ったもの。過去が全部同じ値なのに今だけ違えば `beyond: true`(z は出さない)。
- `pct`: 過去の値のうち、いまより小さいものの割合。
- `ratio`: いま ÷ 過去の中央。
並べる順は `rank_by`(比べ方)の離れ方の大きい順。過去が2回未満の比べ方では、物差しを出さない。

## ストア
- 利用記録: キャッシュ `usage_bucket`(`cache`)だけを読む。生の記録は読まない。幅の端と「届いていた分」は、
  キャッシュの区切り(`cache.BUCKET_SECONDS`)に丸まる。いまと過去に同じ丸め方を当てるので、比べ方は崩れない。
- どの表も `FINAL` で読む。キャッシュはキーで置き換えて冪等を守るので、置き換える前の版や「消した」マーカーが裏で
  まとめ直される前に読んでも、キーごとに最新の版の1行だけを数える。
- チャージ・ログ・ファイル・精算: 量が少ないので、生の記録(同じ ID を畳んだもの)から直接数える。
"""
from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from . import cache

BASES = {"day": timedelta(days=1), "week": timedelta(days=7)}


@dataclass(frozen=True)
class Watch:
    name: str
    table: str                          # 読む表
    time: str                           # 「起きた時刻」の式
    arrival: str                        # 「届いた時刻」の式
    axes: tuple[tuple[str, str], ...]   # (軸の名前, 式)
    measures: tuple[tuple[str, str], ...]   # (見るものの名前, 集計の式)
    where: str = "1"
    cached: bool = False                # キャッシュの表(軸と軸の値を行に持つ)か
    limited: tuple[tuple[str, tuple[str, ...]], ...] = ()   # (見るもの, それを出す軸)。書いていない見るものは全部の軸

    def shows(self, measure: str, axis: str) -> bool:
        axes = dict(self.limited).get(measure)
        return axes is None or axis in axes

    def describe(self) -> dict[str, Any]:
        out = {"watch": self.name, "axes": [a for a, _ in self.axes], "measures": [m for m, _ in self.measures]}
        if self.limited:
            out["measure_axes"] = {m: list(a) for m, a in self.limited}
        return out


WATCHES: tuple[Watch, ...] = (
    Watch("usage", "usage_bucket", "bucket", "arrived_bucket",
          tuple((a, a) for a in ("all", *cache.AXES)),
          (("records", "sum(records)"), ("quantity", "sum(quantity)"), ("subscribers", "uniqHLL12Merge(subscribers)"),
           ("lag_seconds", "if(sum(records) = 0, NULL, sum(lag_seconds) / sum(records))")),
          cached=True, limited=(("subscribers", cache.COUNTED),)),
    Watch("files", "file_event", "arrived_at", "arrived_at",
          (("all", "''"), ("ne_token", "ifNull(ne_token, '')"), ("stream", "ifNull(stream, '')"),
           ("partner_id", "ifNull(partner_id, '')")),
          # 見出しの行の数(届き始めたファイル)と、締めの行の数(最後まで届いたファイル)を別に数える。締めの行が
          # 来ないファイルは、確定側(件数の差は締めの行が届いた時に見る)では拾えないので、ここで見る。
          # 件数を持つのは締めの行だけ。作成時刻(created_at)は見出しの行で数える
          (("files", "countIf(kind = 'HEADER')"), ("completed", "countIf(kind = 'TRAILER')"),
           ("declared_records", "sumIf(ifNull(declared_count, 0), kind = 'TRAILER')"),
           ("transfer_seconds", "avgIfOrNull(dateDiff('millisecond', created_at, arrived_at) / 1000.0, "
                                "kind = 'HEADER' AND created_at IS NOT NULL)")),
          where="kind IN ('HEADER', 'TRAILER')"),
    Watch("recharge", "recharge", "ts", "arrived_at",
          (("all", "''"), ("channel", "ifNull(channel, '')"), ("circle", "ifNull(circle, '')")),
          (("recharges", "count()"), ("amount", "toFloat64(sum(ifNull(amount, 0)))"),
           ("subscribers", "uniq(ifNull(sub_token, ''))"))),
    Watch("log", "log_event", "ts", "arrived_at",
          (("all", "''"), ("ne_token", "ifNull(ne_token, '')"), ("level", "ifNull(level, '')"),
           ("ne_level", "concat(ifNull(ne_token, ''), '|', ifNull(level, ''))"),
           ("event", "ifNull(event, '')"), ("component", "ifNull(component, '')")),
          (("events", "count()"),)),
    Watch("settlement", "settlement_line", "arrived_at", "arrived_at",
          (("all", "''"), ("partner_id", "ifNull(partner_id, '')")),
          (("lines", "count()"), ("record_count", "sum(ifNull(record_count, 0))"),
           ("settled_amount", "toFloat64(sum(ifNull(settled_amount, 0)))"))),
)
_BY_NAME = {w.name: w for w in WATCHES}
_AVERAGES = {"lag_seconds", "transfer_seconds"}     # 平均: 届いたものが無いと値が無い(0 ではない)


def watches() -> list[dict[str, Any]]:
    return [w.describe() for w in WATCHES]


def _lit(t: datetime) -> str:
    return f"toDateTime64('{t.astimezone(UTC).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]}', 3, 'UTC')"


def _earliest(client: Any, w: Watch) -> datetime | None:
    row = client.query(f"SELECT min({w.time}) FROM {w.table} FINAL WHERE {w.where}").result_rows
    value = row[0][0] if row else None
    if value is None or value.year < 1971:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _periods(start: datetime, period: timedelta, earliest: datetime | None) -> int:
    if earliest is None or start <= earliest:
        return 0
    return int((start - earliest) / period)


def _series(client: Any, w: Watch, end: datetime, width: timedelta, as_of: datetime, period: timedelta,
            ks: Sequence[int]) -> dict[tuple[str, str, str], dict[int, Any]]:
    """{(見るもの, 軸, 軸の値): {k: 値}}。k = 0 がいま、k = 1.. が過去。"""
    ranges, cases = [], []
    for k in ks:
        s, e = end - width - k * period, end - k * period
        cond = f"({w.time} >= {_lit(s)} AND {w.time} < {_lit(e)})"
        ranges.append(cond)
        cases += [cond, str(k)]
    k_expr = f"multiIf({', '.join(cases)}, -1)"
    period_ms = int(period.total_seconds() * 1000)
    measures = ", ".join(f"{expr} AS m_{name}" for name, expr in w.measures)
    if w.cached:        # キャッシュは、軸と軸の値をすでに行に持つ
        cols = ", ".join(f"'{name}'" for name, _ in w.axes)
        source, axis_where = "", f" AND col IN ({cols})"
    else:
        pairs = ", ".join(f"('{name}', toString({expr}))" for name, expr in w.axes)
        source, axis_where = f" ARRAY JOIN [{pairs}] AS kv", ""
    col_val = "col, val" if w.cached else "kv.1 AS col, kv.2 AS val"
    sql = f"""
        SELECT k, {col_val}, {measures}
        FROM (SELECT *, {k_expr} AS k FROM {w.table} FINAL
              WHERE {w.where}{axis_where} AND ({' OR '.join(ranges)})){source}
        WHERE k >= 0 AND {w.arrival} <= {_lit(as_of)} - toIntervalMillisecond(k * {period_ms})
        GROUP BY k, col, val"""
    result = client.query(sql)
    names = [n for n, _ in w.measures]
    out: dict[tuple[str, str, str], dict[int, Any]] = {}
    for row in result.result_rows:
        k, col, val = int(row[0]), row[1], row[2]
        for name, value in zip(names, row[3:]):
            out.setdefault((name, col, val), {})[k] = None if value is None else float(value)
    return out


def _yardsticks(now: float | None, past: list[float]) -> dict[str, Any]:
    out: dict[str, Any] = {"past": past}
    if now is None or len(past) < 2:
        return out
    med = statistics.median(past)
    mad = statistics.median([abs(x - med) for x in past])
    out.update(median=med, min=min(past), max=max(past),
               pct=sum(1 for x in past if x < now) / len(past),
               ratio=None if med == 0 else now / med)
    spread = 1.4826 * mad
    if spread == 0:     # 過去の半分以上が同じ値: 平均の絶対差で測る(正規分布なら標準偏差 ≈ 1.2533 × 平均の絶対差)
        spread = 1.2533 * statistics.fmean(abs(x - med) for x in past)
    if spread > 0:
        out["z"] = (now - med) / spread
        out["beyond"] = False
    else:               # 過去が全部同じ値
        out["z"] = 0.0 if now == med else None
        out["beyond"] = now != med
    return out


def _score(entry: dict[str, Any], basis: str) -> float:
    y = entry.get(basis) or {}
    if y.get("beyond"):
        return math.inf
    z = y.get("z")
    return -1.0 if z is None else abs(z)


def tables(client: Any, *, end: datetime, width: timedelta, as_of: datetime | None = None,
           bases: Sequence[str] = ("day", "week"), rank_by: str | None = None, watch: str | None = None,
           measure: str | None = None, axis: str | None = None, limit: int = 50) -> dict[str, Any]:
    """見るもの × 軸 ごとの表。幅・終わり・時点は問い合わせる側が決める。"""
    if width <= timedelta(0):
        raise ValueError("幅は正の長さにする")
    as_of = as_of or end
    usable = [b for b in bases if b in BASES and BASES[b] >= width]
    if not usable:
        raise ValueError("幅が比べ方の周期より長い")
    rank_by = rank_by if rank_by in usable else usable[-1]
    chosen = [_BY_NAME[watch]] if watch else list(WATCHES)
    if watch and watch not in _BY_NAME:
        raise ValueError("知らない見るもの")
    out_tables: list[dict[str, Any]] = []
    periods: dict[str, dict[str, int]] = {}
    for w in chosen:
        earliest = _earliest(client, w)
        data: dict[str, dict[tuple[str, str, str], dict[int, Any]]] = {}
        for b in usable:
            n = _periods(end - width, BASES[b], earliest)
            periods.setdefault(w.name, {})[b] = n
            data[b] = _series(client, w, end, width, as_of, BASES[b], range(n + 1))
        keys = sorted(set().union(*[set(d) for d in data.values()]))
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for name, col, val in keys:
            if (measure and name != measure) or (axis and col != axis) or not w.shows(name, col):
                continue
            zero = None if name in _AVERAGES else 0.0
            entry: dict[str, Any] = {"value": val}
            now = next((d.get((name, col, val), {}).get(0, zero) for d in data.values()), zero)
            entry["now"] = now
            for b in usable:
                series = data[b].get((name, col, val), {})
                past = [series.get(k, zero) for k in range(1, periods[w.name][b] + 1)]
                entry[b] = _yardsticks(now, [x for x in past if x is not None])
            grouped.setdefault((name, col), []).append(entry)
        for (name, col), rows in sorted(grouped.items()):
            rows.sort(key=lambda e: (-_score(e, rank_by), e["value"]))
            for r in rows:
                for b in usable:
                    if r[b].get("z") is not None and not math.isfinite(r[b]["z"]):
                        r[b]["z"] = None
            out_tables.append({"watch": w.name, "measure": name, "axis": col, "rows": rows[:limit],
                               "values": len(rows)})
    return {"end": end, "width_seconds": width.total_seconds(), "as_of": as_of, "bases": usable,
            "rank_by": rank_by, "periods": periods, "tables": out_tables}
