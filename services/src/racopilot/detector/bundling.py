"""アラームをまとめる。開いているアラームを「共通点」でインシデントにする。

## 考え方

アラームが同じ値(例: `tariff_id=TRF-023`、`ne_token=NE_X`)を共有していても、その値がふだんの通信の大半を
占めているなら(例: `service=data`)、共有は偶然でも起きる。共通点と呼ぶのは、
**その値のふだんの通信量の割合では説明がつかないほど、アラームがその値に集まっているとき**だけにする。

1. **比べる相手(ふだんの割合)**: 開いているアラームが出ている期間の利用記録を、切るカラムの組み合わせごとに数える
   (`Background`)。値 v の割合 p は「その期間の記録のうち v を持つ割合」。場所(値の組)を決めた後の割合は、
   その場所の中での割合。アラームの dims に何の項目が入っていても同じように扱う(項目の名前を決め打ちにしない)。
   利用記録に無い項目(`channel`、`stream` など)は、ふだんの割合が分からないので、意外さの判定には使わない
   (全員が同じ値を持つときに signature に載るだけ。6 を参照)。
2. **意外さを測る**: 検査(control)ごとに見る。その検査の開いているアラームのうち、あるカラムを持つものが n 件、
   そのうち値 v を持つものが k 件のとき、「アラームが通信量に比例してばらまかれた」と仮定して k 件以上が v に当たる
   確率 P = P(Bin(n, p) ≥ k) を計算する。P が小さいほど意外。検査ごとに見るのは、検査によってアラームの出る数が
   桁で違い、混ぜると数の多い検査が少ない検査の集まりを薄めてしまうから。
3. **偶然で説明できるものは共通点にしない**: 開いているアラーム全体に出てくる (検査, カラム, 値) の組が M 種類ある
   とき、P × M < 1(偶然でここまで集まる組が1つでも出る見込みが1未満)のものだけを共通点の候補にする。
   人が合わせる数字は無い。
4. **最も意外な共通点から順に取る**: 候補のうち P が最小の値を選び、その検査のアラームのうちその値を持つものを
   1つのグループにする。続けて、グループの**全員が持っていて**、その場所の中の割合では説明がつかない値(3 と同じ
   判定)を、場所に足す(例: `tariff_id=TRF-023` の全員が `rating_group=roam-data`)。足しても場所が変わらない
   値(その場所なら必ずその値。例: ローミングの相手先なら必ず `service=roaming`)は場所から外す。
   残りのアラームについて繰り返す。
5. **検査をまたいでつなぐのは、場所が同じときだけ**: 検査ごとには集まりが見えなかったアラームは、検査をまたいで
   もう一度 2〜4 を行う。そのうえで、同じ場所になったグループは、検査が違っても1つにする(例: 相手先 AREX1 の
   `UNRATED_USAGE` と `SETTLEMENT_MISMATCH`。場所が同じかどうかの決め方は `_merge_same_place`)。
   どのグループにも入らなかったアラームは、自分の場所(dims)がグループの場所の中にあれば、そのグループに入る
   (複数あれば、割合のいちばん小さい場所)。
   時間が離れていても、開いているアラームが同じ場所を指すなら同じインシデントになる。時間の近さは条件にしない
   (直していない同じ場所の問題がまた鳴ったのは、同じ問題の続き)。
   ただし、対処済み(mitigated)のインシデントには新しいアラームを入れない。直した後にまた鳴ったのは再発で、
   対処済みの中に入れると見えなくなる。同じ場所でも、別のインシデントにする(`_split_after_fix`)。
6. **残り**: 検査ごとに1つ(どの値にも偏っていない = その検査が全体で通信量なりに出ている)。signature は全員が共有する値(無ければ空)。

control は 2 の「どのアラームを一緒に数えるか」にだけ使い、場所(signature)には入れない。

## 既知の限界

- 同じ検査の2つの別の原因が、どちらも同じ広い値(例: `service=roaming`)の中にあり、広い値のほうが意外なときは、
  1つのインシデントになる(4 は全員が持つ値しか場所に足さない)。
- 数えるのはアラーム(場所 × 1時間)の件数で、記録の件数ではない。通信が濃くて同じ場所に毎時間アラームが出る
  ときは、通信量の小さい値が実際より多く見える。

## インシデントの状態と ID

- 数えるのも、場所・題・影響・原因を作るのも、**開いているアラームだけ**から。消えた(cleared)アラームは
  `incident_id` を残す(履歴)が、件数にも影響にも入れない。
- 開いているアラームが1件も無くなったインシデントは `cleared` にする(行と、最後に書いた題・影響・原因は残る)。
  分析担当が確認済み(confirmed、mitigated)のものは状態を変えず、件数だけ 0 にする。
  属していたアラームがまた開いたら、同じ ID で `open` に戻る。
- ID は作り直さない: グループは、メンバーが今いちばん多く属しているインシデントを引き継ぐ(大きいグループから
  先に選ぶ)。引き継ぎ先が無いグループだけが新しい ID を取る(`opened_at` = 最初のアラームを検知した時刻)。
  開いているアラームが全部ほかへ移ったインシデントは `merged`(`merged_into` = 移った先)にする。
- 分析担当が閉じたインシデント(closed、merged)には触らない。確認の内容(confirmed_cause など)は書き換えない。
- 人がまとめたインシデント(`incident_merge`、`merge_incidents`)は、まとめ先のアラームを含むグループを1つにつなぐ
  (場所はグループに共通の値)。つなぐのは是正後の再発を分ける前なので、再発は今までどおり別になる。
- 人が分けたインシデント(`incident_split`、`split_incident`)は、条件(検査、場所の値)に合うアラームをグループから
  抜き出し、決まりごとに1つのグループにする(つないだ後に分ける。分けた先のインシデントの ID を引き継ぐ)。
"""
from __future__ import annotations

