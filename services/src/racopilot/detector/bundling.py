"""アラームをまとめる。開いているアラームを「共通点」でインシデントにする。

## 考え方

アラームが同じ値(例: `tariff_id=PP199`、`ne_token=NE_X`)を共有していても、その値がふだんの通信の大半を
占めているなら(例: `service=data`)、共有は偶然でも起きる。共通点と呼ぶのは、
**その値のふだんの通信量の割合では説明がつかないほど、アラームがその値に集まっているとき**だけにする。

1. **時間でつなぐ**: アラームの時間帯(確定側は1時間の区切り、程度側は最初の窓〜最後の評価)が重なるか接している
   ものを、鎖のようにつないで1つのまとまりにする。離れた時間のアラームは別のインシデントになる。
2. **意外さを測る**: まとまりの中のアラーム n 件のうち k 件が値 v を持つとする。v のふだんの割合を p
   (順位表 `ranking_entry` の件数の「ふだんの中央値」から出す)として、「アラームが通信量に比例してばらまかれた」
   と仮定したときに k 件以上が v に当たる確率 P = P(Bin(n, p) ≥ k) を計算する。P が小さいほど意外。
3. **偶然で説明できるものは共通点にしない**: まとまりに出てくる (カラム, 値) の組が M 種類あるとき、
   P × M < 1(偶然でここまで重なる組が1つでも出る見込みが1未満)のものだけを共通点の候補にする。
   人が合わせる数字は無い。割合の大きい値(`service=data` など)は、ほとんど全部のアラームが持っていても、
   件数が少ないうちは候補にならない。
4. **最も意外な共通点から順に取る**: 候補のうち P が最小の組を選び、その値を持つアラームを1つのグループにする。
   残りのアラームについて 2〜4 を繰り返す。どの組にも入らないアラームは、場所がまったく同じものどうし
   (場所を持たない「全体」のアラームどうしを含む)でグループにし、それ以外は1件だけのグループになる。
5. **共通点の一覧(signature)**: 選んだ組に、グループの全員が持ち、かつ 3 の条件を満たす組を足す。
   1件だけのグループは、そのアラーム自身の場所(ふだんの割合の小さい順)を signature にする。

control(検査の種類)と確定側・程度側の別は、まとめる条件に使わない。同じ場所・同じ時間帯の確定側と程度側は
同じインシデントに入る。`source_file` のような、通信量の割合を持たない項目も使わない(根拠には使う)。

## インシデントの ID を保つ

インシデントは最初の1件のアラームから作る(`opened_at` = そのアラームを検知した時刻)。アラームが増えるたびに
グループを作り直すが、ID は作り直さない: グループは、メンバーが今いちばん多く属しているインシデントを引き継ぐ
(大きいグループから先に選ぶ)。引き継ぎ先が無いグループだけが新しい ID を取る。
メンバーが全員ほかへ移ったインシデントは、`merged`(`merged_into` = 移った先)にする。
分析担当が閉じたインシデント(closed、merged)には触らない。確認の内容(confirmed_cause など)は書き換えない。

## ふだんの割合が分からないとき

順位表にまだその値が無いとき(検知が1度も動いていない、初めて見る値)は、p を「順位表のそのカラムの1件分」
または「アラームに出てくるそのカラムの値の種類数で等分」と置く。初めて見る値は p が小さくなり、意外として扱われる。
"""
from __future__ import annotations

import hashlib
import logging
import math
from collections import Counter
from datetime import datetime
from typing import Any, Sequence

from psycopg.types.json import Jsonb

from ..analytics import SLICE_COLUMNS, AnalyticsStore
from .causes import rank_causes
from .impact import BUCKET, incident_impact
from .pgutil import aware, pg_conn, rows, utc_now

log = logging.getLogger(__name__)
ACTIVE = ("open", "confirmed", "mitigated")
Pair = tuple[str, str]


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


class Shares:
    """値のふだんの通信量の割合。順位表(件数のふだんの中央値)から出す。"""

    def __init__(self, ranking: Sequence[dict[str, Any]], alarms: Sequence[dict[str, Any]]):
        self._usual: dict[str, dict[str, float]] = {}
        for r in ranking:
            self._usual.setdefault(r["column_name"], {})[r["value"]] = max(0.0, float(r["usual_median"]))
        self._seen: dict[str, set[str]] = {}
        for a in alarms:
            for column, value in pairs_of(a):
                self._seen.setdefault(column, set()).add(value)

    def share(self, pair: Pair) -> float:
        column, value = pair
        usual = self._usual.get(column)
        total = sum(usual.values()) if usual else 0.0
        if total > 0:
            # 順位表に無い値、ふだん 0 の値は「1件分」とみなす(0 にすると確率が計算できない)
            return min(1.0, max(usual.get(value, 0.0), 1.0) / max(total, 1.0))
        return 1.0 / max(2, len(self._seen.get(column, ())))


