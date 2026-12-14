"""過去の14日の5つのインシデントの段取り。いつ、どの装置・タリフ・相手先・加入者に起こすか。

過去の14日は、送り手(`opsim.live` の Operator)を偽の時計で回して作る(`opsim.generate`)。インシデントは
送り手の障害として、ここで決めた時刻に起きる(1 だけは障害ではなく、料金設定の版の履歴にある悪い版)。
どれに当たるかは、種と世界から決める(コードに答えは書かない)。決まっているのは種類と、課題文が指定する
クラスタ `C-118` と、0 円の不正を流す回線の数(8)だけ。
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from .common import DAY
from .world import World

FRAUD_CLUSTER = "C-118"
GT1, GT2, GT3, GT4, GT5 = (f"INC-GT-{i}" for i in range(1, 6))


@dataclass
class Plan:
    win_start: int
    win_end: int
    # 1 料金設定の誤り
    t1: int = 0
    tariff_id: str = ""
    good_price: int = 0
    bad_price: int = 0
    bad_rates: dict = field(default_factory=dict)
    # 2〜5 は送り手の障害として起こす: {id, kind, params, start, until}
    schedule: list[dict] = field(default_factory=list)
    # 3 の中で、ちょうど 199.00 になる二重課金を1件作る: {element, from, to}
    plan_199: dict | None = None
    # 3 で読み直すファイルを、装置ごとに何秒ぶん残しておくか
    retention: dict[str, int] = field(default_factory=dict)

    def item(self, gt_id: str) -> dict:
        return next(i for i in self.schedule if i["id"] == gt_id)


def plan(world: World, rng: random.Random, win_start: int, win_end: int) -> Plan:
    p = Plan(win_start, win_end)
    d10, d11, d12 = win_start + 10 * DAY, win_start + 11 * DAY, win_start + 12 * DAY

    # 5: C-118 の新しく開通した回線が、10日目の朝から zr-social を大量に流す。
    t5 = d10 + rng.randrange(6 * 3600)
    cands = [s for s in world.subscribers if s.home_cluster == FRAUD_CLUSTER and s.status == "active"]
    cands.sort(key=lambda s: (s.activation_date, s.msisdn), reverse=True)
    zero = lambda s: "zr-social" in world.tariff_by_id[s.tariff_id].zero_rated  # noqa: E731
    fraud = [s for s in cands if not zero(s)][:5] + [s for s in cands if zero(s)][:3]
    fraud_circles = {s.circle for s in fraud}
    p.schedule.append({
        "id": GT5, "kind": "fraud", "start": t5, "until": win_end,
        "params": {"cluster": FRAUD_CLUSTER, "subscribers": [s.idx for s in fraud], "per_hour": 0.35},
    })

    # 1: 10日目の 4 時台、roam-data をいちばん多く使うタリフの単価が 3 倍になる版が出る。
    p.t1 = d10 + 4 * 3600 + rng.randrange(3600)
    use: dict[str, float] = {}
    for s in world.subscribers:
        if s.status == "active":
            use[s.tariff_id] = use.get(s.tariff_id, 0.0) + s.activity * s.roam_p
    p.tariff_id = max(sorted(use), key=lambda t: use[t])
    tariff = world.tariff_by_id[p.tariff_id]
    unit_size, price = tariff.rates["roam-data"]
    p.good_price, p.bad_price = price, price * 3
    p.bad_rates = dict(tariff.rates)
    p.bad_rates["roam-data"] = (unit_size, p.bad_price)

    # 4: 11日目の 1 時台から、いちばん多く使われる相手先との同期が止まる(期間の終わりまで)。
    t4 = d11 + 3600 + rng.randrange(3600)
    partner = max(world.partners, key=lambda x: x.weight).partner_id
    p.schedule.append({
        "id": GT4, "kind": "partner-gap", "start": t4, "until": win_end,
        "params": {"partner": partner, "missing": 0.15, "unrated": True},
    })

    # 2: 11日目の 3:30〜4:00 から 9 時間半、4 サークルのゲートウェイ1台が記録の約 9 割を落とす。
    # 不正の加入者のいるサークルは避ける(インシデントどうしが混ざらないように)。
    t2 = d11 + 3 * 3600 + 1800 + rng.randrange(1800)
    t2 -= t2 % 600
    gws = world.elements_of("data-gateway")
    eligible = [e for e in gws if len(e.circles) == 4 and not fraud_circles & set(e.circles)] or gws
    drop = rng.choice(eligible)
    p.schedule.append({
        "id": GT2, "kind": "drop", "start": t2, "until": t2 + 9 * 3600 + 1800,
        "params": {"element": drop.label, "fraction": 0.89, "lost_files": 0.10, "stage": "both"},
    })

    # 3: 12日目の 15 時台、収集のやり直しで、音声の装置1台(5〜13時の8時間ぶん)とゲートウェイ1台(9〜12時の
    # 3時間ぶん)のファイルが、新しい連番と record_id でもう一度届く。
    t3 = d12 + 15 * 3600 + rng.randrange(1800)
    voice = rng.choice(world.elements_of("voice-mediation"))
    gw = rng.choice([e for e in gws if e is not drop and not fraud_circles & set(e.circles)])
    windows = {voice.label: [d12 + 5 * 3600, d12 + 13 * 3600], gw.label: [d12 + 9 * 3600, d12 + 12 * 3600]}
    p.schedule.append({
        "id": GT3, "kind": "duplicate", "start": t3, "until": t3 + 1,
        "params": {"elements": [voice.label, gw.label], "windows": windows, "once": True},
    })
    p.retention = {voice.label: t3 - windows[voice.label][0] + 3600, gw.label: t3 - windows[gw.label][0] + 3600}
    p.plan_199 = {"element": gw.label, "from": windows[gw.label][0], "to": windows[gw.label][1]}
    p.schedule.sort(key=lambda i: i["start"])
    return p
