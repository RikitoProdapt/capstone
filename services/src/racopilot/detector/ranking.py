"""程度側: 順位表、場所の特定、VOLUME_SHIFT アラーム(docs/contracts.md 5.2)。

きっかけは利用記録の到着(`on_usage_arrived`)。時計では動かない。人が合わせるしきい値は無い。
比べる相手は、その場所自身の過去の各日の同じ時刻帯だけ。

## 場所の特定のやり方

全体が範囲の中に収まっていても、ある値(例: 装置 G1)が自分の範囲の外にあれば、そこから特定を始める。
全体の合計で門前払いにはしない。手順は `locate` と `drill` の説明に書いてある。要点:

1. 出発点は、順位表の値のうち自分の過去の範囲の外にあるもの(割合の大きい順)と、範囲の外にあるときの全体。
2. 出発点の中で、まだ使っていないカラムを1つずつ切る。「その値を除くと残りが残り自身の範囲に戻り」、かつ
   「その値自身が自分の範囲の外にある」値に絞る。候補が複数なら、残りがふだん(中央値)に最も近くなる値、
   同じなら狭いほう。絞った中で繰り返し、候補が無くなったら止まる。
   値がその場所の全部を占めるときは、絞っても何も分からないので候補にしない。
3. 場所の言い方をそろえる(その場所の全部を占める値を足してから、外しても同じ場所を指す絞り込みを大ざっぱな
   ものから外す)。別の出発点から同じ記録にたどり着いたものは、同じ言い方になり、1つのアラームになる。
4. 広い場所と一緒に動いているだけの狭い場所と、狭い場所で説明がつく広い場所は、アラームにしない。

遅れ(lag)は平均なので足し引きできない。残りの遅れは「遅れの合計 ÷ 件数」を残りについて計算し直して求める。

## 既知の限界

- 過去が2日分に満たないうちは範囲が作れないので、特定もアラームもしない(順位表は1日分あれば出す)。
- 過去の日数が少ないうちは、値が偶然に範囲の外へ出ることがある(n 日分で 2/(n+1) 程度)。その値は場所として出る。
- 同じ場所の中で2つのずれが重なると、1つの値を除いても残りが戻らないので、そこで絞り込みが止まる
  (別の出発点から狭い場所が見つかれば、広いほうは 4 で落ちる)。
"""
from __future__ import annotations

import hashlib
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Sequence

from psycopg.types.json import Jsonb

from ..analytics import MEASURES, SLICE_COLUMNS, AnalyticsStore, SliceValue
from .pgutil import aware, pg_conn, rows, utc_now

log = logging.getLogger(__name__)
WINDOW_HOURS = 1.0
CONTROL = "VOLUME_SHIFT"
_INTERNAL = ("count", "quantity", "amount", "lag", "lag_sum", "subscribers")
Path = tuple[tuple[str, str], ...]


def in_range(value: float, history: Sequence[float]) -> bool:
    """過去の最小〜最大の中か。浮動小数の誤差の分だけ余裕を見る。"""
    low, high = min(history), max(history)
    slack = 1e-9 * max(abs(low), abs(high), 1.0)
    return low - slack <= value <= high + slack


class Slicer:
    """1回の評価の間、置き場への問い合わせを覚えておく。"""

    def __init__(self, store: AnalyticsStore, window_end: datetime, window_hours: float = WINDOW_HOURS):
        self.store = store
        self.window_end = window_end
        self.window_hours = window_hours
        self._totals: dict[Path, dict[str, SliceValue]] = {}
        self._values: dict[tuple[str, Path], dict[str, dict[str, SliceValue]]] = {}

    def total(self, path: Path) -> dict[str, SliceValue]:
        key = tuple(sorted(path))
        if key not in self._totals:
            if hasattr(self.store, "total_all"):
                self._totals[key] = self.store.total_all(self.window_end, self.window_hours, key)
            else:
                self._totals[key] = {m: self.store.slice_total(m, self.window_end, self.window_hours, key)
                                     for m in _INTERNAL}
        return self._totals[key]

    def total_excluding(self, path: Path, exclude: Sequence[Path]) -> dict[str, SliceValue] | None:
        """path の中で、exclude のどの場所にも当たらない記録の合計。置き場が対応していなければ None。"""
        if not hasattr(self.store, "total_all"):
            return None
        return self.store.total_all(self.window_end, self.window_hours, tuple(sorted(path)),
                                    exclude=[tuple(sorted(e)) for e in exclude])

    def values(self, column: str, path: Path) -> dict[str, dict[str, SliceValue]]:
        """測りもの -> 値 -> SliceValue"""
        key = (column, tuple(sorted(path)))
        if key not in self._values:
            if hasattr(self.store, "slice_all"):
                data = self.store.slice_all(column, self.window_end, self.window_hours, key[1])
            else:
                data = {m: self.store.slice_values(m, column, self.window_end, self.window_hours, key[1])
                        for m in _INTERNAL}
            self._values[key] = {m: {v.value: v for v in values} for m, values in data.items()}
        return self._values[key]


