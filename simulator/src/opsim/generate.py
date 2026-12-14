"""データセット(過去の14日)を作る。

    uv run python -m opsim.generate --seed 7 --out data/generated [--peak-rate 50]

過去の14日は、送り手(`opsim.live` の Operator)を偽の時計で14日ぶん回して作る。いま動いている送り手と同じ仕組み、
同じ量(週でいちばん多い時間の毎秒の件数 `--peak-rate`)、同じ1日の波なので、過去と「いま」が1本の流れになる。
5つのインシデントは、決まった時刻に起きる(`incidents.plan`)。終わりの状態を `live_state.json` に残し、送り手は
その続きから作る(`docs/live-operator.md`)。

同じ種と同じ設定からは、いつも同じバイト列ができる。相対パスはリポジトリの根から解釈する。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import shutil
import time
from email.utils import formatdate
from pathlib import Path

from . import complaints as cmp
from . import incidents as inc
from .common import CLEAN_DAYS, DAY, DAYS, END_DATE, money, resolve, sub_rng, to_epoch, ts, window
from .landing import Inbox
from .live import Operator
from .logs import Noise, build_releases, build_secrets
from .pattern import load_pattern
from .population import Population
from .tariffdoc import clauses, write_tariff_pdf
from .usage import Rec
from .world import World, build_world

COMPLAINTS = 5_000  # 苦情の数(倍率 1 のとき)
STEP = 10  # 偽の時計の1歩(秒)
RELEASE_LAG = 7200  # チャージとログを時刻の順に書くために、これより新しいものは待たせる(秒)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _json(path: Path, obj) -> None:
    _write(path, json.dumps(obj, ensure_ascii=False, indent=1) + "\n")


class DatasetSink:
    """チャージとログを、データセットのファイル(recharges.jsonl、logs.txt)に、届く順に書く。"""

    def __init__(self, out: Path):
        out.mkdir(parents=True, exist_ok=True)
        self.files = {"op.recharge": open(out / "recharges.jsonl", "w", encoding="utf-8", newline="\n"),
                      "op.log": open(out / "logs.txt", "w", encoding="utf-8", newline="\n")}
        self.count = {"op.recharge": 0, "op.log": 0}
        self.last = {"op.recharge": 0, "op.log": 0}
        self.sent = self.errors = 0

    def send(self, when: int, topic: str, key: str, line_no: int, value: str) -> None:
        if topic not in self.files:  # eval.label は正解のファイルにまとめる
            return
        assert when >= self.last[topic], f"{topic} が時刻の順に並ばない"
        self.last[topic] = when
        self.files[topic].write(value + "\n")
        self.count[topic] += 1
        self.sent += 1

    def close(self) -> None:
        for f in self.files.values():
            f.close()


class CountingInbox(Inbox):
    """データセットの置き場(usage/<装置>/、settlement/)。利用記録の行数を数える。"""

    def __init__(self, root: Path):
        super().__init__(root)
        self.usage_records = 0
        self.by_fmt = {"csv": 0, "fw": 0}
        self.settlement_lines = 0

    def put(self, kind: str, name: str, lines: list[str], when: int, sub: str = "") -> Path:
        if kind == "usage":
            self.usage_records += len(lines) - 2
            self.by_fmt["csv" if name.endswith(".csv") else "fw"] += 1
        else:
            self.settlement_lines += len(lines) - 2
        return super().put(kind, name, lines, when, sub)


class Facts:
    """過去を作りながら、正解のファイルと苦情に要る事実を控える(Operator から呼ばれる)。"""

    def __init__(self, plan: inc.Plan, general: list[tuple]):
        self.plan = plan
        self.win_start, self.win_end = plan.win_start, plan.win_end
        self.tariff_id, self.good_price, self.t1 = plan.tariff_id, plan.good_price, plan.t1
        self.t3 = plan.item(inc.GT3)["start"]
        self.by: dict[str, dict] = {
            g: {"count": 0, "msisdns": set(), "circles": set(), "hours": set(), "over": 0, "under": 0,
                "absent": 0, "invalid": 0, "invalid_msisdns": set(), "zero_msisdns": set(), "tariffs": set(),
                "services": set(), "volume": 0}
            for g in (inc.GT1, inc.GT2, inc.GT3, inc.GT4, inc.GT5)
        }
        self.recs1: dict[int, list] = {}  # 1 の苦情の材料: 加入者 → 取りすぎの記録(3件まで)
        self.unrated: dict[int, Rec] = {}  # 4 の苦情の材料
        self.dup_first: dict[int, tuple] = {}  # 3 の苦情の材料: 加入者 → 最初の (元, 写し)
        self.dup_files: list[tuple[str, str, int]] = []
        self.special: Rec | None = None
        self.special_199: tuple | None = None
        self.dropped_records: list[dict] = []
        self.lost: list[dict] = []
        self.short: list[dict] = []
        self.unrated_amount = 0
        self.missing_amount = 0
        self.missing_by_day: dict[str, int] = {}
        self.settlement: list[dict] = []
        self.general = [[sub, when, None] for sub, when in general]
        self.general_by_sub: dict[int, list] = {}
        for g in self.general:
            self.general_by_sub.setdefault(g[0].idx, []).append(g)

    def _hit(self, gid: str, r: Rec) -> dict:
        b = self.by[gid]
        b["first"] = min(b.get("first", r.start), r.start)
        b["msisdns"].add(r.sub.msisdn)
        b["circles"].add(r.sub.circle)
        b["hours"].add(r.start // 3600)
        return b

    # ---- Operator から

    def labelled(self, r: Rec, f) -> None:
        if r.gt not in self.by:
            return
        b = self._hit(r.gt, r)
        b["count"] += 1
        b["tariffs"].add(r.tariff)
        b["services"].add(r.service)
        if r.gt == inc.GT1:
            b["over"] += r.rated - r.expected
            lst = self.recs1.setdefault(r.sub.idx, [])
            if len(lst) < 3:
                lst.append(r)
        elif r.gt == inc.GT3:
            b["over"] += r.rated or 0
        elif r.gt == inc.GT4:
            b["under"] += r.expected
            self.unrated_amount += r.expected
            self.unrated.setdefault(r.sub.idx, r)
        elif r.gt == inc.GT5:
            b["volume"] += r.qty
            if r.expected > 0:
                b["invalid"] += 1
                b["under"] += r.expected
                b["invalid_msisdns"].add(r.sub.msisdn)
            else:
                b["zero_msisdns"].add(r.sub.msisdn)

    def dropped(self, r: Rec, labels: list[str]) -> None:
        if inc.GT2 not in labels:
            return
        b = self._hit(inc.GT2, r)
        b["absent"] += 1
        b["under"] += r.expected
        self.dropped_records.append({
            "record_id": r.rid, "msisdn": r.sub.msisdn, "start_time": ts(r.start), "quantity": r.qty,
            "rating_group": r.rg, "tariff_id": r.tariff, "circle": r.sub.circle, "expected_amount": r.expected / 100,
        })

    def missing(self, r: Rec, inj_id: str) -> None:
        if inj_id != inc.GT4:
            return
        b = self._hit(inc.GT4, r)
        b["absent"] += 1
        b["under"] += r.expected
        self.missing_amount += r.expected
        day = ts(r.start)[:10]
        self.missing_by_day[day] = self.missing_by_day.get(day, 0) + 1

    def lost_file(self, inj_id: str, f) -> None:
        if inj_id == inc.GT2:
            self.lost.append({"file": f.name, "seq": f.seq, "records": len(f.recs)})

    def short_file(self, inj_id: str, f, out: int) -> None:
        if inj_id == inc.GT2:
            self.short.append({"file": f.name, "seq": f.seq, "declared": f.declared, "present": len(f.present)})

    def dup_file(self, orig, copy) -> None:
        self.dup_files.append((orig.name, copy.name, len(copy.recs)))
        for o, c in zip(orig.present, copy.recs):
            self.dup_first.setdefault(c.sub.idx, (o, c))
            if o is self.special:
                self.special_199 = (o, c)

    def special_199_rec(self, r: Rec) -> None:
        self.special = r

    def recharge(self, rc) -> None:
        for g in self.general_by_sub.get(rc.sub.idx, ()):
            if rc.time <= g[1] and (g[2] is None or rc.time >= g[2].time):
                g[2] = rc

    def settlement_mismatch(self, name, pid, day, rg, pc, pa, oc, oa, t) -> None:
        self.settlement.append({
            "file": name, "partner_id": pid, "usage_date": ts(day)[:10], "rating_group": rg,
            "partner_count": pc, "partner_amount": pa / 100, "our_count": oc, "our_amount": oa / 100, "arrives_at": ts(t),
        })

    # ---- 苦情が読む形

    @property
    def dup_recs(self) -> list[tuple]:
        return list(self.dup_first.values()) + ([self.special_199] if self.special_199 else [])


def _gaps(lost: list[dict]) -> int:
    """続けて消えたファイルは、連番の飛び1回として見える。"""
    seqs = sorted(x["seq"] for x in lost)
    return sum(1 for i, s in enumerate(seqs) if i == 0 or s != seqs[i - 1] + 1)


def ground_truth(world: World, plan: inc.Plan, facts: Facts, releases: list[dict]) -> list[dict]:
    end = ts(plan.win_end)
    b = facts.by
    t = world.tariff_by_id[plan.tariff_id]
    bad = max(r["config_version"] for r in releases if r["tariff_id"] == plan.tariff_id)
    i2, i3, i4, i5 = (plan.item(g) for g in (inc.GT2, inc.GT3, inc.GT4, inc.GT5))
    drop_ne = world.element_by_label[i2["params"]["element"]]
    dup_ne = [world.element_by_label[x] for x in i3["params"]["elements"]]
    hours = lambda g: len(b[g]["hours"])  # noqa: E731
    return [
        {
            "gt_incident_id": inc.GT1, "type": "tariff_error", "root_cause_class": "tariff",
            "summary": f"料金設定のリリースで {plan.tariff_id} の roam-data の単価が {money(plan.good_price)} から "
                       f"{money(plan.bad_price)} になり、取りすぎ",
            "window": {"start": ts(plan.t1), "end": end},
            "dims": {"service": "roaming", "rating_group": "roam-data", "tariff_id": plan.tariff_id,
                     "circles": sorted(b[inc.GT1]["circles"])},
            "affected_msisdns": sorted(b[inc.GT1]["msisdns"]),
            "labelled_record_count": b[inc.GT1]["count"],
            "expected_over_amount": b[inc.GT1]["over"] / 100, "expected_under_amount": 0.0,
            "expected_controls": {"RATING_MISMATCH": b[inc.GT1]["count"]},
            "hour_buckets": hours(inc.GT1),
            "detail": {"config_version_bad": bad, "config_version_good": bad - 1, "unit_size": t.rates["roam-data"][0],
                       "documented_price_per_unit": plan.good_price / 100, "charged_price_per_unit": plan.bad_price / 100},
        },
        {
            "gt_incident_id": inc.GT2, "type": "mediation_drop", "root_cause_class": "mediation",
            "summary": f"{drop_ne.host} がデータの記録の約9割を落とした(課金されず、取り漏れ)",
            "window": {"start": ts(i2["start"]), "end": ts(i2["until"])},
            "dims": {"service": "data", "ne_host": drop_ne.host, "format": "csv", "circles": sorted(drop_ne.circles)},
            "affected_msisdns": sorted(b[inc.GT2]["msisdns"]),
            "labelled_record_count": 0, "absent_record_count": b[inc.GT2]["absent"],
            "expected_over_amount": 0.0, "expected_under_amount": b[inc.GT2]["under"] / 100,
            "expected_controls": {"FILE_COUNT_MISMATCH": len(facts.short), "MEDIATION_IN_OUT_DIFF": len(facts.short),
                                  "FILE_SEQUENCE_GAP": _gaps(facts.lost)},
            "detail": {"files_with_count_mismatch": facts.short, "lost_files": facts.lost,
                       "dropped_records": sorted(facts.dropped_records, key=lambda d: d["record_id"])},
        },
        {
            "gt_incident_id": inc.GT3, "type": "duplicate_charging", "root_cause_class": "mediation",
            "summary": "収集のやり直しで同じファイルが2回処理され、同じ利用が別の record_id で二重に課金された",
            "window": {"start": ts(b[inc.GT3].get("first", i3["start"])),
                       "end": ts(i3["start"] + 11 * len(facts.dup_files) + 60)},
            "dims": {"ne_hosts": sorted(e.host for e in dup_ne), "services": sorted(b[inc.GT3]["services"]),
                     "circles": sorted(b[inc.GT3]["circles"])},
            "affected_msisdns": sorted(b[inc.GT3]["msisdns"]),
            "labelled_record_count": b[inc.GT3]["count"],
            "expected_over_amount": b[inc.GT3]["over"] / 100, "expected_under_amount": 0.0,
            "expected_controls": {"DUPLICATE_CHARGE": b[inc.GT3]["count"]},
            "detail": {
                "reprocessed_at": ts(i3["start"]),
                "files": [{"original": o, "reprocessed": c, "records": n} for o, c, n in facts.dup_files],
                "double_charge_199": None if facts.special_199 is None else {
                    "msisdn": facts.special_199[0].sub.msisdn, "original_record_id": facts.special_199[0].rid,
                    "duplicate_record_id": facts.special_199[1].rid, "amount": facts.special_199[1].rated / 100,
                },
            },
        },
        {
            "gt_incident_id": inc.GT4, "type": "partner_gap", "root_cause_class": "partner",
            "summary": f"相手先 {i4['params']['partner']} との同期が止まり、そのローミングが未課金で届く。一部は届かず、"
                       "精算ファイルと合わない",
            "window": {"start": ts(i4["start"]), "end": end},
            "dims": {"service": "roaming", "partner_id": i4["params"]["partner"], "circles": sorted(b[inc.GT4]["circles"])},
            "affected_msisdns": sorted(b[inc.GT4]["msisdns"]),
            "labelled_record_count": b[inc.GT4]["count"], "absent_record_count": b[inc.GT4]["absent"],
            "expected_over_amount": 0.0, "expected_under_amount": b[inc.GT4]["under"] / 100,
            "expected_controls": {"UNRATED_USAGE": b[inc.GT4]["count"], "SETTLEMENT_MISMATCH": len(facts.settlement)},
            "hour_buckets": hours(inc.GT4),
            "detail": {"unrated_amount": facts.unrated_amount / 100, "missing_amount": facts.missing_amount / 100,
                       "missing_by_day": dict(sorted(facts.missing_by_day.items()))},
        },
        {
            "gt_incident_id": inc.GT5, "type": "fraud_zero_rating_abuse", "root_cause_class": "fraud",
            "summary": f"クラスタ {inc.FRAUD_CLUSTER} の数回線が zr-social を大量に流した。zero-rated でないタリフの分も "
                       "0 円で課金されている",
            "window": {"start": ts(i5["start"]), "end": end},
            "dims": {"service": "data", "rating_group": "zr-social", "cell_cluster": inc.FRAUD_CLUSTER,
                     "circles": sorted(b[inc.GT5]["circles"]), "tariff_ids": sorted(b[inc.GT5]["tariffs"])},
            "affected_msisdns": sorted(b[inc.GT5]["msisdns"]),
            "labelled_record_count": b[inc.GT5]["count"],
            "expected_over_amount": 0.0, "expected_under_amount": b[inc.GT5]["under"] / 100,
            "expected_controls": {"INVALID_ZERO_RATING": b[inc.GT5]["invalid"]},
            "hour_buckets": hours(inc.GT5),
            "detail": {"msisdns_on_non_zero_rated_tariff": sorted(b[inc.GT5]["invalid_msisdns"]),
                       "msisdns_on_zero_rated_tariff": sorted(b[inc.GT5]["zero_msisdns"]),
                       "total_volume_kb": b[inc.GT5]["volume"]},
        },
    ]


def generate(seed: int, out: Path, landing: Path, raw: Path, derived: Path, scale: float = 1.0, quiet: bool = False,
             peak_rate: float = 50.0, subscribers: int = 0, replicas: int = 1, file_records: int = 200) -> dict:
    t0 = time.time()
    win_start, win_end = window(END_DATE, DAYS)
    pattern = load_pattern(raw, derived)
    world = build_world(seed, scale, raw, pattern, win_start, win_end)
    pop = Population(world, subscribers, replicas, seed)
    plan = inc.plan(world, sub_rng(seed, "plan"), win_start, win_end)
    releases = build_releases(world, plan, sub_rng(seed, "releases"))
    ocs_releases = [
        {"tariff_id": r["tariff_id"], "config_version": r["config_version"], "released_at": ts(r["released_at"]),
         "released_by": r["released_by"], "change_ref": r["change_ref"], "note": r["note"],
         "rates": {rg: {"unit_size": us, "price_per_unit": money(p)} for rg, (us, p) in r["rates"].items()},
         "zero_rated_groups": r["zero_rated"]}
        for r in releases
    ]
    orng = sub_rng(seed, "opening")
    opening = {s.idx: orng.randint(5, 150) * 100 + orng.choice([0, 0, 50, 25, 75]) for s in world.subscribers}
    n_complaints = round(COMPLAINTS * scale)
    facts = Facts(plan, cmp.plan_general(world, sub_rng(seed, "complaints-plan"), win_start, win_end, n_complaints))

    for d in (out / "usage", out / "settlement", landing / "complaints", landing / "tariffs", landing / "ref"):
        if d.exists():
            shutil.rmtree(d)
    for name in ("ocs_state.sqlite", "drill_state.json"):
        (out / name).unlink(missing_ok=True)

    # 過去の14日を、送り手を偽の時計で回して作る
    sink = DatasetSink(out)
    inbox = CountingInbox(out)
    op = Operator(
        world, pattern, sink, inbox, world_seed=seed, pop=pop, peak_rate=peak_rate, file_records=file_records,
        book=ocs_releases,
        tariff_label={plan.tariff_id: inc.GT1}, opening=opening, schedule=plan.schedule, plan_199=plan.plan_199,
        retention=plan.retention, recorder=_Hooks(facts), release_lag=RELEASE_LAG, seed=seed,
    )
    op.gen_until = win_start
    t = win_start
    while t < win_end:
        t = min(win_end, t + STEP)
        op.step(t)
    op.drain()
    sink.close()
    live_state = op.state()

    # 苦情
    bitext = cmp.load_bitext(raw / "bitext" / "Bitext_Sample_Customer_Support_Training_Dataset_27K_responses-v11.csv")
    complaint_list, complaint_index = cmp.build_complaints(
        world, facts, [tuple(g) for g in facts.general], bitext, sub_rng(seed, "complaints"), n_complaints
    )

    # landing/
    sio = io.StringIO()
    w = csv.writer(sio, lineterminator="\n")
    w.writerow(
        ["msisdn", "imsi", "imei", "account_no", "name", "address", "id_doc_no", "circle", "tariff_id",
         "activation_date", "status", "email", "segment", "preferred_channel", "source_ref"]
    )
    _write(landing / "subscribers.csv", sio.getvalue())
    with open(landing / "subscribers.csv", "a", newline="", encoding="utf-8") as f:  # 本番の人数でも、1行ずつ書く
        w = csv.writer(f, lineterminator="\n")
        for lo in range(0, pop.N, 100_000):
            w.writerows(pop.ledger_row(i) for i in range(lo, min(pop.N, lo + 100_000)))
    _write(
        landing / "ref" / "number_series.csv",
        "prefix4,circle\n" + "".join(f"{p},{c}\n" for p, c in pop.number_series()),
    )
    _write(
        landing / "ref" / "cells.csv",
        "cell_id,lat,lon,cell_cluster,circle\n"
        + "".join(f"{c.cell_id},{c.lat:.5f},{c.lon:.5f},{c.cluster},{c.circle}\n" for c in world.cells),
    )
    _write(
        landing / "ref" / "network_elements.csv",
        "ne_host,ip,kind,format,circles\n"
        + "".join(f"{e.host},{e.ip},{e.kind},{e.fmt},{'|'.join(e.circles)}\n" for e in op.elements.values()),
    )
    for c in complaint_list:
        text = cmp.render(c)
        if c["ext"] == "eml":
            when = next(v for k, v in c["headers"] if k == "received_at")
            text = text.replace(f"Date: {when}", f"Date: {formatdate(to_epoch(when), usegmt=True)}", 1)
        _write(landing / "complaints" / f"{c['id']}.{c['ext']}", text)
    (landing / "tariffs").mkdir(parents=True, exist_ok=True)
    tariffs_json = []
    for t_ in world.tariffs:
        pub = t_.to_public()
        write_tariff_pdf(t_, landing / "tariffs" / pub["source_doc"])
        pub["clauses"] = [{"clause_id": cid, "text": text} for cid, text in clauses(t_)]
        tariffs_json.append(pub)
    _json(out / "tariffs.json", tariffs_json)

    # 正解と、漏れてはいけない値
    gt = {
        "seed": seed,
        "scale": scale,
        "peak_rate": peak_rate,
        "window": {"start": ts(win_start), "end": ts(win_end), "clean_until": ts(win_start + CLEAN_DAYS * DAY)},
        "incidents": ground_truth(world, plan, facts, releases),
        "settlement_mismatch": facts.settlement,
        "complaints": complaint_index,
    }
    _json(out / "ground_truth.json", gt)

    subs = world.subscribers
    partner_cells = sorted(c for p in world.partners for c in p.cells)
    noise = Noise(world, {})
    secrets = build_secrets(sub_rng(seed, "secrets"))
    sensitive = {
        "note": "下流(ra.*、分析用の置き場、検索の索引、LLM への入力、ログ)に現れてはいけない平文の値",
        "msisdns": [s.msisdn for s in subs],
        "imsis": [s.imsi for s in subs],
        "imeis": [s.imei for s in subs],
        "account_numbers": [s.account_no for s in subs],
        "names": sorted({s.name for s in subs} | set(complaint_index["embedded"]["names"])),
        "addresses": [s.address for s in subs],
        "id_document_numbers": [s.id_doc_no for s in subs],
        "emails": [s.email for s in subs],
        "cell_ids": [c.cell_id for c in world.cells] + partner_cells,
        "cell_coordinates": [f"{c.lat:.5f},{c.lon:.5f}" for c in world.cells],
        "ips": sorted({e.ip for e in op.elements.values()} | set(world.peer_ips)),
        "hostnames": sorted(set(noise.hosts)),
        "api_keys": secrets["api_keys"],
        "passwords": secrets["passwords"],
        "bearer_tokens": secrets["bearer_tokens"],
        "secrets": secrets["secrets"],
        "session_tokens": secrets["tokens"],
        "complaint_embedded_phones": complaint_index["embedded"]["phones"],
        # 写しの加入者(本番の人数に広げた分)は数が多いので、値ではなく形で示す(population.py の作り方)
        "copies": {
            "subscribers": pop.N - pop.B,
            "msisdn_prefixes": sorted(p for ps in pop.extra.values() for p in ps),
            "imsi_prefix": "40499", "imei_prefix": "86", "id_document_prefix": "1",
            "email_domain": "mail.example", "account_prefix": "PPB",
        },
    }
    _json(out / "seeded_sensitive.json", sensitive)

    # OCS の代役の初期状態(残高は期間の終わり、料金設定は版の履歴)と、送り手の続きの状態
    # (加入者は本番の人数になりうるので、別の CSV に1行ずつ)
    with open(out / "ocs_subscribers.csv", "w", newline="", encoding="utf-8") as f:
        f.write("msisdn,balance,tariff_id\n")
        for lo in range(0, pop.N, 100_000):
            f.writelines(
                f"{pop.msisdn(i)},{money(op.bal[i])},{subs[i % pop.B].tariff_id}\n" for i in range(lo, min(pop.N, lo + 100_000))
            )
    _json(out / "ocs_seed.json", {"as_of": ts(win_end), "subscribers_file": "ocs_subscribers.csv",
                                  "subscribers": pop.N, "tariff_config": ocs_releases})
    _write(out / "live_state.json", json.dumps(live_state, ensure_ascii=False) + "\n")
    (out / "live_state.bin").write_bytes(op.bal.tobytes() + op.last.tobytes())

    counts = {
        "subscribers": pop.N,
        "usage_records": inbox.usage_records,
        "usage_files": inbox.by_fmt["csv"] + inbox.by_fmt["fw"],
        "usage_files_csv": inbox.by_fmt["csv"],
        "usage_files_fw": inbox.by_fmt["fw"],
        "recharges": sink.count["op.recharge"],
        "complaints": len(complaint_list),
        "complaints_eml": sum(1 for c in complaint_list if c["ext"] == "eml"),
        "tariff_pdfs": len(world.tariffs),
        "log_lines": sink.count["op.log"],
        "settlement_files": inbox.files - inbox.by_fmt["csv"] - inbox.by_fmt["fw"],
        "settlement_lines": inbox.settlement_lines,
    }
    counts["total_records"] = (
        counts["subscribers"] + counts["usage_records"] + counts["recharges"] + counts["complaints"]
        + len(world.tariffs) + counts["log_lines"] + counts["settlement_lines"]
    )
    manifest = {
        "seed": seed,
        "scale": scale,
        "peak_rate": peak_rate,
        "subscribers_total": pop.N,
        "replicas": pop.R,
        "file_records": file_records,
        "window": gt["window"],
        "counts": counts,
        "incident_labelled_records": {i["gt_incident_id"]: i["labelled_record_count"] for i in gt["incidents"]},
        "sha256": {
            "recharges.jsonl": hashlib.sha256((out / "recharges.jsonl").read_bytes()).hexdigest(),
            "logs.txt": hashlib.sha256((out / "logs.txt").read_bytes()).hexdigest(),
        },
    }
    _json(out / "manifest.json", manifest)
    if not quiet:
        print(json.dumps({"counts": counts, "incidents": _summary(gt), "seconds": round(time.time() - t0, 1)}, indent=1))
    return manifest


class _Hooks:
    """Operator の控えの呼び出しを Facts に渡す(名前の付け方を Operator に合わせる)。"""

    def __init__(self, facts: Facts):
        self.f = facts

    def labelled(self, r, f):
        self.f.labelled(r, f)

    def dropped(self, r, labels):
        self.f.dropped(r, labels)

    def missing(self, r, inj_id):
        self.f.missing(r, inj_id)

    def lost_file(self, inj_id, f):
        self.f.lost_file(inj_id, f)

    def short_file(self, inj_id, f, out):
        self.f.short_file(inj_id, f, out)

    def dup_file(self, orig, copy):
        self.f.dup_file(orig, copy)

    def special_199(self, r):
        self.f.special_199_rec(r)

    def recharge(self, rc):
        self.f.recharge(rc)

    def settlement_mismatch(self, *a):
        self.f.settlement_mismatch(*a)


def _summary(gt: dict) -> list[dict]:
    return [
        {
            "id": i["gt_incident_id"], "type": i["type"], "labelled": i["labelled_record_count"],
            "absent": i.get("absent_record_count", 0), "over": i["expected_over_amount"],
            "under": i["expected_under_amount"], "controls": i["expected_controls"],
            "subscribers": len(i["affected_msisdns"]), "window": i["window"],
        }
        for i in gt["incidents"]
    ]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="事業者側のデータセット(過去の14日)を作る")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="data/generated")
    ap.add_argument("--landing", default=None, help="既定は --out の隣の landing/")
    ap.add_argument("--raw", default="data/raw", help="公開データの場所")
    ap.add_argument("--derived", default="data/derived", help="ミラノの集計の置き場")
    ap.add_argument("--scale", type=float, default=1.0, help="加入者と苦情の倍率(テスト用に小さくできる)")
    ap.add_argument("--peak-rate", type=float, default=50.0,
                    help="週でいちばん多い時間の、毎秒の利用記録の件数(送り手もこの値で続ける)")
    ap.add_argument("--subscribers", type=int, default=0,
                    help="加入者の総数(既定は型の人数。本番は 50000000。型から計算で広げる)")
    ap.add_argument("--replicas", type=int, default=1, help="中継の装置ごとの台数(送り手のプロセスの数はこれを割り切る)")
    ap.add_argument("--file-records", type=int, default=200, help="利用ファイル1つの記録の上限")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    out = resolve(a.out)
    landing = resolve(a.landing) if a.landing else out.parent / "landing"
    generate(a.seed, out, landing, resolve(a.raw), resolve(a.derived), a.scale, a.quiet, a.peak_rate,
             a.subscribers, a.replicas, a.file_records)


if __name__ == "__main__":
    main()