import hashlib
import logging
import math
import time
from collections import Counter
from datetime import datetime
from typing import Any, Sequence

from psycopg.types.json import Jsonb

from ..analytics import SLICE_COLUMNS, AnalyticsStore
from ..search import incidents as incident_docs
from .causes import rank_causes
from .impact import BUCKET, EMPTY_IMPACT, incident_impact, scopes_of
from .pgutil import aware, pg_conn, rows, utc_now

log = logging.getLogger(__name__)
ACTIVE = ("open", "confirmed", "mitigated")
LIVE = (*ACTIVE, "cleared")         # 作り直しの対象。cleared は、アラームが戻れば open に戻る
Pair = tuple[str, str]
Group = tuple[list[Pair], list[dict[str, Any]]]


def log_binomial_tail(k: int, n: int, p: float) -> float:
    """log P(Bin(n, p) ≥ k)。"""
    if k <= 0 or p >= 1:
        return 0.0
    if p <= 0:
        return -math.inf
    logs = [math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p)
            + (n - i) * math.log1p(-p) for i in range(k, n + 1)]
    top = max(logs)
    return min(0.0, top + math.log(sum(math.exp(v - top) for v in logs)))


def pairs_of(alarm: dict[str, Any]) -> list[Pair]:
    """アラームの場所 (カラム, 値)。dims に入っている項目をそのまま使う。"""
    dims = alarm.get("dims") or {}
    return sorted((str(c), str(v)) for c, v in dims.items() if v not in (None, ""))


def interval(alarm: dict[str, Any]) -> tuple[datetime, datetime]:
    start = aware(alarm["bucket_start"])
    return start, start + BUCKET


class Background:
    """ふだんの通信量の割合。アラームが出ている期間の利用記録の件数から出す。

    `cells` は、切るカラムの組み合わせごとの件数(`AnalyticsStore.usage_summary` の行)。空のとき(分析用のストアが
    無い、記録が無い)は、どのカラムも「アラームに出てくる値の種類数で等分」になる。
    """

    def __init__(self, cells: Sequence[dict[str, Any]], alarms: Sequence[dict[str, Any]],
                 columns: Sequence[str] = SLICE_COLUMNS):
        import numpy as np

        self._np = np
        self._columns = tuple(columns) if cells else ()
        self._codes: dict[str, Any] = {}
        self._index: dict[str, dict[str, int]] = {}
        for column in self._columns:
            index: dict[str, int] = {}
            self._codes[column] = np.array([index.setdefault(str(r[column]), len(index)) for r in cells], dtype=np.int64)
            self._index[column] = index
        self._count = np.array([float(r["count"]) for r in cells], dtype=np.float64)
        self._seen: dict[str, set[str]] = {}
        for alarm in alarms:
            for column, value in pairs_of(alarm):
                self._seen.setdefault(column, set()).add(value)
        self._volumes: dict[tuple, float] = {}

    def volume(self, place: Sequence[Pair]) -> float:
        """その場所の記録の件数。利用記録に無い項目は無視する。"""
        key = tuple(sorted(p for p in place if p[0] in self._columns))
        if key not in self._volumes:
            np = self._np
            mask = np.ones(len(self._count), dtype=bool)
            for column, value in key:
                code = self._index[column].get(value)
                mask &= (self._codes[column] == code) if code is not None else False
            self._volumes[key] = float(self._count[mask].sum())
        return self._volumes[key]

    def share(self, pair: Pair, given: Sequence[Pair] = ()) -> float:
        """`given` の場所の中で、`pair` の値が占める割合。記録が無い値は「1件分」とみなす(0 にすると確率が出ない)。"""
        if pair[0] not in self._columns:
            # 利用記録に無い項目は、ふだんの割合が分からない。記録があるのに割合が出せない項目(channel など)を
            # 等分と置くと、もともと偏っている項目がそれだけで「意外」に見えるので、意外さの判定には使わない。
            # 利用記録が1件も無いとき(ストアが無い)だけ、アラームに出てくる値の種類数で等分する。
            return 1.0 if self._columns else 1.0 / max(2, len(self._seen.get(pair[0], ())))
        inside = self.volume(given)
        if inside <= 0:
            return 1.0
        return min(1.0, max(self.volume([*given, pair]), 1.0) / inside)

    def within(self, narrow: Sequence[Pair], broad: Sequence[Pair]) -> bool:
        """`narrow` の場所が、`broad` の場所にまるごと入っているか。"""
        missing = [p for p in broad if p not in narrow]
        if not missing:
            return True
        if any(p[0] not in self._columns for p in missing):
            return False
        inside = self.volume(narrow)
        return inside > 0 and self.volume([*narrow, *missing]) == inside

    def canonical(self, place: Sequence[Pair]) -> list[Pair]:
        """外しても場所が変わらない値を、割合の大きい(大ざっぱな)ものから外す。残りを割合の小さい順に並べる。"""
        kept = list(dict.fromkeys(place))
        for pair in sorted(kept, key=lambda p: (-self.share(p), p)):
            if pair[0] not in self._columns or len(kept) == 1:
                continue
            without = [p for p in kept if p != pair]
            if self.volume(kept) > 0 and self.volume(without) == self.volume(kept):
                kept = without
        return sorted(kept, key=lambda p: (self.share(p), p))