def _remainder(measure: str, total: dict[str, SliceValue], part: dict[str, SliceValue]) -> tuple[float, list[float]]:
    """ある値を除いた残りの「いま」と過去。"""
    if measure != "lag":
        t, p = total[measure], part[measure]
        return t.now - p.now, [a - b for a, b in zip(t.history, p.history)]

    def ratio(lag_sum: float, count: float) -> float:
        return lag_sum / count if count > 0 else 0.0

    ts, ps, tc, pc = total["lag_sum"], part["lag_sum"], total["count"], part["count"]
    return (ratio(ts.now - ps.now, tc.now - pc.now),
            [ratio(a - b, c - d) for a, b, c, d in zip(ts.history, ps.history, tc.history, pc.history)])


def _is_whole(total: dict[str, SliceValue], part: dict[str, SliceValue]) -> bool:
    t, p = total["count"], part["count"]
    return t.now == p.now and t.history == p.history


def drill(measure: str, slicer: Slicer, columns: Sequence[str], start: Path = ()) -> Path | None:
    """`start` の場所から中へ絞る。`start` が自分の範囲の中なら None。絞った先を、そろえた言い方で返す。"""
    path: Path = tuple(start)
    while True:
        total = slicer.total(path)
        if len(total[measure].history) < 2 or in_range(total[measure].now, total[measure].history):
            return None if path == tuple(start) else _canonical(path, slicer, columns)
        best: tuple | None = None
        used = {c for c, _ in path}
        for index, column in enumerate(columns):
            if column in used:
                continue
            by_measure = slicer.values(column, path)
            for value in by_measure[measure]:
                part = {m: by_measure[m][value] for m in _INTERNAL}
                if _is_whole(total, part) or in_range(part[measure].now, part[measure].history):
                    continue
                rest_now, rest_history = _remainder(measure, total, part)
                if not in_range(rest_now, rest_history):
                    continue
                usual = median(rest_history)
                residual = abs(rest_now - usual) / max(abs(usual), 1e-12)
                key = (round(residual, 9), abs(median(part[measure].history)), index, value)
                if best is None or key < best[0]:
                    best = (key, column, value)
        if best is None:
            return _canonical(path, slicer, columns)
        path = (*path, (best[1], best[2]))


def _same(a: SliceValue, b: SliceValue) -> bool:
    return a.now == b.now and a.history == b.history


def _contains(slicer: Slicer, broad: Path, narrow: Path) -> bool:
    """narrow の記録が、すべて broad の中にあるか。"""
    b, n = dict(broad), dict(narrow)
    if any(c in n and n[c] != v for c, v in b.items()):
        return False
    both = tuple(sorted({**b, **n}.items()))
    return _same(slicer.total(both)["count"], slicer.total(narrow)["count"])


def _usual_share(measure: str, slicer: Slicer, broad: Path, narrow: Path) -> bool:
    """narrow が broad に占める割合が、過去の各日の割合の範囲に収まっているか(= broad と一緒に動いているだけか)。"""
    n, b = slicer.total(narrow)[measure], slicer.total(broad)[measure]
    if b.now == 0:
        return False
    history = [x / y for x, y in zip(n.history, b.history) if y != 0]
    return len(history) >= 2 and in_range(n.now / b.now, history)


