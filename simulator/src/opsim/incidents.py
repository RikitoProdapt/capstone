"""5つのインシデントを最後の4日に入れる。

どのタリフ・装置・相手先・加入者が当たるかは、種と作ったデータから決める(コードに答えは書かない)。
決まっているのは種類と、課題文が指定するクラスタ `C-118` だけ。
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from .common import DAY, money, ts
from .usage import Rec, TimeSampler, UFile
from .world import World

FRAUD_CLUSTER = "C-118"
GT1, GT2, GT3, GT4, GT5 = (f"INC-GT-{i}" for i in range(1, 6))


@dataclass
class Ctx:
    """インシデントの中身。ログ、精算、苦情、正解ファイルを作るときに使う。"""

    win_start: int
    win_end: int
    # 1 tariff
    t1: int = 0
    tariff_id: str = ""
    bad_rates: dict = field(default_factory=dict)
    good_price: int = 0
    bad_price: int = 0
    recs1: list[Rec] = field(default_factory=list)
    # 2 mediation drop
    t2: tuple[int, int] = (0, 0)
    drop_ne: object = None
    dropped: list[Rec] = field(default_factory=list)
    drop_files: list[UFile] = field(default_factory=list)  # 件数が合わないファイル
    lost_files: list[UFile] = field(default_factory=list)  # ファイルごと消えた
    # 3 duplicate
    t3: int = 0
    dup_elements: list = field(default_factory=list)
    dup_pairs: list[tuple[UFile, UFile]] = field(default_factory=list)  # (元, やり直し)
    dup_recs: list[tuple[Rec, Rec]] = field(default_factory=list)
    special_199: tuple[Rec, Rec] | None = None
    # 4 partner
    t4: int = 0
    partner_id: str = ""
    unrated: list[Rec] = field(default_factory=list)
    missing: list[Rec] = field(default_factory=list)
    # 5 fraud
    t5: int = 0
    fraud_subs: list = field(default_factory=list)
    fraud_recs: list[Rec] = field(default_factory=list)


def add_fraud(world: World, recs: list[Rec], rng: random.Random, ctx: Ctx) -> None:
    """5: C-118 の少数の加入者が zr-social を大量に流す。zero-rated でないタリフでも 0 円で課金される。"""
    ctx.t5 = ctx.win_start + 10 * DAY + rng.randrange(6 * 3600)
    cands = [s for s in world.subscribers if s.home_cluster == FRAUD_CLUSTER and s.status == "active"]
    cands.sort(key=lambda s: (s.activation_date, s.msisdn), reverse=True)  # 新しく開通した回線から
    zero = lambda s: "zr-social" in world.tariff_by_id[s.tariff_id].zero_rated  # noqa: E731
    chosen = [s for s in cands if not zero(s)][:5] + [s for s in cands if zero(s)][:3]
    ctx.fraud_subs = chosen
    cells = world.cluster_cells[FRAUD_CLUSTER]
    for s in chosen:
        for _ in range(rng.randint(28, 40)):
            start = rng.randrange(ctx.t5, ctx.win_end)
            qty = max(500_000, int(rng.lognormvariate(15.07, 0.4)))  # 中央値 約3.5GB
            r = Rec(s, "data", "zr-social", start, qty, rng.choice(cells))
            r.gt = GT5
            recs.append(r)
            ctx.fraud_recs.append(r)


def apply_fraud_rating(ctx: Ctx) -> None:
    for r in ctx.fraud_recs:
        r.rated = 0


def apply_partner_gap(world: World, recs: list[Rec], rng: random.Random, ctx: Ctx) -> list[Rec]:
    """4: 相手先1社との同期が止まる。その相手先のローミングは未課金で届き、一部は届かない。

    戻り値は、こちらに届く記録(届かないものを除く)。
    """
    ctx.t4 = ctx.win_start + 11 * DAY + 3600 + rng.randrange(3600)
    counts: dict[str, int] = {}
    for r in recs:
        if r.partner and r.start >= ctx.t4:
            counts[r.partner] = counts.get(r.partner, 0) + 1
    ctx.partner_id = max(sorted(counts), key=lambda p: counts[p])
    kept = []
    for r in recs:
        if r.partner == ctx.partner_id and r.start >= ctx.t4 and not r.gt:
            if rng.random() < 0.15:
                r.state = "missing"
                r.rated = None
                ctx.missing.append(r)
                continue
            r.rated = None
            r.gt = GT4
            ctx.unrated.append(r)
        kept.append(r)
    return kept


def apply_tariff_error(world: World, recs: list[Rec], rng: random.Random, ctx: Ctx) -> None:
    """1: 料金設定のリリースで、あるタリフの roam-data の単価が3倍になる。"""
    ctx.t1 = ctx.win_start + 10 * DAY + 4 * 3600 + rng.randrange(3600)
    counts: dict[str, int] = {}
    for r in recs:
        if r.rg == "roam-data" and r.start >= ctx.t1 and not r.gt:
            counts[r.tariff] = counts.get(r.tariff, 0) + 1
    ctx.tariff_id = max(sorted(counts), key=lambda t: counts[t])
    tariff = world.tariff_by_id[ctx.tariff_id]
    unit_size, price = tariff.rates["roam-data"]
    ctx.good_price, ctx.bad_price = price, price * 3
    ctx.bad_rates = dict(tariff.rates)
    ctx.bad_rates["roam-data"] = (unit_size, ctx.bad_price)
    for r in recs:
        if r.tariff == ctx.tariff_id and r.rg == "roam-data" and r.start >= ctx.t1 and not r.gt:
            r.rated = tariff.rate(r.rg, r.qty, ctx.bad_rates)
            r.gt = GT1
            ctx.recs1.append(r)


def apply_mediation_drop(world: World, files: list[UFile], rng: random.Random, ctx: Ctx) -> None:
    """2: データのゲートウェイ1台が数時間、記録の約9割を落とす。記録は単に届かない。"""
    start = ctx.win_start + 11 * DAY + 3 * 3600 + 1800 + rng.randrange(1800)
    start -= start % 600
    ctx.t2 = (start, start + 9 * 3600 + 1800)
    fraud_circles = {s.circle for s in ctx.fraud_subs}
    gws = world.elements_of("data-gateway")
    eligible = [e for e in gws if len(e.circles) == 4 and not fraud_circles & set(e.circles)] or gws
    ctx.drop_ne = rng.choice(eligible)
    for f in files:
        if f.ne is not ctx.drop_ne or not (ctx.t2[0] <= f.slot < ctx.t2[1]):
            continue
        if rng.random() < 0.10:
            f.lost = True
            ctx.lost_files.append(f)
            for r in f.recs:
                r.state = "dropped"
                ctx.dropped.append(r)
            continue
        hit = False
        for r in f.recs:
            if not r.gt and rng.random() < 0.89:
                r.state = "dropped"
                ctx.dropped.append(r)
                hit = True
        if hit:
            ctx.drop_files.append(f)


def apply_duplicates(world: World, files: list[UFile], rng: random.Random, ctx: Ctx) -> list[UFile]:
    """3: 収集のやり直しで、音声の装置1台とデータのゲートウェイ1台のファイルがもう一度処理される。

    中身は同じで record_id だけが新しい。1人は、ちょうど 199.00 の課金が二重になる。
    """
    d = ctx.win_start + 12 * DAY
    ctx.t3 = d + 15 * 3600 + rng.randrange(1800)
    voice = rng.choice(world.elements_of("voice-mediation"))
    # 不正の加入者がいるサークルと、記録を落とした装置は避ける(インシデントどうしが混ざらないように)。
    fraud_circles = {s.circle for s in ctx.fraud_subs}
    gw = rng.choice(
        [e for e in world.elements_of("data-gateway") if e is not ctx.drop_ne and not fraud_circles & set(e.circles)]
    )
    ctx.dup_elements = [voice, gw]
    chosen = [
        f for f in files
        if not f.lost and f.present and (
            (f.ne is voice and d + 5 * 3600 <= f.slot < d + 13 * 3600)
            or (f.ne is gw and d + 9 * 3600 <= f.slot < d + 12 * 3600)
        )
    ]
    chosen.sort(key=lambda f: (f.ne.host, f.slot, f.created))

    # ちょうど 199.00 になる量に直せる記録を探す(単価が 199.00 を割り切るもの)。
    cands = []
    for f in chosen:
        if f.ne is not gw:
            continue
        for r in f.present:
            t = world.tariff_by_id[r.tariff]
            if r.gt or r.rg in t.zero_rated:
                continue
            unit_size, price = t.rates[r.rg]
            if 19900 % price == 0 and 19900 // price <= 4096:
                cands.append((r, unit_size, 19900 // price))
    special = None
    if cands:
        special, unit_size, units = rng.choice(cands)
        special.qty = (units - 1) * unit_size + rng.randint(1, unit_size)
        special.expected = special.rated = world.tariff_by_id[special.tariff].rate(special.rg, special.qty)

    copies: list[UFile] = []
    for i, f in enumerate(chosen):
        clones = []
        for r in f.present:
            c = Rec(r.sub, r.service, r.rg, r.start, r.qty, r.cell, r.partner)
            c.tariff, c.rated, c.expected, c.ne, c.gt = r.tariff, r.rated, r.expected, r.ne, GT3
            clones.append(c)
            ctx.dup_recs.append((r, c))
            if r is special:
                ctx.special_199 = (r, c)
        nf = UFile(f.ne, f.slot, ctx.t3 + i * 11, clones)
        nf.copy_of = f
        copies.append(nf)
        ctx.dup_pairs.append((f, nf))
    return copies


# ---------------------------------------------------------------- 正解ファイル


def _msisdns(recs) -> list[str]:
    return sorted({r.sub.msisdn for r in recs})


def _circles(recs) -> list[str]:
    return sorted({r.sub.circle for r in recs})


def _hours(recs) -> int:
    return len({r.start // 3600 for r in recs})


def ground_truth(world: World, ctx: Ctx) -> list[dict]:
    end = ts(ctx.win_end)
    t = world.tariff_by_id[ctx.tariff_id]
    over1 = sum(r.rated - r.expected for r in ctx.recs1)
    inc1 = {
        "gt_incident_id": GT1,
        "type": "tariff_error",
        "root_cause_class": "tariff",
        "summary": f"料金設定のリリースで {ctx.tariff_id} の roam-data の単価が {money(ctx.good_price)} から {money(ctx.bad_price)} になり、取りすぎ",
        "window": {"start": ts(ctx.t1), "end": end},
        "dims": {"service": "roaming", "rating_group": "roam-data", "tariff_id": ctx.tariff_id, "circles": _circles(ctx.recs1)},
        "affected_msisdns": _msisdns(ctx.recs1),
        "labelled_record_count": len(ctx.recs1),
        "expected_over_amount": over1 / 100,
        "expected_under_amount": 0.0,
        "expected_controls": {"RATING_MISMATCH": len(ctx.recs1)},
        "hour_buckets": _hours(ctx.recs1),
        "detail": {
            "config_version_bad": t.config_version + 1,
            "config_version_good": t.config_version,
            "unit_size": t.rates["roam-data"][0],
            "documented_price_per_unit": ctx.good_price / 100,
            "charged_price_per_unit": ctx.bad_price / 100,
        },
    }
    under2 = sum(r.expected for r in ctx.dropped)
    inc2 = {
        "gt_incident_id": GT2,
        "type": "mediation_drop",
        "root_cause_class": "mediation",
        "summary": f"{ctx.drop_ne.host} がデータの記録の約9割を落とした(課金されず、取り漏れ)",
        "window": {"start": ts(ctx.t2[0]), "end": ts(ctx.t2[1])},
        "dims": {"service": "data", "ne_host": ctx.drop_ne.host, "format": "csv", "circles": sorted(ctx.drop_ne.circles)},
        "affected_msisdns": _msisdns(ctx.dropped),
        "labelled_record_count": 0,
        "absent_record_count": len(ctx.dropped),
        "expected_over_amount": 0.0,
        "expected_under_amount": under2 / 100,
        "expected_controls": {
            "FILE_COUNT_MISMATCH": len(ctx.drop_files),
            "MEDIATION_IN_OUT_DIFF": len(ctx.drop_files),
            "FILE_SEQUENCE_GAP": _gap_count(ctx.lost_files),
        },
        "detail": {
            "files_with_count_mismatch": [
                {"file": f.name, "seq": f.seq, "declared": f.declared, "present": len(f.present)} for f in ctx.drop_files
            ],
            "lost_files": [{"file": f.name, "seq": f.seq, "records": len(f.recs)} for f in ctx.lost_files],
            # 届かない記録。record_id は下流には現れない。
            "dropped_records": [
                {
                    "record_id": r.rid, "msisdn": r.sub.msisdn, "start_time": ts(r.start), "quantity": r.qty,
                    "rating_group": r.rg, "tariff_id": r.tariff, "circle": r.sub.circle,
                    "expected_amount": r.expected / 100,
                }
                for r in sorted(ctx.dropped, key=lambda r: r.rid)
            ],
        },
    }
    copies = [c for _, c in ctx.dup_recs]
    inc3 = {
        "gt_incident_id": GT3,
        "type": "duplicate_charging",
        "root_cause_class": "mediation",
        "summary": "収集のやり直しで同じファイルが2回処理され、同じ利用が別の record_id で二重に課金された",
        "window": {"start": ts(min((r.start for r in copies), default=ctx.t3)), "end": ts(ctx.t3 + 11 * len(ctx.dup_pairs) + 60)},
        "dims": {
            "ne_hosts": sorted(e.host for e in ctx.dup_elements),
            "services": sorted({r.service for r in copies}),
            "circles": _circles(copies),
        },
        "affected_msisdns": _msisdns(copies),
        "labelled_record_count": len(copies),
        "expected_over_amount": sum(c.rated or 0 for c in copies) / 100,
        "expected_under_amount": 0.0,
        "expected_controls": {"DUPLICATE_CHARGE": len(copies)},
        "detail": {
            "reprocessed_at": ts(ctx.t3),
            "files": [{"original": a.name, "reprocessed": b.name, "records": len(b.recs)} for a, b in ctx.dup_pairs],
            "double_charge_199": None
            if ctx.special_199 is None
            else {
                "msisdn": ctx.special_199[0].sub.msisdn,
                "original_record_id": ctx.special_199[0].rid,
                "duplicate_record_id": ctx.special_199[1].rid,
                "amount": ctx.special_199[1].rated / 100,
            },
        },
    }
    p_recs = ctx.unrated + ctx.missing
    inc4 = {
        "gt_incident_id": GT4,
        "type": "partner_gap",
        "root_cause_class": "partner",
        "summary": f"相手先 {ctx.partner_id} との同期が止まり、そのローミングが未課金で届く。一部は届かず、精算ファイルと合わない",
        "window": {"start": ts(ctx.t4), "end": end},
        "dims": {"service": "roaming", "partner_id": ctx.partner_id, "circles": _circles(p_recs)},
        "affected_msisdns": _msisdns(p_recs),
        "labelled_record_count": len(ctx.unrated),
        "absent_record_count": len(ctx.missing),
        "expected_over_amount": 0.0,
        "expected_under_amount": sum(r.expected for r in p_recs) / 100,
        "expected_controls": {"UNRATED_USAGE": len(ctx.unrated)},
        "hour_buckets": _hours(ctx.unrated),
        "detail": {
            "unrated_amount": sum(r.expected for r in ctx.unrated) / 100,
            "missing_amount": sum(r.expected for r in ctx.missing) / 100,
        },
    }
    invalid = [r for r in ctx.fraud_recs if r.expected > 0]
    inc5 = {
        "gt_incident_id": GT5,
        "type": "fraud_zero_rating_abuse",
        "root_cause_class": "fraud",
        "summary": f"クラスタ {FRAUD_CLUSTER} の数回線が zr-social を大量に流した。zero-rated でないタリフの分も 0 円で課金されている",
        "window": {"start": ts(ctx.t5), "end": end},
        "dims": {
            "service": "data", "rating_group": "zr-social", "cell_cluster": FRAUD_CLUSTER,
            "circles": _circles(ctx.fraud_recs),
            "tariff_ids": sorted({r.tariff for r in ctx.fraud_recs}),
        },
        "affected_msisdns": _msisdns(ctx.fraud_recs),
        "labelled_record_count": len(ctx.fraud_recs),
        "expected_over_amount": 0.0,
        "expected_under_amount": sum(r.expected for r in invalid) / 100,
        "expected_controls": {"INVALID_ZERO_RATING": len(invalid)},
        "hour_buckets": _hours(ctx.fraud_recs),
        "detail": {
            "msisdns_on_non_zero_rated_tariff": _msisdns(invalid),
            "msisdns_on_zero_rated_tariff": _msisdns([r for r in ctx.fraud_recs if r.expected == 0]),
            "total_volume_kb": sum(r.qty for r in ctx.fraud_recs),
        },
    }
    return [inc1, inc2, inc3, inc4, inc5]


def _gap_count(lost: list[UFile]) -> int:
    """続けて消えたファイルは、連番の飛び1回として見える。"""
    seqs = sorted(f.seq for f in lost)
    return sum(1 for i, s in enumerate(seqs) if i == 0 or s != seqs[i - 1] + 1)