def _best(pool: Sequence[dict[str, Any]], place: Sequence[Pair], background: Background, log_m: float,
          need_all: bool) -> tuple[float, Pair] | None:
    """`pool` の中で、偶然では説明できない集まり方をしている値のうち、最も意外なもの。"""
    used = {c for c, _ in place}
    counts: Counter = Counter()
    have: Counter = Counter()
    for alarm in pool:
        for column, value in pairs_of(alarm):
            if column not in used:
                counts[(column, value)] += 1
                have[column] += 1
    best: tuple[float, int, Pair] | None = None
    for pair, k in counts.items():
        n = have[pair[0]]
        if k < 2 or (need_all and k < len(pool)):
            continue
        log_p = log_binomial_tail(k, n, background.share(pair, place))
        if log_p + log_m < 0 and (best is None or (log_p, -k, pair) < best):
            best = (log_p, -k, pair)
    return (best[0], best[2]) if best else None


def _has(alarm: dict[str, Any], place: Sequence[Pair]) -> bool:
    own = set(pairs_of(alarm))
    return all(p in own for p in place)


def places_of(pool: Sequence[dict[str, Any]], background: Background, log_m: float) -> tuple[list[Group], list[dict]]:
    """1つの検査のアラームを、共通点でグループに分ける。([(場所, メンバー)], 残り)"""
    remaining = list(pool)
    groups: list[Group] = []
    while len(remaining) >= 2:
        first = _best(remaining, (), background, log_m, need_all=False)
        if first is None:
            break
        place = [first[1]]
        members = [a for a in remaining if _has(a, place)]
        while True:
            more = _best(members, place, background, log_m, need_all=True)
            if more is None:
                break
            place.append(more[1])
        place = background.canonical(place)
        members = [a for a in remaining if _has(a, place)]
        taken = {a["alarm_id"] for a in members}
        remaining = [a for a in remaining if a["alarm_id"] not in taken]
        groups.append((place, members))
    return groups, remaining


def _merge_same_place(groups: list[Group], background: Background) -> list[Group]:
    """同じ場所を指すグループを1つにする。

    場所がまったく同じもののほか、狭いほうの場所が広いほうの場所に含まれていて、広いほうのアラームがその狭い場所と
    食い違わない(狭い場所のカラムを持っていないか、同じ値を持つ)ときも1つにする。検査によって dims に入っている
    項目が違うので、同じ場所が、細かく言えるグループと大ざっぱにしか言えないグループに分かれるため
    (例: `INVALID_ZERO_RATING` は「cell_cluster=C-7 かつ zr-social」、`BALANCE_CONTINUITY` は「cell_cluster=C-7」)。
    1つにした後の場所は、広いほう(全員が持つほう)。
    """
    out: list[Group] = []
    for place, members in sorted(groups, key=lambda g: (-background.volume(g[0]), len(g[0]), sorted(g[0]))):
        target = None
        for broad in out:       # 広い場所から先に並んでいる
            if not background.within(place, broad[0]):
                continue
            extra = dict(p for p in place if p not in broad[0])
            if all(dict(pairs_of(a)).get(c, v) == v for a in broad[1] for c, v in extra.items()):
                target = broad
                break
        if target is None:
            out.append((list(place), list(members)))
        else:
            target[1].extend(members)
    return out