def locate(measure: str, slicer: Slicer, columns: Sequence[str] = SLICE_COLUMNS) -> list[Path]:
    """ずれている場所を、すべて返す(無ければ空)。

    1. 出発点: 順位表の値のうち、自分の過去の範囲の外にあるもの(全体の差に占める割合の大きい順)。
       全体が範囲の外なら、全体(絞り込みなし)も出発点にする。全体が範囲の中でも、値が外なら出発点になる。
    2. 出発点ごとに `drill` で中へ絞り、言い方をそろえて、同じ場所を1つにする。
    3. 広い場所と一緒に動いているだけの狭い場所を落とす: 見つかった別の場所 G が F を含み、F が G に占める割合が
       ふだんの割合の範囲に収まっているなら、F は G のずれの一部にすぎない(例: 全体が均等に減ったときの各値、
       装置 X の data が減ったときの「X の data のうちタリフ T1」)。
    4. 狭い場所で説明がつく広い場所を落とす: 狭いほうから順に見て、残した場所に当たる記録を除くと
       残りが自分の範囲に戻る場所は、それ自身のアラームにしない。
    """
    top = slicer.total(())
    if len(top[measure].history) < 2:
        return []
    share_measure = "lag_sum" if measure == "lag" else measure
    starts: list[tuple[float, Path]] = []
    if not in_range(top[measure].now, top[measure].history):
        starts.append((math.inf, ()))
    for column in columns:
        by_measure = slicer.values(column, ())
        for value, series in by_measure[measure].items():
            if not in_range(series.now, series.history):
                starts.append((abs(_diff(by_measure[share_measure][value])), ((column, value),)))
    starts.sort(key=lambda s: (-s[0], s[1]))
    found: list[Path] = []
    for _, start in starts:
        if start == ():
            path = drill(measure, slicer, columns, ())
            path = () if path is None else path
        else:
            path = drill(measure, slicer, columns, start)
            path = _canonical(start, slicer, columns) if path is None else path
        if path not in found:
            found.append(path)

    def breadth(path: Path) -> float:
        return median(slicer.total(path)["count"].history)

    found = [f for f in found
             if not any(g != f and _contains(slicer, g, f) and _usual_share(measure, slicer, g, f) for g in found)]
    kept: list[Path] = []
    for path in sorted(found, key=lambda f: (breadth(f), len(f) == 0, f)):
        inside = [k for k in kept if k]
        if inside:
            rest = slicer.total_excluding(path, inside)
            if rest is not None and len(rest[measure].history) >= 2 and in_range(rest[measure].now,
                                                                                rest[measure].history):
                continue
        kept.append(path)
    return sorted(kept)


def _canonical(path: Path, slicer: Slicer, columns: Sequence[str]) -> Path:
    """同じ場所を、いちばん短く・いちばん細かい言い方にそろえる。

    切る順番によって、同じ記録の集まりが別の言い方になることがある(例: 「csv 形式 かつ CIRCLE02」と
    「装置 NE_B」が同じ記録を指す)。そこで、(1) その場所の全部を占めている値(その場所なら必ずその値)を
    言い方に足し、(2) 外しても場所が変わらない絞り込みを、ふだんの量が大きい(大ざっぱな)ものから順に外す。
    """
    if not path:
        return path
    here = slicer.total(path)
    kept = list(path)
    used = {c for c, _ in path}
    for column in columns:
        if column in used:
            continue
        by_measure = slicer.values(column, path)
        for value in by_measure["count"]:
            if _is_whole(here, {"count": by_measure["count"][value]}):
                kept.append((column, value))

    def breadth(element: tuple[str, str]) -> float:
        series = slicer.values(element[0], ())["count"].get(element[1])
        return median(series.history) if series and series.history else 0.0

    for element in sorted(kept, key=lambda e: (-breadth(e), e)):
        if len(kept) < 2:
            break
        without = tuple(e for e in kept if e != element)
        a, b = here["count"], slicer.total(without)["count"]
        if a.now == b.now and a.history == b.history:
            kept = list(without)
    return tuple(sorted(kept))


@dataclass
class Located:
    measure: str
    path: Path
    now: float
    usual_median: float
    usual_min: float
    usual_max: float
    share: float
    missing_records: float      # ふだん − いま(件数)。増えているときは 0
    missing_amount: float       # ふだん − いま(金額)。増えているときは 0
    missing_subscribers: float


def _stats(value: SliceValue) -> tuple[float, float, float]:
    return median(value.history), min(value.history), max(value.history)


def _diff(value: SliceValue) -> float:
    return value.now - median(value.history) if value.history else 0.0


