"""プリペイド残高の通し計算。チャージで増え、課金で減る。時刻の順に1人ずつ追う。

ふだんのデータでは次が厳密に成り立つ(金額は整数のパイサで計算する):
  balance_before + amount == balance_after
  次のチャージの balance_before == 前のチャージの balance_after − その間の rated_amount の合計
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from .usage import TimeSampler
from .world import Subscriber, World

DENOMS = [1900, 2900, 4900, 7900, 9900, 14900, 19900, 23900, 29900, 39900, 49900, 59900]


@dataclass
class Recharge:
    sub: Subscriber
    time: int
    channel: str
    amount: int
    before: int
    after: int
    rid: str = ""


def _channel(rng: random.Random, sub: Subscriber) -> str:
    if rng.random() < 0.7:
        return sub.preferred_channel
    return rng.choice(["retail", "wallet", "partner"])


def _habit_amount(rng: random.Random, sub: Subscriber) -> int:
    centre = 3 + min(6, int(sub.monthly // 15))
    return DENOMS[max(0, min(len(DENOMS) - 1, centre + rng.randint(-3, 2)))]


def simulate(
    world: World,
    charges: dict[int, list[tuple[int, int]]],
    habits: dict[int, list[tuple[int, int, str]]],
    opening: dict[int, int],
    seed_rng: random.Random,
) -> tuple[list[Recharge], dict[int, int]]:
    """charges: 加入者 → [(時刻, 額)]。habits: 加入者 → [(時刻, 額, 経路)]。→ チャージの一覧と最終残高。"""
    out: list[Recharge] = []
    final: dict[int, int] = {}
    for sub in world.subscribers:
        rng = random.Random(f"{seed_rng.random()}")
        bal = opening[sub.idx]
        ch = sorted(charges.get(sub.idx, ()))
        charge_times = {t for t, _ in ch}
        events: list[tuple[int, int, int, str]] = [(t, 1, c, "") for t, c in ch]
        used = set(charge_times)
        for t, amount, channel in habits.get(sub.idx, ()):
            # 課金と同じ秒、その直前の秒は避ける(直前に入るチャージの場所を空けておく)
            while t in used or (t + 1) in charge_times:
                t += 1
            used.add(t)
            events.append((t, 0, amount, channel))
        events.sort()
        last = -1  # この加入者で最後に起きた出来事の時刻
        i = 0
        while i < len(events):
            t, kind, amount, channel = events[i]
            if kind == 0:
                out.append(Recharge(sub, t, channel, amount, bal, bal + amount))
                bal += amount
                last = t
                i += 1
                continue
            # 同じ時刻の課金(二重課金)はまとめて扱う
            total = 0
            while i < len(events) and events[i][0] == t and events[i][1] == 1:
                total += events[i][2]
                i += 1
            if bal < total:
                # 残高が足りない。利用の少し前にチャージが入る。
                need = total - bal
                amount = next((d for d in DENOMS if d >= need), -(-need // 10000) * 10000)
                lo = max(last + 1, t - 1800)
                rt = rng.randint(lo, t - 1)  # last < rt < t。この間にほかの出来事はない
                used.add(rt)
                out.append(Recharge(sub, rt, _channel(rng, sub), amount, bal, bal + amount))
                bal += amount
            bal -= total
            last = t
        final[sub.idx] = bal
    return out, final


def build_recharges(
    world: World,
    charges: dict[int, list[tuple[int, int]]],
    sampler: TimeSampler,
    rng: random.Random,
    target: int,
) -> tuple[list[Recharge], dict[int, int], dict[int, int]]:
    """残高が足りなくなったときのチャージに、習慣のチャージを足して、合計を目標の件数に近づける。"""
    subs = [s for s in world.subscribers if s.status != "suspended"]
    weights = [0.3 + s.activity for s in subs]
    opening = {s.idx: rng.randint(5, 150) * 100 + rng.choice([0, 0, 50, 25, 75]) for s in world.subscribers}
    cands = []
    for s in rng.choices(subs, weights, k=target):
        cands.append((s.idx, sampler.sample(rng, s.home_cluster, "sms"), _habit_amount(rng, s), _channel(rng, s)))

    def run(h: int):
        habits: dict[int, list] = {}
        for idx, t, amount, channel in cands[:h]:
            habits.setdefault(idx, []).append((t, amount, channel))
        return simulate(world, charges, habits, opening, random.Random(f"{world.seed}/balance"))

    lo, hi = 0, target
    while lo < hi:  # 合計が目標以上になる最小の h
        mid = (lo + hi) // 2
        if len(run(mid)[0]) >= target:
            hi = mid
        else:
            lo = mid + 1
    recharges, final = run(lo)
    recharges.sort(key=lambda r: (r.time, r.sub.idx))
    for n, r in enumerate(recharges, 1):
        r.rid = f"RCH{_ymd(r.time)}{n:07d}"
    return recharges, final, opening


def _ymd(epoch: int) -> str:
    from .common import ymd

    return ymd(epoch)[2:]