def group_alarms(alarms: Sequence[dict[str, Any]], background: Background) -> list[Group]:
    """開いているアラームをグループに分ける。[(signature, メンバー)]"""
    by_control: dict[str, list[dict[str, Any]]] = {}
    for alarm in alarms:
        by_control.setdefault(alarm["control"], []).append(alarm)
    tested = {(a["control"], p) for a in alarms for p in pairs_of(a)}
    log_m = math.log(max(1, len(tested)))
    found: list[Group] = []
    leftover: list[dict[str, Any]] = []

    def attach(pool: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """自分の場所がグループの場所の中にあるアラームを、そのグループに入れる。入らなかったものを返す。"""
        rest = []
        for alarm in pool:
            own = pairs_of(alarm)
            fits = [g for g in found if g[0] and own and background.within(own, g[0])]
            if fits:
                min(fits, key=lambda g: (background.volume(g[0]), sorted(g[0])))[1].append(alarm)
            else:
                rest.append(alarm)
        return rest

    def join(groups: Sequence[Group]) -> None:
        """後から見つかったグループ。場所が既にあるグループの場所の中にあれば、そこに入れる。無ければ新しいグループ。
        既にあるグループの場所は広げない(検査ごとに決まった場所を、検査をまたいだ数件のアラームで広げない)。"""
        for place, members in groups:
            fits = [g for g in found if g[0] and background.within(place, g[0])]
            if fits:
                min(fits, key=lambda g: (background.volume(g[0]), sorted(g[0])))[1].extend(members)
            else:
                found.append((place, members))

    for control in sorted(by_control):
        groups, rest = places_of(by_control[control], background, log_m)
        found += groups
        leftover += rest
    found = _merge_same_place(found, background)
    # 検査ごとには集まりが見えなかったアラームを、検査をまたいで一緒に見る(違う検査が1件ずつ同じ装置で鳴った、など)
    groups, leftover = places_of(attach(leftover), background, log_m)
    join(groups)
    loose = attach(leftover)
    # 残り。検査ごと
    rest_groups: dict[str, list[dict[str, Any]]] = {}
    for alarm in loose:
        rest_groups.setdefault(alarm["control"], []).append(alarm)
    for members in rest_groups.values():
        shared = set(pairs_of(members[0]))
        for alarm in members[1:]:
            shared &= set(pairs_of(alarm))
        found.append((sorted(shared, key=lambda p: (background.share(p), p)), members))
    return found


def _split_after_fix(groups: Sequence[Group], live: dict[str, dict[str, Any]]) -> list[Group]:
    """対処済みのインシデントに属しているアラームは、そのインシデントに残す。同じグループのほかのアラーム
    (対処の後に鳴ったもの)は、別のグループにする。場所は同じ。"""
    out: list[Group] = []
    for place, members in groups:
        parts: dict[str | None, list[dict[str, Any]]] = {}
        for a in members:
            fixed = a["incident_id"] if live.get(a["incident_id"], {}).get("status") == "mitigated" else None
            parts.setdefault(fixed, []).append(a)
        out += [(list(place), part) for part in parts.values()]
    return out


def _common_place(places: Sequence[Sequence[Pair]]) -> list[Pair]:
    """どの場所にも共通の値(並びは最初の場所の順)。"""
    first, rest = list(places[0]), [set(map(tuple, p)) for p in places[1:]]
    return [tuple(x) for x in first if all(tuple(x) in r for r in rest)]


def _join_pinned(groups: Sequence[Group], pinned: set[str]) -> list[Group]:
    """人がまとめたインシデント(pinned)のアラームを含むグループを、インシデントごとに1つにつなぐ。"""
    if not pinned:
        return list(groups)
    out: list[Group] = []
    joined: dict[str, int] = {}             # pinned のインシデント -> out の位置
    for place, members in groups:
        keys = sorted({a["incident_id"] for a in members if a["incident_id"] in pinned})
        at = next((joined[k] for k in keys if k in joined), None)
        if at is None:
            out.append((list(place), list(members)))
            at = len(out) - 1
        else:
            old_place, old_members = out[at]
            out[at] = (_common_place([old_place, place]), old_members + list(members))
        for k in keys:
            joined.setdefault(k, at)
    return out


def matches(alarm: dict[str, Any], match: dict[str, Any]) -> bool:
    """分ける条件に合うか: 検査(`control`)が同じで、場所の値(`dims`)が全部同じ。"""
    if match.get("control") and alarm["control"] != match["control"]:
        return False
    dims = alarm.get("dims") or {}
    return all(dims.get(k) == v for k, v in (match.get("dims") or {}).items())


def _apply_splits(groups: Sequence[Group], splits: Sequence[dict[str, Any]]) -> list[Group]:
    """人が分けた条件に合うアラームを、グループから抜き出して、決まりごとに1つのグループにする(先の決まりが優先)。"""
    if not splits:
        return list(groups)
    out: list[Group] = []
    pulled: dict[int, Group] = {}
    for place, members in groups:
        rest = []
        for a in members:
            rule = next((s["split_id"] for s in splits if matches(a, s["match"])), None)
            if rule is None:
                rest.append(a)
                continue
            if rule in pulled:
                old_place, old_members = pulled[rule]
                pulled[rule] = (_common_place([old_place, place]), old_members + [a])
            else:
                pulled[rule] = (list(place), [a])
        if rest:
            out.append((list(place), rest))
    for rule in sorted(pulled):
        place, members = pulled[rule]
        # 抜き出したアラームに共通の値だけを場所にする
        shared = [(c, v) for c, v in place if all((m.get("dims") or {}).get(c) == v for m in members)]
        out.append((shared, members))
    return out


def _refresh(conn, store: AnalyticsStore | None, incident_id: str, signature: list[Pair], now: datetime) -> list:
    """インシデントの場所・題・件数・原因・影響を、いま属している開いたアラームから数え直す。属しているアラームを返す。"""
    members = rows(conn, "SELECT * FROM alarm WHERE incident_id = %s AND status = 'open' ORDER BY alarm_id",
                   (incident_id,))
    if members:
        signature_json = [{"column": c, "value": v} for c, v in signature]
        conn.execute(
            "UPDATE incident SET signature = %s, title = %s, alarm_count = %s, causes = %s, impact = %s, "
            "status = CASE WHEN status = 'cleared' THEN 'open' ELSE status END, updated_at = %s WHERE incident_id = %s",
            (Jsonb(signature_json), _title(signature, members), len(members),
             Jsonb(rank_causes(members, signature_json, conn, store)), Jsonb(incident_impact(store, members)),
             now, incident_id))
    return members


def split_incident(conn, store: AnalyticsStore | None, from_id: str, match: dict[str, Any], *, by: str, reason: str,
                   now: datetime | None = None) -> tuple[str, int]:
    """人がインシデント from_id から、条件 match に合う開いたアラームを別のインシデントに分ける。
    決まりを `incident_split` に残す(次のまとめ直しでも、合うアラームは別にする)。(分けた先の ID, 移したアラームの数)

    合うアラームが無い・全部が合う(分けると元が空になる)ときは ValueError。状態の確かめと勧告ロックは呼ぶ側。"""
    now = now or utc_now()
    alarms = rows(conn, "SELECT * FROM alarm WHERE incident_id = %s AND status = 'open' ORDER BY alarm_id", (from_id,))
    hit = [a for a in alarms if matches(a, match)]
    if not hit:
        raise ValueError("no_matching_alarms")
    if len(hit) == len(alarms):
        raise ValueError("would_empty_incident")
    taken = {r["incident_id"] for r in rows(conn, "SELECT incident_id FROM incident")}
    new_id = _new_id(hit, taken)
    place = [(c, v) for c, v in sorted((match.get("dims") or {}).items())]
    opened = min(aware(a["first_detected_at"]) for a in hit)
    first_alarm = min(aware(a.get("first_event_time") or a["bucket_start"]) for a in hit)
    conn.execute(
        "INSERT INTO incident (incident_id, status, signature, title, opened_at, first_alarm_at, updated_at, alarm_count) "
        "VALUES (%s, 'open', '[]', '', %s, %s, %s, 0)", (new_id, opened, first_alarm, now))
    with conn.cursor() as cur:
        cur.executemany("UPDATE alarm SET incident_id = %s WHERE alarm_id = %s", [(new_id, a["alarm_id"]) for a in hit])
    _refresh(conn, store, new_id, place, now)
    kept = [(c, v) for c, v in ((p["column"], p["value"]) for p in rows(
        conn, "SELECT signature FROM incident WHERE incident_id = %s", (from_id,))[0]["signature"] or [])]
    _refresh(conn, store, from_id, kept, now)
    conn.execute("INSERT INTO incident_split (from_id, into_id, match, split_by, split_at, reason) "
                 "VALUES (%s, %s, %s, %s, %s, %s)", (from_id, new_id, Jsonb(match), by, now, reason))
    incident_docs.sync(conn, [from_id, new_id])
    return new_id, len(hit)


def merge_incidents(conn, store: AnalyticsStore | None, from_id: str, into_id: str, *, by: str, reason: str,
                    now: datetime | None = None) -> int:
    """人がインシデント from_id を into_id にまとめる。開いているアラームを移し、まとめ先の場所・原因・影響を
    数え直し、決まりを `incident_merge` に残す(次のまとめ直しでも分け直さない)。移したアラームの数を返す。

    状態の確かめ(まとめられる状態か、動いている是正が無いか)は呼ぶ側がする。まとめ直しの勧告ロックは呼ぶ側が持つ。"""
    now = now or utc_now()
    moved = conn.execute("UPDATE alarm SET incident_id = %s WHERE incident_id = %s AND status = 'open'",
                         (into_id, from_id)).rowcount
    members = rows(conn, "SELECT * FROM alarm WHERE incident_id = %s AND status = 'open' ORDER BY alarm_id", (into_id,))
    places = [[(p["column"], p["value"]) for p in r["signature"] or []] for r in rows(
        conn, "SELECT signature FROM incident WHERE incident_id = ANY(%s) ORDER BY incident_id", ([into_id, from_id],))]
    signature = _common_place(places) if places else []
    signature_json = [{"column": c, "value": v} for c, v in signature]
    if members:
        conn.execute(
            "UPDATE incident SET signature = %s, title = %s, alarm_count = %s, causes = %s, impact = %s, "
            "status = CASE WHEN status = 'cleared' THEN 'open' ELSE status END, "
            "first_alarm_at = LEAST(first_alarm_at, (SELECT first_alarm_at FROM incident WHERE incident_id = %s)), "
            "updated_at = %s WHERE incident_id = %s",
            (Jsonb(signature_json), _title(signature, members), len(members),
             Jsonb(rank_causes(members, signature_json, conn, store)), Jsonb(incident_impact(store, members)),
             from_id, now, into_id))
    conn.execute("UPDATE incident SET status = 'merged', merged_into = %s, alarm_count = 0, updated_at = %s "
                 "WHERE incident_id = %s", (into_id, now, from_id))
    # 前に from_id にまとめられていたものも、まとめ先を into_id に付け替える(鎖にしない)
    conn.execute("UPDATE incident_merge SET into_id = %s WHERE into_id = %s", (into_id, from_id))
    conn.execute("UPDATE incident SET merged_into = %s WHERE merged_into = %s AND status = 'merged'", (into_id, from_id))
    conn.execute("INSERT INTO incident_merge (from_id, into_id, merged_by, merged_at, reason) VALUES (%s,%s,%s,%s,%s)",
                 (from_id, into_id, by, now, reason))
    incident_docs.sync(conn, [from_id, into_id])
    return moved


def _new_id(members: Sequence[dict[str, Any]], taken: set[str]) -> str:
    first = min(members, key=lambda a: (aware(a["first_detected_at"]), a["alarm_id"]))
    day = aware(first["first_detected_at"]).strftime("%Y%m%d")
    seed = first["alarm_id"]
    while True:
        incident_id = f"INC-{day}-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:8].upper()}"
        if incident_id not in taken:
            return incident_id
        seed += "+"


# 題名に出す名前(画面の言葉にそろえる。console/src/lib/format.ts の CONTROL_LABEL・COLUMN_LABEL と同じ)
_CONTROL_NAME = {
    "UNRATED_USAGE": "Unrated usage", "RATING_MISMATCH": "Rating mismatch", "INVALID_ZERO_RATING": "Invalid zero rating",
    "DUPLICATE_CHARGE": "Duplicate charge", "RECHARGE_ARITHMETIC": "Recharge arithmetic",
    "BALANCE_CONTINUITY": "Balance discontinuity", "FILE_SEQUENCE_GAP": "File sequence gap",
    "FILE_COUNT_MISMATCH": "File count mismatch", "MEDIATION_IN_OUT_DIFF": "Mediation in/out gap",
    "SETTLEMENT_MISMATCH": "Settlement mismatch", "PARSE_REJECT": "Unparseable lines",
}
_COLUMN_NAME = {
    "tariff_id": "tariff", "ne_token": "element", "partner_id": "partner", "circle": "", "cell_cluster": "cell cluster",
    "service": "", "rating_group": "rating group", "format": "format", "source_file": "file",
}


def _scope(pairs: Sequence[tuple[str, Any]]) -> str:
    """「tariff T-014 · data · rating group default」の形。サークルとサービスは値だけで分かるので名前を付けない。"""
    return " · ".join(f"{_COLUMN_NAME.get(c, c)} {v}".strip() for c, v in pairs)


def _title(signature: Sequence[Pair], members: Sequence[dict[str, Any]]) -> str:
    controls = Counter(a["control"] for a in members)
    top = sorted(controls.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    what = _CONTROL_NAME.get(top, top) + (f" +{len(controls) - 1}" if len(controls) > 1 else "")
    where = _scope(list(signature)[:3])
    return f"{what} · {where}" if where else f"{what} · no common scope"


# ふだんの通信量の割合は、数分では変わらない。incident-builder は同じ始まりの期間なら 10 分は数え直さない
BACKGROUND_REUSE_S = 600
# 中身の変わった既存のインシデントの原因・影響を計算し直すのに、1 回のまとめ直しで使う時間の上限。残りは次の回に
# 回す(古いものから)。新しいインシデントは上限なしにすぐ計算する。まとめ直しの 1 回を短く保ち、最初のアラームから
# インシデントまで 5 分以内(docs/nfr.md)を守るため
REFRESH_BUDGET_S = 40.0


def _background(store: AnalyticsStore | None, alarms: Sequence[dict[str, Any]],
                cache: dict[str, Any] | None = None) -> Background:
    cells: list[dict[str, Any]] = []
    if store is not None and alarms:
        spans = [interval(a) for a in alarms]
        start, end = min(s for s, _ in spans), max(e for _, e in spans)
        kept = cache.get("background") if cache is not None else None
        if kept is not None and kept[0] == start and time.monotonic() - kept[2] < BACKGROUND_REUSE_S:
            cells = kept[1]
        else:
            cells = store.usage_counts(start, end, SLICE_COLUMNS)
            if cache is not None:
                cache["background"] = (start, cells, time.monotonic())
    return Background(cells, alarms)


def _cleared_title(signature: Sequence[dict[str, Any]]) -> str:
    place = _scope([(p["column"], p["value"]) for p in signature]) or "no common scope"
    return f"Cleared · {place}"


# まとめ直しを同時に2つ動かさないための勧告ロック。監査記録の鎖のロック(audit._LOCK_KEY)とは別の番号にする。
# まとめ直しは ClickHouse に問い合わせながら1〜2分ロックを持つので、同じ番号だと、その間ログインや承認などの
# 監査記録を書く処理が全部待たされる。
BUNDLE_LOCK_KEY = 727003


def bundle(pg: Any, store: AnalyticsStore | None = None, *, now: datetime | None = None,
           cache: dict[str, Any] | None = None) -> list[str]:
    """アラームをインシデントにまとめ直し、原因の順位と影響を書く。触ったインシデントの ID を返す。

    まとめ直しは ClickHouse に何度も問い合わせるので、アラームが多いと数十秒かかる。その間インシデントの行をロックすると、
    分析担当の確定(`PUT /incidents/{id}/confirm`)が待たされ、まとめる・分ける操作は断られる。そこで、まず
    ロックを取らずに読んで計算し、書くときだけロックを取る。計算の間に人がインシデントを変えていたら(状態、まとめた・
    分けた決まり)、計算をやり直す。アラームの件数の変化は待たない(次のまとめ直しで入る)。
    呼んだ側の開いた接続を渡されたら、その1つのトランザクションの中で、ロックを持ったまま計算する。

    `cache`(incident-builder が持ち続ける入れ物)を渡されたら、メンバーのアラーム(件数・金額・状態・更新時刻)も、
    原因に使う表(分析担当の確認、料金の変更)も前回と同じインシデントは、原因・影響・最初に届いた時刻を
    計算し直さずに前回のものを使う。毎回全部を計算し直すと、ClickHouse が CPU を使い切って、検査(checks)が
    遅れた(2026-12-17 VM、インシデント 27 個で 10 分に約 800 CPU 秒)。
    """
    now = now or utc_now()
    if not isinstance(pg, str) and not hasattr(pg, "connection"):
        with pg_conn(pg) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (BUNDLE_LOCK_KEY,))
            return _write(conn, _plan(conn, store, lock=True, cache=cache), now)
    for _ in range(3):
        with pg_conn(pg) as conn:
            plan = _plan(conn, store, lock=False, cache=cache)
        with pg_conn(pg) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (BUNDLE_LOCK_KEY,))   # 同時に2つ動かさない
            if _human_state(conn) == plan["human"]:
                return _write(conn, plan, now)
        log.info("bundling: incidents changed by a person while planning; planning again")
    with pg_conn(pg) as conn:      # 人の操作が続いて合わなかった。ロックを持ったまま計算する
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (BUNDLE_LOCK_KEY,))
        return _write(conn, _plan(conn, store, lock=True, cache=cache), now)