def compute_ranking(slicer: Slicer, columns: Sequence[str] = SLICE_COLUMNS) -> list[dict[str, Any]]:
    """順位表の行。差 = いま − ふだんの中央値、share = 全体の差に占める割合。線は引かない(全部出す)。

    遅れは平均なので、share は「遅れの合計」の差で出す(その値が全体の遅れの増減のどれだけを占めるか)。
    """
    total = slicer.total(())
    if not total["count"].history:
        return []
    out = []
    for measure in MEASURES:
        share_measure = "lag_sum" if measure == "lag" else measure
        total_diff = _diff(total[share_measure])
        for column in columns:
            by_measure = slicer.values(column, ())
            for value, series in by_measure[measure].items():
                usual, low, high = _stats(series)
                share = _diff(by_measure[share_measure][value]) / total_diff if total_diff else 0.0
                out.append({"measure": measure, "column_name": column, "value": value, "now": series.now,
                            "usual_median": usual, "usual_min": low, "usual_max": high, "diff": series.now - usual,
                            "share": share, "out_of_range": not in_range(series.now, series.history)})
    return out


def locate_all(slicer: Slicer, columns: Sequence[str] = SLICE_COLUMNS) -> list[Located]:
    top = slicer.total(())
    found = []
    for measure in MEASURES:
        share_measure = "lag_sum" if measure == "lag" else measure
        top_diff = _diff(top[share_measure])
        for path in locate(measure, slicer, columns):
            here = slicer.total(path)
            series = here[measure]
            if in_range(series.now, series.history):       # 特定した場所が、自分の範囲の外にあるときだけ出す
                continue
            usual, low, high = _stats(series)
            found.append(Located(
                measure=measure, path=path, now=series.now, usual_median=usual, usual_min=low, usual_max=high,
                share=_diff(here[share_measure]) / top_diff if top_diff else 0.0,
                missing_records=max(0.0, -_diff(here["count"])), missing_amount=max(0.0, -_diff(here["amount"])),
                missing_subscribers=max(0.0, -_diff(here["subscribers"]))))
    return found


def _alarm_id(measure: str, path: Path, bucket_start: datetime) -> str:
    text = "|".join([CONTROL, measure, *[f"{c}={v}" for c, v in path], bucket_start.isoformat()])
    return "DEG-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def _path_json(path: Path) -> list[dict[str, str]]:
    return [{"column": c, "value": v} for c, v in path]


def write_ranking(conn: Any, entries: list[dict[str, Any]], window_end: datetime, now: datetime) -> None:
    conn.execute("DELETE FROM ranking_entry")
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO ranking_entry (measure, column_name, value, window_end, now, usual_median, usual_min, "
            "usual_max, diff, share, out_of_range, computed_at) VALUES (%(measure)s, %(column_name)s, %(value)s, "
            "%(window_end)s, %(now)s, %(usual_median)s, %(usual_min)s, %(usual_max)s, %(diff)s, %(share)s, "
            "%(out_of_range)s, %(computed_at)s)",
            [{**e, "window_end": window_end, "computed_at": now} for e in entries])