def pairs_of(alarm: dict[str, Any]) -> list[Pair]:
    """まとめるのに使う (カラム, 値)。通信量の割合が定義できるカラムだけ。"""
    dims = alarm.get("dims") or {}
    return [(c, str(dims[c])) for c in SLICE_COLUMNS if dims.get(c) not in (None, "")]


def interval(alarm: dict[str, Any]) -> tuple[datetime, datetime]:
    start = aware(alarm["bucket_start"])
    end = start + BUCKET
    if alarm["side"] == "degree":
        start = min(start, aware(alarm.get("first_event_time")) or start)
        end = max(end, aware(alarm.get("last_event_time")) or end)
    return start, end


def time_components(alarms: Sequence[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """時間帯が重なるか接しているアラームをつなぐ。"""
    ordered = sorted(alarms, key=lambda a: (interval(a)[0], a["alarm_id"]))
    out: list[list[dict[str, Any]]] = []
    reach: datetime | None = None
    for alarm in ordered:
        start, end = interval(alarm)
        if reach is None or start > reach:
            out.append([])
            reach = end
        out[-1].append(alarm)
        reach = max(reach, end)
    return out


def _candidates(alarms: Sequence[dict[str, Any]], shares: Shares, need_all: bool = False) -> list[tuple[float, Pair, int]]:
    """偶然では説明できない共通点を、意外な順に返す。[(log P, 組, k)]"""
    n = len(alarms)
    counts: Counter = Counter(p for a in alarms for p in pairs_of(a))
    if not counts:
        return []
    log_m = math.log(len(counts))
    found = []
    for pair, k in counts.items():
        if k < 2 or (need_all and k < n):
            continue
        log_p = log_binomial_tail(k, n, shares.share(pair))
        if log_p + log_m < 0:
            found.append((log_p, pair, k))
    found.sort(key=lambda f: (f[0], -f[2], f[1]))
    return found


def group_alarms(alarms: Sequence[dict[str, Any]], shares: Shares) -> list[tuple[list[Pair], list[dict[str, Any]]]]:
    """1つの時間のまとまりを、共通点でグループに分ける。[(signature, メンバー)]"""
    remaining = list(alarms)
    groups: list[tuple[list[Pair], list[dict[str, Any]]]] = []
    while remaining:
        found = _candidates(remaining, shares)
        if not found:
            break
        _, pair, _ = found[0]
        members = [a for a in remaining if pair in pairs_of(a)]
        remaining = [a for a in remaining if pair not in pairs_of(a)]
        signature = [pair] + [p for _, p, _ in _candidates(members, shares, need_all=True) if p != pair]
        groups.append((signature, members))
    # 共通点でまとまらなかったもの。場所がまったく同じ(「全体」どうしを含む)なら同じグループ、あとは1件ずつ
    same_place: dict[tuple, list[dict[str, Any]]] = {}
    for alarm in remaining:
        same_place.setdefault(tuple(sorted(pairs_of(alarm))), []).append(alarm)
    for place, members in same_place.items():
        groups.append((sorted(place, key=lambda p: (shares.share(p), p)), members))
    return groups


def _new_id(members: Sequence[dict[str, Any]], taken: set[str]) -> str:
    first = min(members, key=lambda a: (aware(a["first_detected_at"]), a["alarm_id"]))
    day = aware(first["first_detected_at"]).strftime("%Y%m%d")
    seed = first["alarm_id"]
    while True:
        incident_id = f"INC-{day}-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:8].upper()}"
        if incident_id not in taken:
            return incident_id
        seed += "+"


def _title(signature: Sequence[Pair], members: Sequence[dict[str, Any]]) -> str:
    where = "、".join(f"{c}={v}" for c, v in signature[:3]) or "場所の共通点なし"
    controls = Counter(a["control"] for a in members)
    top = sorted(controls.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    more = f" ほか {len(controls) - 1} 種類" if len(controls) > 1 else ""
    return f"{where}: {top}{more}(アラーム {len(members)} 件)"


def bundle(pg: Any, store: AnalyticsStore | None = None, *, now: datetime | None = None) -> list[str]:
    """アラームをインシデントにまとめ直し、原因の順位と影響を書く。触ったインシデントの ID を返す。"""
    now = now or utc_now()
    with pg_conn(pg) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(727002)")       # 同時に2つ動かさない
        active = {r["incident_id"]: r for r in rows(
            conn, "SELECT * FROM incident WHERE status = ANY(%s) FOR UPDATE", (list(ACTIVE),))}
        alarms = rows(conn, "SELECT * FROM alarm WHERE status = 'open' OR incident_id = ANY(%s) ORDER BY alarm_id",
                      (list(active),))
        # 閉じたインシデントに属したままの開いたアラームは、そのインシデントのもの。作り直さない
        alarms = [a for a in alarms if a["incident_id"] is None or a["incident_id"] in active]
        if not alarms:
            return []
        shares = Shares(rows(conn, "SELECT column_name, value, usual_median FROM ranking_entry WHERE measure = 'count'"),
                        alarms)
        groups: list[tuple[list[Pair], list[dict[str, Any]]]] = []
        for component in time_components(alarms):
            groups += group_alarms(component, shares)

        # グループ → インシデント。大きいグループから、メンバーが今いちばん多く属しているインシデントを引き継ぐ
        groups.sort(key=lambda g: (-len(g[1]), min(a["alarm_id"] for a in g[1])))
        taken = {r["incident_id"] for r in rows(conn, "SELECT incident_id FROM incident")}
        claimed: dict[str, int] = {}
        assigned: list[str] = []
        for index, (_, members) in enumerate(groups):
            votes = Counter(a["incident_id"] for a in members if a["incident_id"] in active)
            choice = next((i for i, _ in sorted(votes.items(), key=lambda kv: (-kv[1], active[kv[0]]["opened_at"], kv[0]))
                           if i not in claimed), None)
            if choice is None:
                choice = _new_id(members, taken)
                taken.add(choice)
            claimed[choice] = index
            assigned.append(choice)

        touched: list[str] = []
        moved_to: dict[str, Counter] = {}
        for (signature, members), incident_id in zip(groups, assigned):
            for a in members:
                if a["incident_id"] != incident_id:
                    if a["incident_id"]:
                        moved_to.setdefault(a["incident_id"], Counter())[incident_id] += 1
                    conn.execute("UPDATE alarm SET incident_id = %s WHERE alarm_id = %s", (incident_id, a["alarm_id"]))
            signature_json = [{"column": c, "value": v} for c, v in signature]
            causes = rank_causes(members, signature_json, conn, store)
            impact = incident_impact(store, members)
            opened = min(aware(a["first_detected_at"]) for a in members)
            first_alarm = min(aware(a.get("first_event_time") or a["bucket_start"]) for a in members)
            previous = active.get(incident_id)
            fresh = (signature_json, len(members), causes, impact)
            if previous is not None and fresh == (previous["signature"], previous["alarm_count"], previous["causes"],
                                                  previous["impact"]):
                continue
            conn.execute(
                "INSERT INTO incident (incident_id, status, signature, title, opened_at, first_alarm_at, updated_at, "
                "alarm_count, causes, impact) VALUES (%s, 'open', %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (incident_id) DO UPDATE SET signature = EXCLUDED.signature, title = EXCLUDED.title, "
                "opened_at = LEAST(incident.opened_at, EXCLUDED.opened_at), "
                "first_alarm_at = LEAST(incident.first_alarm_at, EXCLUDED.first_alarm_at), "
                "updated_at = EXCLUDED.updated_at, alarm_count = EXCLUDED.alarm_count, causes = EXCLUDED.causes, "
                "impact = EXCLUDED.impact",
                (incident_id, Jsonb(signature_json), _title(signature, members), opened, first_alarm, now,
                 len(members), Jsonb(causes), Jsonb(impact)))
            touched.append(incident_id)
        # メンバーが全員ほかへ移ったインシデント
        for incident_id, row in active.items():
            if incident_id in claimed:
                continue
            target = moved_to.get(incident_id)
            if not target:
                continue
            into = sorted(target.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            if row["status"] == "open":
                conn.execute("UPDATE incident SET status = 'merged', merged_into = %s, alarm_count = 0, updated_at = %s "
                             "WHERE incident_id = %s", (into, now, incident_id))
            else:   # 分析担当が確認済みのものは状態を変えない。行き先だけ記す
                conn.execute("UPDATE incident SET merged_into = %s, alarm_count = 0, updated_at = %s "
                             "WHERE incident_id = %s", (into, now, incident_id))
            touched.append(incident_id)
    return touched