def _human_state(conn: Any) -> str:
    """人が変えうるインシデントの状態(状態、まとめた先、確定した原因、まとめた・分けた決まり)の指紋。"""
    parts = [rows(conn, "SELECT incident_id, status, merged_into, confirmed_cause FROM incident ORDER BY incident_id"),
             rows(conn, "SELECT * FROM incident_merge ORDER BY 1"),
             rows(conn, "SELECT split_id FROM incident_split ORDER BY split_id")]
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def _plan(conn: Any, store: AnalyticsStore | None, *, lock: bool,
          cache: dict[str, Any] | None = None) -> dict[str, Any]:
    """まとめ直しの中身を計算する(書かない)。"""
    human = _human_state(conn)
    inputs = repr(rows(conn, "SELECT (SELECT count(*) FROM cause_feedback) AS feedback, "
                             "(SELECT count(*) FROM tariff_change) AS tariff_changes, "
                             "(SELECT max(changed_at) FROM tariff_change) AS tariff_changed"))
    live = {r["incident_id"]: r for r in rows(
        conn, "SELECT * FROM incident WHERE status = ANY(%s)" + (" FOR UPDATE" if lock else ""), (list(LIVE),))}
    fixed = {r["incident_id"] for r in rows(conn, "SELECT incident_id FROM incident WHERE status <> ALL(%s)",
                                            (list(LIVE),))}
    # 閉じたインシデントに属したままの開いたアラームは、そのインシデントのもの。作り直さない
    alarms = [a for a in rows(conn, "SELECT * FROM alarm WHERE status = 'open' ORDER BY alarm_id")
              if a["incident_id"] not in fixed]
    plan: dict[str, Any] = {"human": human, "groups": []}
    if not alarms and not any(r["alarm_count"] or r["status"] == "open" for r in live.values()):
        plan["empty"] = True
        return plan
    pinned = {r["into_id"] for r in rows(conn, "SELECT DISTINCT into_id FROM incident_merge")} & set(live)
    splits = rows(conn, "SELECT split_id, match FROM incident_split ORDER BY split_id")
    groups = (_split_after_fix(_apply_splits(_join_pinned(group_alarms(alarms, _background(store, alarms, cache)), pinned),
                                             splits), live)
              if alarms else [])

    # グループ → インシデント。大きいグループから、メンバーが今いちばん多く属しているインシデントを引き継ぐ
    groups.sort(key=lambda g: (-len(g[1]), min(a["alarm_id"] for a in g[1])))
    taken = set(live) | fixed
    claimed: dict[str, int] = {}
    known = cache.setdefault("incidents", {}) if cache is not None else None
    stale: list[tuple[float, dict[str, Any]]] = []
    for index, (signature, members) in enumerate(groups):
        votes = Counter(a["incident_id"] for a in members if a["incident_id"] in live)
        choice = next((i for i, _ in sorted(votes.items(), key=lambda kv: (-kv[1], live[kv[0]]["opened_at"], kv[0]))
                       if i not in claimed), None)
        if choice is None:
            choice = _new_id(members, taken)
            taken.add(choice)
        claimed[choice] = index
        signature_json = [{"column": c, "value": v} for c, v in signature]
        # 原因・影響・最初に届いた時刻は、メンバーのアラームと、原因に使う表(確認、料金の変更)だけで決まる
        key = (inputs, repr(signature), tuple(sorted(
            (a["alarm_id"], a["count"], str(a["amount_over"]), str(a["amount_under"]), str(a["updated_at"]),
             a["status"]) for a in members)))
        group = {"incident_id": choice, "signature": signature, "signature_json": signature_json, "members": members,
                 "key": key,
                 "opened": min(aware(a["first_detected_at"]) for a in members),
                 "first_alarm": min(aware(a.get("first_event_time") or a["bucket_start"]) for a in members)}
        kept = known.get(choice) if known is not None else None
        if kept is not None:
            group["causes"], group["impact"], group["arrival"] = kept[1]
            if kept[0] != key:
                stale.append((kept[2], group))     # 中身が変わった。前の計算を置いておき、時間があれば計算し直す
        else:
            _compute(group, conn, store, known)    # 新しいインシデント(か、覚えていない): すぐ計算する
        plan["groups"].append(group)
    started = time.monotonic()
    for _, group in sorted(stale, key=lambda x: x[0]):
        if time.monotonic() - started > REFRESH_BUDGET_S:
            break
        _compute(group, conn, store, known)
    if known is not None:                           # もう無いインシデントの分は捨てる
        for gone in set(known) - {g["incident_id"] for g in plan["groups"]}:
            del known[gone]
    return plan