def upsert_degree_alarms(conn: Any, located: list[Located], window_end: datetime, now: datetime,
                         window_hours: float = WINDOW_HOURS) -> bool:
    """特定した場所をアラームにする。変わったことがあれば True。

    - 同じ測りもの・同じ場所の開いているアラームがあれば、それを更新する。評価の時刻(いまの窓の終わり)が
      進んでいれば `observations` を1つ増やす。同じ時刻の再評価では増やさない。
    - 記録が減っている場所は、「ふだん − いま」を取り漏れの見積もりとして積む(`amount_under`、`count`)。
      窓が重なる分を二重に数えないよう、前回から進んだ時間の割合だけ足す。
    - 今回特定されなかった開いているアラームは `cleared` にする。
    """
    window = timedelta(hours=window_hours)
    existing = {(a["degree"]["measure"], tuple((p["column"], p["value"]) for p in a["degree"]["path"])): a
                for a in rows(conn, "SELECT * FROM alarm WHERE control = %s AND side = 'degree' AND status = 'open' "
                                    "FOR UPDATE", (CONTROL,))}
    changed = False
    seen = set()
    for loc in located:
        key = (loc.measure, loc.path)
        seen.add(key)
        degree = {"measure": loc.measure, "now": loc.now, "usual_median": loc.usual_median,
                  "usual_min": loc.usual_min, "usual_max": loc.usual_max, "share": loc.share,
                  "path": _path_json(loc.path), "direction": "drop" if loc.now < loc.usual_min else "rise"}
        previous = existing.get(key)
        if previous is None:
            bucket = window_end.replace(minute=0, second=0, microsecond=0)
            degree["observations"] = 1
            degree["estimate"] = {"missing_records": loc.missing_records, "missing_amount": loc.missing_amount,
                                  "subscribers": loc.missing_subscribers}
            conn.execute(
                "INSERT INTO alarm (alarm_id, side, control, dims, bucket_start, count, amount_over, amount_under, "
                "subscribers, first_event_time, last_event_time, first_detected_at, updated_at, status, degree) "
                "VALUES (%s, 'degree', %s, %s, %s, %s, 0, %s, %s, %s, %s, %s, %s, 'open', %s) "
                "ON CONFLICT (alarm_id) DO UPDATE SET status = 'open', updated_at = EXCLUDED.updated_at, "
                "last_event_time = EXCLUDED.last_event_time, degree = EXCLUDED.degree || jsonb_build_object("
                "'observations', coalesce((alarm.degree->>'observations')::int, 0) + 1)",
                (_alarm_id(loc.measure, loc.path, bucket), CONTROL, Jsonb(dict(loc.path)), bucket,
                 round(loc.missing_records), round(loc.missing_amount, 2), round(loc.missing_subscribers),
                 window_end - window, window_end, now, now, Jsonb(degree)))
            changed = True
            continue
        last = aware(previous["last_event_time"]) or window_end
        old = previous["degree"]
        estimate = dict(old.get("estimate") or {"missing_records": 0.0, "missing_amount": 0.0, "subscribers": 0.0})
        advanced = window_end > last
        if advanced:
            fraction = min(1.0, (window_end - last) / window)
            estimate["missing_records"] += loc.missing_records * fraction
            estimate["missing_amount"] += loc.missing_amount * fraction
            estimate["subscribers"] = max(estimate["subscribers"], loc.missing_subscribers)
            changed = True
        degree["observations"] = int(old.get("observations", 1)) + (1 if advanced else 0)
        degree["estimate"] = estimate
        conn.execute(
            "UPDATE alarm SET degree = %s, count = %s, amount_under = %s, subscribers = %s, last_event_time = %s, "
            "updated_at = %s WHERE alarm_id = %s",
            (Jsonb(degree), round(estimate["missing_records"]), round(estimate["missing_amount"], 2),
             round(estimate["subscribers"]), max(last, window_end), now if advanced else previous["updated_at"],
             previous["alarm_id"]))
    for key, alarm in existing.items():
        if key not in seen:
            conn.execute("UPDATE alarm SET status = 'cleared', updated_at = %s WHERE alarm_id = %s",
                         (now, alarm["alarm_id"]))
            changed = True
    return changed


def evaluate(store: AnalyticsStore, pg: Any, *, now: datetime | None = None,
             columns: Sequence[str] = SLICE_COLUMNS) -> dict[str, Any]:
    """順位表を書き換え、場所を特定し、程度側のアラームを更新する。"""
    window_end = store.latest_usage_time()
    if window_end is None:
        return {"window_end": None, "ranking": 0, "located": [], "changed": False}
    window_end = aware(window_end)
    now = now or utc_now()
    slicer = Slicer(store, window_end)
    entries = compute_ranking(slicer, columns)
    history_days = len(slicer.total(())["count"].history)
    located = locate_all(slicer, columns) if history_days >= 2 else []
    with pg_conn(pg) as conn:
        write_ranking(conn, entries, window_end, now)
        changed = upsert_degree_alarms(conn, located, window_end, now) if history_days >= 2 else False
        conn.execute(
            "INSERT INTO pipeline_progress (component, last_event_time, last_arrived_at, records, updated_at) "
            "VALUES ('detector', %s, %s, 1, now()) ON CONFLICT (component) DO UPDATE SET "
            "last_event_time = EXCLUDED.last_event_time, last_arrived_at = EXCLUDED.last_arrived_at, "
            "records = pipeline_progress.records + 1, updated_at = now()", (window_end, now))
    return {"window_end": window_end, "ranking": len(entries), "located": located, "changed": changed,
            "history_days": history_days}
