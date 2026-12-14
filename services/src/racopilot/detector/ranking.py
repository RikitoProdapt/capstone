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

## アラームにする条件(`odd`)

場所の値が「自分の過去の最小〜最大の外にある」だけでは、アラームにしない。1時間に数件しか無い場所は、何も
起きていなくても範囲の外に出る(n 日分の過去なら 2/(n+1) 程度の割合で)。そこで、もう1つ条件を付ける:
その場所の過去から見て、いまの値と同じかそれ以上の外れ方が偶然に起きる確率 P(`chance`)に、調べた場所の数と
過去の期間に入る評価の回数を掛けた数が 1 に満たないこと。つまり「過去と同じ長さの期間、この数の場所を見続けても、
偶然では1回も起きないはずの外れ方」だけをアラームにする。件数が少ない場所は P が小さくならないので、
自然に出なくなる。件数の下限や倍率のような、人が合わせる数は無い。

- 件数: 過去の各日の件数から、率が分からないことも入れた分布(負の二項分布)。ばらつきは、過去の実際の
  ばらつきのほうが大きければそちらを使う。
- 量・金額: 記録1件あたりの大きさのばらつきと、件数のばらつきの両方を入れる。記録1件だけで合計が動いたもの
  (最も大きい1件を除く/足すと偶然で説明がつくもの)は、場所のずれとしては出さない。
- 遅れ: ふだんより遅いときだけ(早く届くことは異常ではない)。

## 既知の限界

- 過去が2日分に満たないうちは範囲が作れないので、特定もアラームもしない(順位表は1日分あれば出す)。
- 比べる相手は過去の各日の同じ時刻帯で、曜日は区別しない。週末に通信が減る網では、週末の減りが場所として
  出ることがある(過去に週末が何回か入れば、範囲とばらつきに入って出なくなる)。
- 過去の日に異常が入っていると、その日の値も範囲とばらつきに入る。同じ異常が何日も続くと、後の日ほど出にくくなる。
- 1時間あたり数件の場所で、何日もかけて少しずつ減る取り漏れ(例: 相手先との差が1時間に1件未満)は、
  1時間の区切りでは偶然と区別できないので出ない。これは確定側の検査(精算との照合など)で拾う。
- 同じ場所の中で2つのずれが重なると、1つの値を除いても残りが戻らないので、そこで絞り込みが止まる
  (別の出発点から狭い場所が見つかれば、広いほうは 4 で落ちる)。