def _compute(group: dict[str, Any], conn: Any, store: AnalyticsStore | None, known: dict[str, Any] | None) -> None:
    """インシデントの原因・影響・最初に届いた時刻を計算する。覚えておく入れ物があれば、そこにも入れる。"""
    members = group["members"]
    arrival = store.first_arrival(scopes_of(members)) if store is not None else None
    group["arrival"] = aware(arrival) if arrival is not None else None
    group["causes"] = rank_causes(members, group["signature_json"], conn, store)
    group["impact"] = incident_impact(store, members)
    if known is not None:
        known[group["incident_id"]] = (group["key"], (group["causes"], group["impact"], group["arrival"]),
                                       time.monotonic())


def _write(conn: Any, plan: dict[str, Any], now: datetime) -> list[str]:
    """計算したまとめ直しを書く。ロックを持って呼ぶ。"""
    if plan.get("empty"):
        return []
    live = {r["incident_id"]: r for r in rows(
        conn, "SELECT * FROM incident WHERE status = ANY(%s) FOR UPDATE", (list(LIVE),))}
    claimed = {g["incident_id"] for g in plan["groups"]}
    touched: list[str] = []
    moved_to: dict[str, Counter] = {}
    moves: list[tuple[str, str]] = []
    for g in plan["groups"]:
        incident_id, members, signature_json = g["incident_id"], g["members"], g["signature_json"]
        causes, impact = g["causes"], g["impact"]
        for a in members:
            if a["incident_id"] != incident_id:
                if a["incident_id"]:
                    moved_to.setdefault(a["incident_id"], Counter())[incident_id] += 1
                moves.append((incident_id, a["alarm_id"]))
        previous = live.get(incident_id)
        fresh = (signature_json, len(members), causes, impact)
        if previous is not None and previous["status"] != "cleared" and fresh == (
                previous["signature"], previous["alarm_count"], previous["causes"], previous["impact"]):
            continue
        conn.execute(
            "INSERT INTO incident (incident_id, status, signature, title, opened_at, first_alarm_at, updated_at, "
            "alarm_count, causes, impact, first_arrival_at) VALUES (%s, 'open', %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (incident_id) DO UPDATE SET signature = EXCLUDED.signature, title = EXCLUDED.title, "
            "status = CASE WHEN incident.status = 'cleared' THEN 'open' ELSE incident.status END, "
            "opened_at = LEAST(incident.opened_at, EXCLUDED.opened_at), "
            "first_alarm_at = LEAST(incident.first_alarm_at, EXCLUDED.first_alarm_at), "
            "first_arrival_at = LEAST(incident.first_arrival_at, EXCLUDED.first_arrival_at), "
            "updated_at = EXCLUDED.updated_at, alarm_count = EXCLUDED.alarm_count, causes = EXCLUDED.causes, "
            "impact = EXCLUDED.impact",
            (incident_id, Jsonb(signature_json), _title(g["signature"], members), g["opened"], g["first_alarm"], now,
             len(members), Jsonb(causes), Jsonb(impact), g["arrival"]))
        touched.append(incident_id)
    if moves:
        with conn.cursor() as cur:
            cur.executemany("UPDATE alarm SET incident_id = %s WHERE alarm_id = %s", moves)
    # 開いているアラームが無くなったインシデント
    for incident_id, row in live.items():
        if incident_id in claimed:
            continue
        target = moved_to.get(incident_id)
        if target:      # 全部ほかへ移った
            into = sorted(target.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            if row["status"] in ("open", "cleared"):
                conn.execute("UPDATE incident SET status = 'merged', merged_into = %s, alarm_count = 0, "
                             "updated_at = %s WHERE incident_id = %s", (into, now, incident_id))
            else:       # 分析担当が確認済みのものは状態を変えない。行き先だけ記す
                conn.execute("UPDATE incident SET merged_into = %s, alarm_count = 0, updated_at = %s "
                             "WHERE incident_id = %s", (into, now, incident_id))
        elif row["status"] == "open" or row["alarm_count"]:
            # アラームが全部消えた。いまの題・影響・原因は「開いているアラームなし」に書き換え、消える前の姿は
            # `last_open` に残す(消えたアラームを、いま起きていることのように見せない)。
            # 確認済み・対処済みは状態を変えない(人が付けた状態。題と影響は同じように書き換える)
            last_open = {"title": row["title"], "alarm_count": row["alarm_count"], "impact": row["impact"],
                         "causes": row["causes"], "cleared_at": now.isoformat()}
            conn.execute(
                "UPDATE incident SET status = CASE WHEN status = 'open' THEN 'cleared' ELSE status END, "
                "alarm_count = 0, title = %s, impact = %s, causes = '[]', last_open = %s, updated_at = %s "
                "WHERE incident_id = %s",
                (_cleared_title(row["signature"]), Jsonb(EMPTY_IMPACT), Jsonb(last_open), now, incident_id))
        else:
            continue
        touched.append(incident_id)
    # 過去のインシデントとして検索できるように、変わったインシデントの文書を同じトランザクションで書き直す
    incident_docs.sync(conn, touched)
    return touched