"""
from __future__ import annotations

import hashlib
import heapq
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Iterable, Sequence

from psycopg.types.json import Jsonb

from ..analytics import MEASURES, SLICE_COLUMNS, AnalyticsStore, SliceValue
from .pgutil import aware, pg_conn, rows, utc_now

log = logging.getLogger(__name__)
WINDOW_HOURS = 1.0
CONTROL = "VOLUME_SHIFT"
_INTERNAL = ("count", "quantity", "amount", "lag", "lag_sum", "subscribers")
# 偶然かどうかの見積もりに使う、記録ごとの値の2乗の合計と、0 でない記録の件数
_MOMENTS = ("quantity_sq", "amount_sq", "lag_sq", "quantity_nz", "amount_nz")
_LARGEST = ("quantity_max", "amount_max")       # 記録1件の最大。足さずに、最大を取る
Path = tuple[tuple[str, str], ...]


def in_range(value: float, history: Sequence[float]) -> bool:
    """過去の最小〜最大の中か。浮動小数の誤差の分だけ余裕を見る。"""
    low, high = min(history), max(history)
    slack = 1e-9 * max(abs(low), abs(high), 1.0)
    return low - slack <= value <= high + slack


class Slicer:
    """1回の評価の間に使う、いまと過去の集計。

    置き場からは、切るカラムすべての組み合わせごとの集計(`usage_cube`)を1回だけ取り、後は手元(numpy)で切る。
    場所の特定は何百通りもの切り方を試すので、そのたびに置き場へ問い合わせると遅い。
    加入者数(重複を除いた数)だけは足し合わせられないので、必要な場所について置き場に問い合わせる。
    """

    def __init__(self, store: AnalyticsStore, window_end: datetime, window_hours: float = WINDOW_HOURS,
                 columns: Sequence[str] = SLICE_COLUMNS):
        import numpy as np

        self._np = np
        self.store = store
        self.window_end = window_end
        self.window_hours = window_hours
        self.columns = tuple(columns)
        self.days, rows = store.usage_cube(window_end, window_hours, self.columns)
        self._codes: dict[str, Any] = {}
        self._names: dict[str, list[str]] = {}
        self._index: dict[str, dict[str, int]] = {}
        for column in self.columns:
            names = sorted({r[column] for r in rows})
            index = {v: i for i, v in enumerate(names)}
            self._names[column], self._index[column] = names, index
            self._codes[column] = np.array([index[r[column]] for r in rows], dtype=np.int64)
        self._k = np.array([int(r["k"]) for r in rows], dtype=np.int64)
        self._data = {
            "count": np.array([float(r["n"]) for r in rows], dtype=np.float64),
            "quantity": np.array([float(r["quantity"] or 0) for r in rows], dtype=np.float64),
            "amount": np.array([float(r["amount"] or 0) for r in rows], dtype=np.float64),
            "lag_sum": np.array([float(r["lag_sum"] or 0) for r in rows], dtype=np.float64),
        }
        for name in _MOMENTS:
            self._data[name] = np.array([float(r.get(name) or 0) for r in rows], dtype=np.float64)
        self._largest = {name: np.array([float(r.get(name) or 0) for r in rows], dtype=np.float64)
                         for name in _LARGEST}
        self._valid = self._k <= self.days
        self._totals: dict[tuple, dict[str, SliceValue]] = {}
        self._tables: dict[tuple, Table] = {}
        self._subscribers: dict[tuple, SliceValue] = {}

    def _mask(self, path: Path) -> Any:
        np = self._np
        mask = self._valid.copy()
        for column, value in path:
            code = self._index[column].get(value)
            if code is None:
                return np.zeros(len(self._k), dtype=bool)
            mask &= self._codes[column] == code
        return mask

    def _matrices(self, mask: Any, codes: Any = None, size: int = 1) -> dict[str, Any]:
        """名前 -> 行列 [size, days+1]。列 0 がいま、列 k が k 日前。`codes` で行を分ける(無ければ1行)。"""
        np = self._np
        width = self.days + 1
        index = self._k[mask] if codes is None else codes[mask] * width + self._k[mask]
        out = {m: np.bincount(index, weights=a[mask], minlength=size * width).reshape(size, width)
               for m, a in self._data.items()}
        for m, a in self._largest.items():
            largest = np.zeros(size * width, dtype=np.float64)
            np.maximum.at(largest, index, a[mask])
            out[m] = largest.reshape(size, width)
        return out

    def _bundle(self, mats: dict[str, Any], row: int, value: str = "") -> dict[str, SliceValue]:
        days = self.days
        out = {}
        for m, mat in mats.items():
            line = mat[row].tolist()
            out[m] = SliceValue(value, line[0], tuple(line[days:0:-1]))
        count, lag_sum = mats["count"][row].tolist(), mats["lag_sum"][row].tolist()
        lag = [lag_sum[k] / count[k] if count[k] else 0.0 for k in range(days + 1)]
        out["lag"] = SliceValue(value, lag[0], tuple(lag[days:0:-1]))
        out["subscribers"] = SliceValue(value, 0.0, (0.0,) * days)       # ここでは数えない
        return out

    def _series(self, mask: Any, value: str = "") -> dict[str, SliceValue]:
        return self._bundle(self._matrices(mask), 0, value)

    def total(self, path: Path) -> dict[str, SliceValue]:
        key = tuple(sorted(path))
        if key not in self._totals:
            self._totals[key] = self._series(self._mask(key))
        return self._totals[key]

    def total_excluding(self, path: Path, exclude: Sequence[Path]) -> dict[str, SliceValue]:
        """path の中で、exclude のどの場所にも当たらない記録の合計。"""
        mask = self._mask(path)
        for other in exclude:
            mask &= ~self._mask(other)
        return self._series(mask)

    def table(self, column: str, path: Path) -> "Table":
        """`path` の場所を `column` で切った表。値ごとの集計を行列のまま持つ(必要な値だけ取り出す)。"""
        key = (column, tuple(sorted(path)))
        if key not in self._tables:
            np = self._np
            mask = self._mask(key[1])
            mats = self._matrices(mask, self._codes[column], len(self._names[column]))
            present = np.unique(self._codes[column][mask])
            self._tables[key] = Table(self, [self._names[column][int(c)] for c in present],
                                      {m: mat[present] for m, mat in mats.items()})
        return self._tables[key]

    def values(self, column: str, path: Path) -> dict[str, dict[str, SliceValue]]:
        """測りもの -> 値 -> SliceValue"""
        table = self.table(column, path)
        out: dict[str, dict[str, SliceValue]] = {m: {} for m in (*_INTERNAL, *_MOMENTS, *_LARGEST)}
        for row, name in enumerate(table.names):
            for m, series in table.part(row).items():
                out[m][name] = series
        return out

    def subscribers(self, path: Path) -> SliceValue:
        """その場所の加入者数(重複を除く)。置き場に問い合わせる。"""
        key = tuple(sorted(path))
        if key not in self._subscribers:
            self._subscribers[key] = self.store.slice_total("subscribers", self.window_end, self.window_hours, key)
        return self._subscribers[key]


class Table:
    """1つの場所を1つのカラムで切った結果。値ごとの「いま」と過去を、行列で持つ。"""

    def __init__(self, slicer: Slicer, names: list[str], mats: dict[str, Any]):
        self._slicer, self.names, self._mats = slicer, names, mats
        self._parts: dict[int, dict[str, SliceValue]] = {}

    def part(self, row: int) -> dict[str, SliceValue]:
        if row not in self._parts:
            self._parts[row] = self._slicer._bundle(self._mats, row, self.names[row])
        return self._parts[row]

    def index(self, value: str) -> int | None:
        return self.names.index(value) if value in self.names else None

    def whole(self, total: dict[str, SliceValue]) -> Any:
        """その場所の全部を占めている値の行(件数が、いまも過去も、場所の合計と同じ)。"""
        np = self._slicer._np
        line = np.array([total["count"].now, *reversed(total["count"].history)], dtype=np.float64)
        return (self._mats["count"] == line).all(axis=1)

    def outside(self, measure: str) -> Any:
        """自分の過去の最小〜最大の外にある値の行。"""
        np = self._slicer._np
        if measure == "lag":
            count = self._mats["count"]
            mat = np.divide(self._mats["lag_sum"], count, out=np.zeros(count.shape, dtype=float), where=count != 0)
        else:
            mat = self._mats[measure]
        if mat.shape[1] < 3:
            return np.zeros(len(self.names), dtype=bool)
        now, low, high = mat[:, 0], mat[:, 1:].min(axis=1), mat[:, 1:].max(axis=1)
        slack = 1e-9 * np.maximum(np.maximum(np.abs(low), np.abs(high)), 1.0)
        return (now < low - slack) | (now > high + slack)


def chance(measure: str, part: dict[str, SliceValue], whole: dict[str, SliceValue]) -> float:
    """その場所の「いま」ほど外れた値が、その場所自身の過去から見て偶然に出る確率(上下どちらかへ外れる確率)。

    過去の最小〜最大だけで判定すると、記録が1時間に数件しか無い場所は、過去が 13 日分あっても偶然に外へ出る
    (n 日分で 2/(n+1))。そこで、記録の少なさから来るぶれを数える。人が決める下限の件数は置かない。

    - 件数: 過去 n 個の時間帯に合計 N 件あったとき、1時間帯あたりの率は ガンマ(N + 1/2, n) に従うと置く
      (ポアソンの率の、情報を持たない事前分布)。いまの件数はその予測分布(負の二項分布)で評価する。
      過去が 0 件ばかりの場所にいま 1 件あっても、確率は数%あり、偶然として扱われる。
    - 量・金額: 「0 でない記録が上の率で届き、1件ごとの値はその場所の過去の記録と同じ分布」という合計として、
      平均と分散を出し、同じ平均と分散のガンマ分布で評価する。合計が 0 になる確率は「0 でない記録が1件も来ない」確率。
      1件ごとの値の平均と2乗の平均には、全体の通信の1件分を足す(過去の記録が無い・少ない場所で分散が 0 に
      ならないようにするため)。さらに、1件ごとの値の2乗の平均は、全体の通信のそれを下回らないと置く。
      量と金額は、まれに桁違いに大きい記録(長いセッション、高いローミング)があり、その場所の過去にたまたま
      無かっただけで「偶然ではない」としないため。
    - 件数・量・金額とも、その場所の過去の各日の値のばらつき(標本分散)のほうが上の見積もりより大きければ、
      そちらを使う(記録がまとまって届く場所や、日ごとの波がある場所は、件数だけから来るぶれより大きく動く)。
    - 遅れ: いまの記録 k 件の平均として、1件ごとの遅れの平均と分散(同じく全体の1件分を足す)から評価する。

    - 上へ外れる側(増えた)は、いちばん大きい記録を1件除いた値で評価する(件数なら 1 件引く)。1件の記録だけで
      合計が動いたのなら、それはその記録の話で、その場所の話ではない。どの1件を除いても成り立つずれだけを数える。
      下へ外れる側(減った)は、その場所の過去でいちばん大きい記録がもう1件届いていたとしても、で評価する
      (件数なら 1 件足す)。合計が数件の大きな記録で決まる場所は、それが1件来なかっただけで大きく減る。

    返すのは min(1, 2 × 小さいほうの片側の確率)。調べた場所の数 M を掛けて 1 未満のときだけ「偶然ではない」とする
    のは、呼ぶ側(`locate`、`drill`)。
    """
    from scipy.special import betainc, gammainc, gammaincc

    count = part["count"]
    n = len(count.history)
    if n == 0:
        return 1.0
    keep = n / (n + 1.0)                        # 負の二項分布の p
    records = sum(count.history)
    if measure == "count":
        r, k = records + 0.5, count.now
        spared = max(0.0, k - 1.0)              # 上へ外れる側は、記録を1件除いても成り立つかで見る
        mean, var = r / n, max(r / n * (n + 1.0) / n, _spread(count.history))
        size, keep = mean * mean / (var - mean), mean / var     # 平均と分散が合う負の二項分布
        low = float(betainc(size, k + 2.0, keep))         # 下へ外れる側は、もう1件届いていたとしても、で見る
        high = 1.0 if spared <= 0 else float(betainc(spared, size, 1.0 - keep))
    elif measure in ("quantity", "amount"):
        whole_nz = sum(whole[measure + "_nz"].history)
        now = part[measure].now
        if whole_nz <= 0 or now < 0:
            return 1.0
        nz = sum(part[measure + "_nz"].history)
        whole2 = sum(whole[measure + "_sq"].history) / whole_nz
        mean1 = (sum(part[measure].history) + sum(whole[measure].history) / whole_nz) / (nz + 1.0)
        mean2 = max((sum(part[measure + "_sq"].history) + whole2) / (nz + 1.0), whole2)
        r = nz + 0.5
        mean = r / n * mean1
        var = max(r / n * mean2 + r / (n * n) * mean1 * mean1, _spread(part[measure].history))
        if mean <= 0 or var <= 0:
            return 1.0
        shape, scale = mean * mean / var, var / mean
        usual_largest = max(part[measure + "_max"].history, default=0.0)
        low = max(float(gammainc(shape, (now + usual_largest) / scale)), float(betainc(r, 2.0, keep)))
        spared = now - part[measure + "_max"].now
        high = float(gammaincc(shape, spared / scale)) if spared > 0 else 1.0
    else:   # lag
        k, whole_n = count.now, sum(whole["count"].history)
        now = part["lag"].now
        if k <= 0 or whole_n <= 0 or now < 0:
            return 1.0
        mean1 = (sum(part["lag_sum"].history) + sum(whole["lag_sum"].history) / whole_n) / (records + 1.0)
        mean2 = (sum(part["lag_sq"].history) + sum(whole["lag_sq"].history) / whole_n) / (records + 1.0)
        spread = mean2 - mean1 * mean1
        var = spread / k + spread / (records + 1.0)       # いまの平均のぶれ + 過去から出した平均のぶれ
        if mean1 <= 0 or var <= 0:
            return 1.0
        shape, scale = mean1 * mean1 / var, var / mean1
        low, high = float(gammainc(shape, now / scale)), float(gammaincc(shape, now / scale))
    return min(1.0, 2.0 * min(low, high))


def _spread(history: Sequence[float]) -> float:
    """過去の各日の値の標本分散に、次の1回を予測するときの幅 (1 + 1/n) を掛けたもの。"""
    n = len(history)
    if n < 2:
        return 0.0
    mean = sum(history) / n
    return sum((x - mean) ** 2 for x in history) / (n - 1) * (1.0 + 1.0 / n)


def evaluations_in_history(slicer: "Slicer") -> int:
    """ふだんとして見ている期間(過去 n 日)の間に、評価する時間帯がいくつあるか。

    アラームは時間帯ごとに出るので、1回の評価で「偶然に1つ出る見込みが 1 未満」にしても、評価を続ければ
    偶然のアラームが溜まっていく。そこで、調べた場所の数にこの数を掛ける。意味は「ふだんとして見ている期間と
    同じ長さだけ評価を続けても、偶然のアラームが出る見込みが 1 未満」。
    """
    return max(1, round(slicer.days * 24 / slicer.window_hours))


def odd(measure: str, part: dict[str, SliceValue], whole: dict[str, SliceValue], examined: int) -> bool:
    """自分の過去の範囲の外にあり、かつ、examined 個の場所を調べて偶然に1つでも出る見込みが 1 未満か。"""
    series = part[measure]
    if len(series.history) < 2 or in_range(series.now, series.history):
        return False
    if measure == "lag" and series.now < min(series.history):
        return False        # 遅れは、ふだんより遅いときだけ。早く届くのは取り漏れにならない
    if measure in ("count", "quantity", "amount") and series.now > max(series.history):
        largest = 1.0 if measure == "count" else part[measure + "_max"].now
        if in_range(series.now - largest, series.history):
            return False    # 記録を1件除くと範囲に戻る
    if measure in ("count", "quantity", "amount") and series.now < min(series.history):
        largest = 1.0 if measure == "count" else max(part[measure + "_max"].history, default=0.0)
        if series.now + largest >= min(series.history):
            return False    # 記録がもう1件届いていれば範囲に戻る
    return chance(measure, part, whole) * max(1, examined) < 1.0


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


def drill(measure: str, slicer: Slicer, columns: Sequence[str], start: Path = (),
          tally: list[int] | None = None) -> Path | None:
    """`start` の場所から中へ絞る。`start` が自分の範囲の中なら None。絞った先を、そろえた言い方で返す。

    絞る先の候補は、自分の範囲の外にあり、かつその外れ方が、この段で調べた値の数だけ試して偶然に1つでも出る
    見込みが 1 未満のもの(`odd`)。`tally[0]` に、調べた値の数を足していく。
    """
    path: Path = tuple(start)
    whole = slicer.total(())
    scale = evaluations_in_history(slicer)
    while True:
        total = slicer.total(path)
        if len(total[measure].history) < 2 or in_range(total[measure].now, total[measure].history):
            return None if path == tuple(start) else _canonical(path, slicer, columns)
        best: tuple | None = None
        used = {c for c, _ in path}
        examined = 0
        parts = []
        for index, column in enumerate(columns):
            if column in used:
                continue
            table = slicer.table(column, path)
            inside = ~table.whole(total)            # その場所の全部を占める値は、絞っても何も分からない
            examined += int(inside.sum())
            for row in (inside & table.outside(measure)).nonzero()[0].tolist():
                parts.append((index, column, table.names[row], table.part(row)))
        if tally is not None:
            tally[0] += examined
        for index, column, value, part in parts:
            if not odd(measure, part, whole, examined * scale):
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


_FOLLOWS = {"count": "count", "quantity_nz": "count", "amount_nz": "count", "quantity": "quantity",
            "quantity_sq": "quantity", "amount": "amount", "amount_sq": "amount", "lag": "lag", "lag_sum": "lag_sum",
            "lag_sq": "lag_sum"}


def _moves_with(measure: str, slicer: Slicer, broad: Path, narrow: Path, examined: int) -> bool:
    """narrow は、broad と一緒に動いているだけか。

    「narrow が broad と同じ比率で動いた」と置いたときの narrow の過去(narrow の過去の各日 × その日から見た broad の
    いまの比率)を作り、narrow のいまが、その範囲の中にあるか、外でも偶然で説明がつく(`odd` でない)なら、
    一緒に動いているだけとみなす。broad の過去に 0 の日があって比率が作れないときは、割合が過去の割合の範囲に
    収まっているかで見る。
    """
    n, b = slicer.total(narrow), slicer.total(broad)
    if b[measure].now == 0:
        return False
    scaled: dict[str, SliceValue] = {}
    for key, series in n.items():
        base = b.get(_FOLLOWS.get(key, ""))
        if base is None:
            scaled[key] = series                    # 記録1件の最大などは、そのまま
            continue
        if any(h == 0 for h in base.history):
            history = [x / y for x, y in zip(n[measure].history, b[measure].history) if y != 0]
            return len(history) >= 2 and in_range(n[measure].now / b[measure].now, history)
        scaled[key] = SliceValue(series.value, series.now,
                                 tuple(h * base.now / past for h, past in zip(series.history, base.history)))
    return not odd(measure, scaled, slicer.total(()), examined)


def locate(measure: str, slicer: Slicer, columns: Sequence[str] = SLICE_COLUMNS,
           carried: Sequence[Path] = ()) -> list[Path]:
    """ずれている場所を、すべて返す(無ければ空)。

    1. 出発点: 順位表の値のうち、自分の過去の範囲の外にあり、その外れ方が偶然では説明できないもの(`odd`。
       全体の差に占める割合の大きい順)。全体がそうなら、全体(絞り込みなし)も出発点にする。
       全体が範囲の中でも、値が外なら出発点になる。
    2. 出発点ごとに `drill` で中へ絞り、言い方をそろえて、同じ場所を1つにする。
    3. 広い場所と一緒に動いているだけの狭い場所を落とす: 見つかった別の場所 G が F を含み、F が「G と同じ比率で
       動いた」として説明がつくなら(`_moves_with`)、F は G のずれの一部にすぎない(例: 全体が均等に減ったときの
       各値、装置 X の data が減ったときの「X の data のうちタリフ T1」)。
    4. 狭い場所で説明がつく広い場所を落とす: 狭いほうから順に見て、残した場所に当たる記録を除くと
       残りが自分の範囲に戻る場所は、それ自身のアラームにしない。

    `carried`: 直前の区切りで、この測りものについてアラームになっている場所。2 の後に足す(3 と 4 は同じように掛かる)。
    """
    top = slicer.total(())
    if len(top[measure].history) < 2:
        return []
    share_measure = "lag_sum" if measure == "lag" else measure
    tables = [(column, slicer.table(column, ())) for column in columns]
    tally = [sum(len(t.names) for _, t in tables) + 1]      # 調べた場所の数。順位表の全部の値と、全体
    scale = evaluations_in_history(slicer)
    ranked = tally[0] * scale
    starts: list[tuple[float, Path]] = []
    if odd(measure, top, top, ranked):
        starts.append((math.inf, ()))
    for column, table in tables:
        for row in table.outside(measure).nonzero()[0].tolist():
            part = table.part(row)
            if odd(measure, part, top, ranked):
                starts.append((abs(_diff(part[share_measure])), ((column, table.names[row]),)))
    starts.sort(key=lambda s: (-s[0], s[1]))
    found: list[Path] = []
    for _, start in starts:
        if start == ():
            path = drill(measure, slicer, columns, (), tally)
            path = () if path is None else path
        else:
            path = drill(measure, slicer, columns, start, tally)
            path = _canonical(start, slicer, columns) if path is None else path
        if path not in found:
            found.append(path)
    # 絞り込みで調べた分も含めた、調べた場所の総数で、もう一度確かめる
    found = [f for f in found if odd(measure, slicer.total(f), top, tally[0] * scale)]
    # 直前の区切りでアラームになっている場所は、「続いているか」だけを確かめる。場所を探し直すのではないので、
    # 掛ける数は、続きを確かめる場所の数だけ(探すときの「調べた場所の数 × 評価の回数」は掛けない)
    for path in carried:
        if path not in found and odd(measure, slicer.total(path), top, len(carried)):
            found.append(path)

    def breadth(path: Path) -> float:
        return median(slicer.total(path)["count"].history)

    pairs = max(1, len(found) * (len(found) - 1)) * scale
    found = [f for f in found
             if not any(g != f and _contains(slicer, g, f) and _moves_with(measure, slicer, g, f, pairs) for g in found)]
    kept: list[Path] = []
    for path in sorted(found, key=lambda f: (breadth(f), len(f) == 0, f)):
        inside = [k for k in kept if k]
        if inside:
            rest = slicer.total_excluding(path, inside)
            if len(rest[measure].history) >= 2 and in_range(rest[measure].now,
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
        table = slicer.table(column, path)
        for row in table.whole(here).nonzero()[0].tolist():
            kept.append((column, table.names[row]))

    def breadth(element: tuple[str, str]) -> float:
        table = slicer.table(element[0], ())
        row = table.index(element[1])
        series = table.part(row)["count"] if row is not None else None
        return median(series.history) if series and series.history else 0.0

    for element in sorted(kept, key=lambda e: (-breadth(e), e)):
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
    """順位表の行。差 = いま − ふだんの中央値。線は引かない(全部出す)。並べるのは読む側(差の絶対値の大きい順)。

    share = その値の差の絶対値 ÷ 同じカラムの値の差の絶対値の合計(0〜1。同じカラムの中で足すと 1)。
    増えた値と減った値が打ち消し合って全体の差が小さいときも、割合が 100% を超えない。向きは diff の符号で見る。
    遅れは平均なので、share は「遅れの合計」の差で出す(その値が遅れの増減のどれだけを占めるか)。
    """
    total = slicer.total(())
    if not total["count"].history:
        return []
    out = []
    for measure in MEASURES:
        share_measure = "lag_sum" if measure == "lag" else measure
        for column in columns:
            by_measure = slicer.values(column, ())
            moved = sum(abs(_diff(s)) for s in by_measure[share_measure].values())
            for value, series in by_measure[measure].items():
                usual, low, high = _stats(series)
                share = abs(_diff(by_measure[share_measure][value])) / moved if moved else 0.0
                out.append({"measure": measure, "column_name": column, "value": value, "now": series.now,
                            "usual_median": usual, "usual_min": low, "usual_max": high, "diff": series.now - usual,
                            "share": share, "out_of_range": not in_range(series.now, series.history)})
    return out


def _share_of(slicer: Slicer, path: Path, measure: str, here: dict[str, SliceValue],
              moved: dict[str, float]) -> float:
    """特定した場所の差が、その場所の最初のカラムの値の差の絶対値の合計に占める割合(0〜1)。全体なら 1。"""
    if not path:
        return 1.0
    column = path[0][0]
    if column not in moved:
        moved[column] = sum(abs(_diff(s)) for s in slicer.values(column, ())[measure].values())
    return min(1.0, abs(_diff(here[measure])) / moved[column]) if moved[column] else 0.0


def locate_all(slicer: Slicer, columns: Sequence[str] = SLICE_COLUMNS,
               carried: dict[str, list[Path]] | None = None) -> list[Located]:
    top = slicer.total(())
    found = []
    for measure in MEASURES:
        share_measure = "lag_sum" if measure == "lag" else measure
        moved: dict[str, float] = {}
        for path in locate(measure, slicer, columns, (carried or {}).get(measure, ())):
            here = slicer.total(path)
            series = here[measure]
            if in_range(series.now, series.history):       # 特定した場所が、自分の範囲の外にあるときだけ出す
                continue
            usual, low, high = _stats(series)
            found.append(Located(
                measure=measure, path=path, now=series.now, usual_median=usual, usual_min=low, usual_max=high,
                share=_share_of(slicer, path, share_measure, here, moved),
                missing_records=max(0.0, -_diff(here["count"])), missing_amount=max(0.0, -_diff(here["amount"])),
                # 加入者数は置き場に問い合わせるので、記録が減っている場所だけ数える
                missing_subscribers=(max(0.0, -_diff(slicer.subscribers(path)))
                                     if _diff(here["count"]) < 0 else 0.0)))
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


def bucket_of(window_end: datetime, window_hours: float = WINDOW_HOURS) -> datetime:
    """時間帯が属する1時間の区切り(時間帯の終わりを含む区切り。区切りちょうどで終わる時間帯は、その前の区切り)。"""
    aligned = window_end.replace(minute=0, second=0, microsecond=0)
    return aligned - timedelta(hours=window_hours) if aligned == window_end else aligned


def open_before(conn: Any, window_end: datetime, window_hours: float = WINDOW_HOURS) -> dict[tuple[str, Path], int]:
    """直前の区切りで開いている程度側のアラーム。(測りもの, 場所) -> observations"""
    previous = bucket_of(window_end, window_hours) - timedelta(hours=window_hours)
    return {(a["degree"]["measure"], tuple((p["column"], p["value"]) for p in a["degree"]["path"])):
            int(a["degree"].get("observations") or 1)
            for a in rows(conn, "SELECT degree FROM alarm WHERE control = %s AND side = 'degree' AND status = 'open' "
                                "AND bucket_start = %s", (CONTROL, previous))}


def open_after(conn: Any, window_end: datetime, window_hours: float = WINDOW_HOURS) -> set[tuple[str, Path]]:
    """次の区切りで開いている程度側のアラームの (測りもの, 場所)。"""
    following = bucket_of(window_end, window_hours) + timedelta(hours=window_hours)
    return {(a["degree"]["measure"], tuple((p["column"], p["value"]) for p in a["degree"]["path"]))
            for a in rows(conn, "SELECT degree FROM alarm WHERE control = %s AND side = 'degree' AND status = 'open' "
                                "AND bucket_start = %s", (CONTROL, following))}


def upsert_degree_alarms(conn: Any, located: list[Located], window_end: datetime, now: datetime,
                         window_hours: float = WINDOW_HOURS) -> bool:
    """1つの時間帯について、特定した場所をアラームにする。変わったことがあれば True。

    程度側のアラームも、確定側と同じく「場所 × 1時間の区切り」で1件にする(`bucket_of`)。同じ区切りを評価し直すと
    (遅れて届いた記録が入った、いまの時間帯が進んだ)、同じアラームを書き換える。評価し直して特定されなくなった
    場所のアラームは `cleared` にする(遅れて届いた記録で埋まった = 取り下げ)。ずれが終わっても、過ぎた区切りの
    アラームは消えない(その1時間に起きたことは変わらない)。

    - `observations`: 同じ測りもの・同じ場所が、直前の区切りから何区切り続けて特定されているか。
    - 記録が減っている場所は、「ふだん − いま」を取り漏れの見積もりとして載せる。いまの時間帯が区切りの途中まで
      しか進んでいないときは、前の区切りと重なる分を二重に数えないよう、区切りに入っている割合だけにする。
    """
    window = timedelta(hours=window_hours)
    bucket = bucket_of(window_end, window_hours)
    fraction = min(1.0, (window_end - bucket) / window)
    existing = {a["alarm_id"]: a for a in rows(
        conn, "SELECT * FROM alarm WHERE control = %s AND side = 'degree' AND bucket_start = %s FOR UPDATE",
        (CONTROL, bucket))}
    before = open_before(conn, window_end, window_hours)
    changed = False
    seen = set()
    for loc in located:
        alarm_id = _alarm_id(loc.measure, loc.path, bucket)
        seen.add(alarm_id)
        estimate = {"missing_records": loc.missing_records * fraction, "missing_amount": loc.missing_amount * fraction,
                    "subscribers": loc.missing_subscribers}
        degree = {"measure": loc.measure, "now": loc.now, "usual_median": loc.usual_median,
                  "usual_min": loc.usual_min, "usual_max": loc.usual_max, "share": loc.share,
                  "path": _path_json(loc.path), "direction": "drop" if loc.now < loc.usual_min else "rise",
                  "observations": before.get((loc.measure, loc.path), 0) + 1, "estimate": estimate}
        previous = existing.get(alarm_id)
        if previous is not None and previous["status"] == "open" and previous["degree"] == degree:
            continue
        conn.execute(
            "INSERT INTO alarm (alarm_id, side, control, dims, bucket_start, count, amount_over, amount_under, "
            "subscribers, first_event_time, last_event_time, first_detected_at, updated_at, status, degree) "
            "VALUES (%s, 'degree', %s, %s, %s, %s, 0, %s, %s, %s, %s, %s, %s, 'open', %s) "
            "ON CONFLICT (alarm_id) DO UPDATE SET status = 'open', updated_at = EXCLUDED.updated_at, "
            "count = EXCLUDED.count, amount_under = EXCLUDED.amount_under, subscribers = EXCLUDED.subscribers, "
            "first_event_time = EXCLUDED.first_event_time, last_event_time = EXCLUDED.last_event_time, "
            "degree = EXCLUDED.degree",
            (alarm_id, CONTROL, Jsonb(dict(loc.path)), bucket, round(estimate["missing_records"]),
             round(estimate["missing_amount"], 2), round(estimate["subscribers"]),
             window_end - window, window_end, now, now, Jsonb(degree)))
        changed = True
    for alarm_id, alarm in existing.items():
        if alarm_id not in seen and alarm["status"] == "open":
            conn.execute("UPDATE alarm SET status = 'cleared', updated_at = %s WHERE alarm_id = %s", (now, alarm_id))
            changed = True
    return changed


def store_has_history(slicer: Slicer) -> bool:
    return slicer.days >= 2


def _hour(value: datetime) -> datetime:
    return value.replace(minute=0, second=0, microsecond=0)


def windows_to_evaluate(latest: datetime, previous: datetime | None, touched: Iterable[datetime] | None,
                        window_hours: float = WINDOW_HOURS) -> list[datetime]:
    """評価する時間帯の終わりを、古い順に返す。

    - いまの時間帯 (T−1時間, T]。T = 届いた中で最も新しい `start_time`。
    - 記録が届いた過去の区切り(`touched`。loader が、入れた利用記録の `start_time` の区切りを渡す)。
      遅れて届いた記録や、まとめて届いた過去の分も、その区切りを評価し直す。
    - 記録が届いた区切りと同じ時刻の、それより後の日の区切り。後の日は、その区切りを「過去」として比べているので、
      過去が変われば結果も変わる。順に届いているときは後の日がまだ無いので、何も増えない。たまった分をまとめて
      取り込むときだけ増える(どんな順で届いても、最後は同じアラームになるようにするため)。
    - 前回の評価から T までの間に通り過ぎた区切り。記録が1件も届かなかった区切り(全部止まった)は
      `touched` に出てこないので、ここで拾う。
    """
    window = timedelta(hours=window_hours)
    ends = {latest}
    hours = {_hour(aware(t)) for t in touched or ()}
    for hour in list(hours):
        later = hour + timedelta(days=1)
        while later < latest:
            hours.add(later)
            later += timedelta(days=1)
    if previous is not None:
        step = _hour(aware(previous))
        while step < latest:
            hours.add(step)
            step += window
    for hour in hours:
        if hour + window < latest:
            ends.add(hour + window)
    return sorted(ends)


def evaluate(store: AnalyticsStore, pg: Any, *, now: datetime | None = None,
             columns: Sequence[str] = SLICE_COLUMNS, touched: Iterable[datetime] | None = None) -> dict[str, Any]:
    """順位表を書き換え、場所を特定し、程度側のアラームを更新する。

    `touched`: 今回入った利用記録の `start_time`(区切りにそろえなくてよい)。無ければ、いまの時間帯と、
    前回の評価から通り過ぎた区切りだけを評価する。時間帯は古い順に評価する(直前の区切りのアラームを引き継ぐため)。
    """
    window_end = store.latest_usage_time()
    if window_end is None:
        return {"window_end": None, "ranking": 0, "located": [], "changed": False}
    window_end = aware(window_end)
    now = now or utc_now()
    changed = False
    entries: list[dict[str, Any]] = []
    located: list[Located] = []
    history_days = windows = 0
    with pg_conn(pg) as conn:
        done = rows(conn, "SELECT last_event_time FROM pipeline_progress WHERE component = 'detector'")
        previous = aware(done[0]["last_event_time"]) if done and done[0]["last_event_time"] else None
        todo = windows_to_evaluate(window_end, previous, touched)
        waiting = set(todo)
        heapq.heapify(todo)
        step = timedelta(hours=WINDOW_HOURS)

        def again(at: datetime) -> None:
            if at not in waiting and at < window_end:
                waiting.add(at)
                heapq.heappush(todo, at)

        while todo:
            end = heapq.heappop(todo)
            waiting.discard(end)
            slicer = Slicer(store, end, columns=columns)
            found: list[Located] | None = None
            if slicer.days >= 2:
                carried: dict[str, list[Path]] = {}
                # 隣の区切り(直前と直後)でアラームになっている場所は、この区切りでも「続いているか」を確かめる。
                # ずれの始まりと終わりの区切りは、ずれが区切りの一部にしか掛かっていないので、探すときの条件では
                # 出にくい。場所が隣で分かっていれば、その場所だけを確かめればよい
                beside = set(open_before(conn, end)) | open_after(conn, end)
                for measure, path in sorted(beside):
                    carried.setdefault(measure, []).append(path)
                found = locate_all(slicer, columns, carried)
                moved = upsert_degree_alarms(conn, found, end, now)
                changed = moved or changed
                windows += 1
                if moved:
                    # この区切りのアラームが変わった。次の区切りは、これを引き継いで見るので、評価し直す
                    again(bucket_of(end) + 2 * step)
                    # 前の区切りにまだ無い場所が出たら、前の区切りもその場所について確かめ直す
                    here = {(f.measure, f.path) for f in found}
                    if here - set(open_before(conn, end)) and store_has_history(slicer):
                        again(bucket_of(end))
            if end == window_end:
                entries, history_days, located = compute_ranking(slicer, columns), slicer.days, found or []
        write_ranking(conn, entries, window_end, now)
        conn.execute(
            "INSERT INTO pipeline_progress (component, last_event_time, last_arrived_at, records, updated_at) "
            "VALUES ('detector', %s, %s, 1, now()) ON CONFLICT (component) DO UPDATE SET "
            "last_event_time = EXCLUDED.last_event_time, last_arrived_at = EXCLUDED.last_arrived_at, "
            "records = pipeline_progress.records + 1, updated_at = now()", (window_end, now))
    return {"window_end": window_end, "ranking": len(entries), "located": located, "changed": changed,
            "history_days": history_days, "windows": windows}
