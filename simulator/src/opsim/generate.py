"""データセット(過去の14日)を作る。

    uv run python -m opsim.generate --seed 7 --out data/generated [--peak-rate 50] [--subscribers 50000000 --replicas 4]

過去の14日は、送り手(Rust の `opsim-engine`、`simulator/engine/`)を偽の時計で14日ぶん回して作る。いま動いている
送り手と同じ仕組み、同じ量(週でいちばん多い時間の毎秒の件数 `--peak-rate`)、同じ1日の波なので、過去と「いま」が
1本の流れになる。5つのインシデントは、決まった時刻に起きる(`incidents.plan`)。

ここ(Python)が受け持つのは、1回だけ作るもの: 世界(加入者の型、セル、装置、相手先、タリフ)とインシデントの段取りを
`world.json` に書き、送り手に過去を作らせ、送り手が書いた控え(`.work/facts.*.jsonl`)から正解の表と苦情を作る。
タリフの PDF、苦情、漏れてはいけない値の一覧もここで書く。
加入者の台帳、番号帯と装置の参照表、OCS の残高、送り手の続きの状態(`live_state.*`)は送り手が書く。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import shutil
import subprocess
import time
from email.utils import formatdate
from pathlib import Path
from types import SimpleNamespace

from . import complaints as cmp
from . import incidents as inc
from .common import CLEAN_DAYS, DAY, DAYS, END_DATE, money, resolve, sub_rng, to_epoch, to_paise, ts, window
from .logs import build_releases, build_secrets
from .pattern import SERIES, load_pattern
from .tariffdoc import clauses, write_tariff_pdf
from .world import DOMAIN, FIRST_NAMES, LAST_NAMES, STREETS, World, build_world

COMPLAINTS = 5_000  # 苦情の数(倍率 1 のとき)
LEDGER = ["msisdn", "imsi", "imei", "account_no", "name", "address", "id_doc_no", "circle", "tariff_id",
          "activation_date", "status", "email", "segment", "preferred_channel", "src_ref"]


_built: Path | None = None


def engine_path() -> Path:
    """送り手のプログラム。OPSIM_ENGINE で変えられる(イメージの中など)。無ければ simulator/engine を release で組み立てて
    から使う(済んでいればすぐ終わる。ソースを変えたあとに古いものを使う事故も防ぐ)。組み立ては1つのプロセスで1回。"""
    global _built
    p = os.environ.get("OPSIM_ENGINE")
    if p:
        return Path(p)
    if _built is None:
        manifest = resolve("simulator/engine/Cargo.toml")
        try:
            r = subprocess.run(["cargo", "build", "--release", "--quiet", "--manifest-path", str(manifest)],
                               capture_output=True, text=True, check=False)
        except FileNotFoundError:
            raise SystemExit("送り手を組み立てる cargo が無い(Rust を入れるか、OPSIM_ENGINE で組み立て済みのものを指す)") from None
        if r.returncode != 0:
            raise SystemExit(f"送り手を組み立てられない:\n{r.stderr[-4000:]}")
        _built = resolve("simulator/engine/target/release/opsim-engine")
    return _built


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _json(path: Path, obj) -> None:
    _write(path, json.dumps(obj, ensure_ascii=False, indent=1) + "\n")


# ---------------------------------------------------------------- 送り手に渡す世界


def world_json(world: World, pattern, plan: inc.Plan, ocs_releases: list[dict], opening: dict[int, int], secrets: dict,
               watch: list[int], *, peak_rate: float, subscribers: int, replicas: int, file_records: int,
               complaint_kit: dict | None = None) -> dict:
    shape = {}
    for cl, area in world.cluster_area.items():
        shape[cl] = {}
        for kind in SERIES:
            series = pattern.series(area, kind)
            mean = sum(series) / len(series) or 1.0
            shape[cl][kind] = [x / mean for x in series]
    return {
        "seed": world.seed, "win_start": plan.win_start, "win_end": plan.win_end, "peak_rate": peak_rate,
        "subscribers_total": subscribers, "replicas": replicas, "file_records": file_records,
        "types": [{
            "idx": s.idx, "msisdn": s.msisdn, "imsi": s.imsi, "imei": s.imei, "account_no": s.account_no, "name": s.name,
            "address": s.address, "id_doc_no": s.id_doc_no, "circle": s.circle, "tariff_id": s.tariff_id,
            "activation_date": s.activation_date, "status": s.status, "email": s.email, "segment": s.segment,
            "preferred_channel": s.preferred_channel, "src_ref": s.src_ref, "home_cluster": s.home_cluster,
            "cells": s.cells, "activity": s.activity, "mix": list(s.mix), "roam_p": s.roam_p, "monthly": s.monthly,
        } for s in world.subscribers],
        "circles": [{"code": c.code, "city": c.city, "prefixes": c.prefixes} for c in world.circles],
        "elements": [{"host": e.host, "ip": e.ip, "kind": e.kind, "fmt": e.fmt, "circles": e.circles, "code": e.code,
                      "rotation_s": e.rotation_s} for e in world.elements],
        "partners": [{"partner_id": p.partner_id, "cells": p.cells, "weight": p.weight} for p in world.partners],
        "tariffs": [{"tariff_id": t.tariff_id, "rates": {rg: list(v) for rg, v in t.rates.items()}, "zero_rated": t.zero_rated}
                    for t in world.tariffs],
        "releases": ocs_releases,
        "cluster_cells": world.cluster_cells,
        "shape": shape,
        "cells": [c.cell_id for c in world.cells],
        "peer_ips": world.peer_ips,
        "extra_hosts": [f"sftp-01.del.{DOMAIN}", f"kyc-db-02.mum.{DOMAIN}", f"bill-arch-01.blr.{DOMAIN}"],
        "secrets": secrets,
        "names": {"first": list(FIRST_NAMES), "last": list(LAST_NAMES), "streets": list(STREETS)},
        "plan": {"schedule": plan.schedule, "retention": plan.retention, "plan_199": plan.plan_199,
                 "tariff_label": {plan.tariff_id: inc.GT1}},
        "opening": [opening[s.idx] for s in world.subscribers],
        "watch": sorted(set(watch)),
        "cell_variants": cell_variants(world, subscribers),
        "complaint_kit": complaint_kit or {},
    }


SUBS_PER_CELL = 1250
BITEXT = "Bitext_Sample_Customer_Support_Training_Dataset_27K_responses-v11.csv"


def cell_variants(world: World, subscribers: int) -> int:
    """セル1つあたりの写しの数。本番の人数では、セル1つあたり約 1,250 人になるよう、国内のセルを増やす(最大 100 倍)。
    写しの名前は元の名前 + 2桁(01〜)。送り手(cell_var)と参照表(cells.csv)が同じ決まりで作る。"""
    n = subscribers or len(world.subscribers)
    return max(1, min(100, round(n / (len(world.cells) * SUBS_PER_CELL))))


def people(world_file: Path, idxs: list[int]) -> dict[int, SimpleNamespace]:
    """加入者の台帳の行(写しの氏名なども送り手が作る。作り方は1か所)。"""
    if not idxs:
        return {}
    r = subprocess.run([str(engine_path()), "people", "--world", str(world_file)], input="\n".join(map(str, idxs)) + "\n",
                       capture_output=True, text=True, check=True)
    out = {}
    for idx, row in zip(idxs, csv.reader(r.stdout.splitlines())):
        out[idx] = SimpleNamespace(idx=idx, **dict(zip(LEDGER, row)))
    return out


# ---------------------------------------------------------------- 送り手の控え → 正解と苦情の材料


def _rec(d: dict) -> SimpleNamespace:
    return SimpleNamespace(
        sub=SimpleNamespace(idx=d["idx"], msisdn=d["msisdn"], circle=d["circle"]), start=d["start"], qty=d["qty"],
        rated=d["rated"], expected=d["expected"], rid=d["rid"], tariff=d["tariff"], service=d["service"], rg=d["rg"], gt=d["gt"],
    )


class Facts:
    """送り手が過去を作りながら書いた控え(`.work/facts.*.jsonl`)を読み、正解の表と苦情の材料にする。"""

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
        self.unrated: dict[int, SimpleNamespace] = {}  # 4 の苦情の材料
        self.dup_first: dict[int, tuple] = {}  # 3 の苦情の材料: 加入者 → 最初の (元, 写し)
        self.dup_files: list[tuple[str, str, int]] = []
        self.special_199: tuple | None = None
        self.dropped_records: list[dict] = []
        self.lost: list[dict] = []
        self.short: list[dict] = []
        self.unrated_amount = 0
        self.missing_amount = 0
        self.missing_by_day: dict[str, int] = {}
        self.settlement: list[dict] = []
        self.bad_lines: list[dict] = []
        self.general = [[sub, when, None] for sub, when in general]
        self.general_by_sub: dict[int, list] = {}
        for g in self.general:
            self.general_by_sub.setdefault(g[0].idx, []).append(g)

    def _hit(self, gid: str, r) -> dict:
        b = self.by[gid]
        b["first"] = min(b.get("first", r.start), r.start)
        b["msisdns"].add(r.sub.msisdn)
        b["circles"].add(r.sub.circle)
        b["hours"].add(r.start // 3600)
        return b

    def read(self, path: Path, world: World) -> None:
        with open(path, encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                getattr(self, "_" + d["f"])(d, world)

    def _labelled(self, d: dict, world: World) -> None:
        r = _rec(d["r"])
        if r.gt not in self.by:
            return
        b = self._hit(r.gt, r)
        b["count"] += 1
        b["tariffs"].add(r.tariff)
        b["services"].add(r.service)
        if r.gt == inc.GT1:
            b["over"] += r.rated - r.expected
            b.setdefault("over_by", {})[r.sub.msisdn] = b.get("over_by", {}).get(r.sub.msisdn, 0) + r.rated - r.expected
            lst = self.recs1.setdefault(r.sub.idx, [])
            if len(lst) < 3:
                lst.append(r)
        elif r.gt == inc.GT3:
            b["over"] += r.rated or 0
            b.setdefault("over_by", {})[r.sub.msisdn] = b.get("over_by", {}).get(r.sub.msisdn, 0) + (r.rated or 0)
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

    def _dropped(self, d: dict, world: World) -> None:
        if inc.GT2 not in d["labels"]:
            return
        r = _rec(d["r"])
        b = self._hit(inc.GT2, r)
        b["absent"] += 1
        b["under"] += r.expected
        self.dropped_records.append({
            "record_id": r.rid, "msisdn": r.sub.msisdn, "start_time": ts(r.start), "quantity": r.qty,
            "rating_group": r.rg, "tariff_id": r.tariff, "circle": r.sub.circle, "expected_amount": r.expected / 100,
        })

    def _missing(self, d: dict, world: World) -> None:
        if d["inj"] != inc.GT4:
            return
        r = SimpleNamespace(sub=SimpleNamespace(idx=d["idx"], msisdn=d["msisdn"], circle=d["circle"]), start=d["start"])
        b = self._hit(inc.GT4, r)
        b["absent"] += 1
        b["under"] += d["expected"]
        self.missing_amount += d["expected"]
        day = ts(d["start"])[:10]
        self.missing_by_day[day] = self.missing_by_day.get(day, 0) + 1

    def _lost_file(self, d: dict, world: World) -> None:
        if d["inj"] == inc.GT2:
            self.lost.append({"file": d["file"], "seq": d["seq"], "records": d["records"]})

    def _bad_line(self, d: dict, world: World) -> None:
        b = dict(d["d"])
        b["rated"] = None if b["rated"] is None else b["rated"] / 100
        self.bad_lines.append(b)

    def _short_file(self, d: dict, world: World) -> None:
        if d["inj"] == inc.GT2:
            self.short.append({"file": d["file"], "seq": d["seq"], "declared": d["declared"], "present": d["present"]})

    def _dup_file(self, d: dict, world: World) -> None:
        self.dup_files.append((d["orig"], d["copy"], d["records"]))

    def _dup_pair(self, d: dict, world: World) -> None:
        o, c = _rec(d["o"]), _rec(d["c"])
        self.dup_first.setdefault(c.sub.idx, (o, c))
        if d["special"]:
            self.special_199 = (o, c)

    def _recharge(self, d: dict, world: World) -> None:
        rc = SimpleNamespace(sub=world.subscribers[d["idx"]], time=d["time"], channel=d["channel"], amount=d["amount"],
                             before=d["before"], after=d["after"], rid=d["rid"])
        for g in self.general_by_sub.get(d["idx"], ()):
            if rc.time <= g[1] and (g[2] is None or rc.time >= g[2].time):
                g[2] = rc

    def _settlement_mismatch(self, d: dict, world: World) -> None:
        d = {k: v for k, v in d.items() if k != "f"}
        d["partner_amount"] /= 100
        d["our_amount"] /= 100
        self.settlement.append(d)

    def attach_people(self, world_file: Path) -> None:
        """苦情に使う加入者に、台帳の行(氏名、メールなど)を付ける。"""
        recs = [r for lst in self.recs1.values() for r in lst] + list(self.unrated.values())
        recs += [x for p in self.dup_first.values() for x in p] + (list(self.special_199) if self.special_199 else [])
        who = people(world_file, sorted({r.sub.idx for r in recs}))
        for r in recs:
            r.sub = who[r.sub.idx]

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
            # 加入者ごとの取りすぎの額(評価が、請求の説明の額を照らす)
            "over_by_msisdn": {m: v / 100 for m, v in sorted(b[inc.GT1].get("over_by", {}).items())},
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
            # 加入者ごとの取りすぎの額(評価が、請求の説明の額を照らす)
            "over_by_msisdn": {m: v / 100 for m, v in sorted(b[inc.GT3].get("over_by", {}).items())},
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


class Setup:
    """種と設定から決まるもの(世界、段取り、版の履歴、苦情を出す人)。どの段でも同じものを作り直す。"""

    def __init__(self, seed: int, raw: Path, derived: Path, scale: float):
        self.seed, self.scale, self.raw = seed, scale, raw
        self.win_start, self.win_end = window(END_DATE, DAYS)
        self.pattern = load_pattern(raw, derived)
        self.world = build_world(seed, scale, raw, self.pattern, self.win_start, self.win_end)
        self.plan = inc.plan(self.world, sub_rng(seed, "plan"), self.win_start, self.win_end)
        self.releases = build_releases(self.world, self.plan, sub_rng(seed, "releases"))
        self.ocs_releases = [
            {"tariff_id": r["tariff_id"], "config_version": r["config_version"], "released_at": ts(r["released_at"]),
             "released_by": r["released_by"], "change_ref": r["change_ref"], "note": r["note"],
             "rates": {rg: {"unit_size": us, "price_per_unit": money(p)} for rg, (us, p) in r["rates"].items()},
             "zero_rated_groups": r["zero_rated"]}
            for r in self.releases
        ]
        orng = sub_rng(seed, "opening")
        self.opening = {s.idx: orng.randint(5, 150) * 100 + orng.choice([0, 0, 50, 25, 75]) for s in self.world.subscribers}
        self.n_complaints = round(COMPLAINTS * scale)
        self.general = cmp.plan_general(self.world, sub_rng(seed, "complaints-plan"), self.win_start, self.win_end,
                                        self.n_complaints)
        self.secrets = build_secrets(sub_rng(seed, "secrets"))


def _empty(d: Path) -> None:
    """中身だけを消す。ディレクトリそのものは残す: 受け取る側のコンテナはディレクトリを入れ物ごと渡されている
    (compose の landing/ref など)ので、消して作り直すと、新しく書いたものがコンテナから見えなくなる。"""
    if not d.is_dir():
        return
    for child in d.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def prepare(su: Setup, out: Path, landing: Path, *, peak_rate: float, subscribers: int, replicas: int,
            file_records: int) -> None:
    """1. 世界(world.json)と、受け取る側が先に要るもの: 加入者の台帳、参照表、タリフの文書。"""
    for d in (out / "usage", out / "settlement", out / ".work", landing / "complaints", landing / "tariffs", landing / "ref"):
        _empty(d)
    for name in ("ocs_state.sqlite", "drill_state.json"):
        (out / name).unlink(missing_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    world = su.world
    bitext = cmp.load_bitext(su.raw / "bitext" / BITEXT)
    _write(out / "world.json", json.dumps(world_json(
        world, su.pattern, su.plan, su.ocs_releases, su.opening, su.secrets, [s.idx for s, _ in su.general],
        peak_rate=peak_rate, subscribers=subscribers, replicas=replicas, file_records=file_records,
        complaint_kit=cmp.kit(world, bitext, sub_rng(su.seed, "complaint-kit")),
    ), ensure_ascii=False))
    subprocess.run([str(engine_path()), "reference", "--world", str(out / "world.json"), "--landing", str(landing)],
                   check=True, capture_output=True)
    m = cell_variants(world, subscribers)
    rng = random.Random(f"{world.seed}-cell-variants")
    rows = []
    for c in world.cells:
        rows.append(f"{c.cell_id},{c.lat:.5f},{c.lon:.5f},{c.cluster},{c.circle}\n")
        for j in range(1, m):   # 同じ場所の周りに建てた別のセル
            rows.append(f"{c.cell_id}{j:02d},{c.lat + rng.uniform(-0.01, 0.01):.5f},{c.lon + rng.uniform(-0.01, 0.01):.5f},"
                        f"{c.cluster},{c.circle}\n")
    _write(landing / "ref" / "cells.csv", "cell_id,lat,lon,cell_cluster,circle\n" + "".join(rows))
    (landing / "tariffs").mkdir(parents=True, exist_ok=True)
    tariffs_json = []
    for t_ in world.tariffs:
        pub = t_.to_public()
        write_tariff_pdf(t_, landing / "tariffs" / pub["source_doc"])
        pub["clauses"] = [{"clause_id": cid, "text": text} for cid, text in clauses(t_)]
        tariffs_json.append(pub)
    _json(out / "tariffs.json", tariffs_json)


def history(out: Path, shards: int | None = None, deliver: dict | None = None) -> dict:
    """2. 過去の記録を、送り手に偽の時計で作らせる。deliver を渡すと、手元に残さず受け取る側に直接届ける
    (送り手の --inbox、--kafka、--max-backlog、--inbox-key、--known-hosts)。渡さなければ --out にデータセットとして書く。"""
    cmd = [str(engine_path()), "history", "--world", str(out / "world.json"), "--out", str(out)]
    if shards:
        cmd += ["--shards", str(shards)]
    for k, v in (deliver or {}).items():
        if v is not None:
            cmd += [f"--{k}", str(v)]
    r = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise SystemExit(f"送り手が過去を作れなかった:\n{r.stderr[-4000:]}")
    made = json.loads(r.stdout.strip().splitlines()[-1])
    made["delivered"] = {k: v for k, v in (deliver or {}).items() if k in ("inbox", "kafka") and v} or None
    _json(out / ".work" / "made.json", made)
    return made


def finish(su: Setup, out: Path, landing: Path, *, quiet: bool = True) -> dict:
    """3. 送り手の控えから、苦情、正解の表、漏れてはいけない値、OCS の初期状態、manifest を書く。"""
    world, plan = su.world, su.plan
    wj = json.loads((out / "world.json").read_text(encoding="utf-8"))
    peak_rate, file_records = wj["peak_rate"], wj["file_records"]
    made = json.loads((out / ".work" / "made.json").read_text(encoding="utf-8"))
    facts = Facts(plan, su.general)
    for p in sorted((out / ".work").glob("facts.*.jsonl")):
        facts.read(p, world)
    facts.attach_people(out / "world.json")
    # 苦情
    bitext = cmp.load_bitext(su.raw / "bitext" / BITEXT)
    complaint_list, complaint_index = cmp.build_complaints(
        world, facts, [tuple(g) for g in facts.general], bitext, sub_rng(su.seed, "complaints"), su.n_complaints
    )

    (landing / "complaints").mkdir(parents=True, exist_ok=True)
    for c in complaint_list:
        text = cmp.render(c)
        if c["ext"] == "eml":
            when = next(v for k, v in c["headers"] if k == "received_at")
            text = text.replace(f"Date: {when}", f"Date: {formatdate(to_epoch(when), usegmt=True)}", 1)
        _write(landing / "complaints" / f"{c['id']}.{c['ext']}", text)
    # 正解と、漏れてはいけない値
    gt = {
        "seed": su.seed,
        "scale": su.scale,
        "peak_rate": peak_rate,
        "window": {"start": ts(su.win_start), "end": ts(su.win_end), "clean_until": ts(su.win_start + CLEAN_DAYS * DAY)},
        "incidents": ground_truth(world, plan, facts, su.releases),
        "settlement_mismatch": facts.settlement,
        # 送り手が壊した行(受ける側は取り込みで退ける)。課金はされているので、番号の読めない行は、その人の残高の
        # 通し計算(BALANCE_CONTINUITY)に説明のつかない差を残す。どの検査の結果になるかは、評価の側がこれから導く
        "bad_lines": sorted(facts.bad_lines, key=lambda b: (b["file"], b["line"])),
        "complaints": complaint_index,
    }
    _json(out / "ground_truth.json", gt)

    subs = world.subscribers
    partner_cells = sorted(c for p in world.partners for c in p.cells)
    with open(landing / "ref" / "network_elements.csv", newline="", encoding="utf-8") as f:
        elements = list(csv.DictReader(f))
    with open(landing / "ref" / "number_series.csv", newline="", encoding="utf-8") as f:
        prefixes = {row["prefix4"] for row in csv.DictReader(f)}
    base_prefixes = {p for c in world.circles for p in c.prefixes}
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
        "ips": sorted({e["ip"] for e in elements} | set(world.peer_ips)),
        "hostnames": sorted({e["ne_host"] for e in elements} | {f"sftp-01.del.{DOMAIN}", f"kyc-db-02.mum.{DOMAIN}",
                                                                f"bill-arch-01.blr.{DOMAIN}"}),
        "api_keys": su.secrets["api_keys"],
        "passwords": su.secrets["passwords"],
        "bearer_tokens": su.secrets["bearer_tokens"],
        "secrets": su.secrets["secrets"],
        "session_tokens": su.secrets["tokens"],
        "complaint_embedded_phones": complaint_index["embedded"]["phones"],
        # 写しの加入者(本番の人数に広げた分)は数が多いので、値ではなく形で示す(simulator/engine/src/world.rs)
        "copies": {
            "subscribers": made["subscribers"] - len(subs),
            "msisdn_prefixes": sorted(prefixes - base_prefixes),
            "imsi_prefix": "40499", "imei_prefix": "86", "id_document_prefix": "1",
            "email_domain": "mail.example", "account_prefix": "PPB",
        },
    }
    _json(out / "seeded_sensitive.json", sensitive)

    # OCS の代役の初期状態: 料金設定は版の履歴、残高は送り手が書いた ocs_subscribers.csv(期間の終わり)
    _json(out / "ocs_seed.json", {"as_of": ts(su.win_end), "subscribers_file": "ocs_subscribers.csv",
                                  "subscribers": made["subscribers"], "tariff_config": su.ocs_releases})

    counts = {
        "subscribers": made["subscribers"],
        "usage_records": made["usage_records"],
        "usage_files": made["usage_files"],
        "usage_files_csv": made["usage_files_csv"],
        "usage_files_fw": made["usage_files_fw"],
        "usage_bad_lines": made["usage_bad_lines"],   # usage_records のうち、壊れた行(受ける側は退ける)
        "recharges": made["recharges"],
        "complaints": len(complaint_list),
        "complaints_eml": sum(1 for c in complaint_list if c["ext"] == "eml"),
        "tariff_pdfs": len(world.tariffs),
        "log_lines": made["log_lines"],
        "settlement_files": made["settlement_files"],
        "settlement_lines": made["settlement_lines"],
    }
    counts["total_records"] = (
        counts["subscribers"] + counts["usage_records"] + counts["recharges"] + counts["complaints"]
        + len(world.tariffs) + counts["log_lines"] + counts["settlement_lines"]
    )
    manifest = {
        "seed": su.seed,
        "scale": su.scale,
        "peak_rate": peak_rate,
        "subscribers_total": made["subscribers"],
        "replicas": made["replicas"],
        "file_records": file_records,
        "window": gt["window"],
        "counts": counts,
        "incident_labelled_records": {i["gt_incident_id"]: i["labelled_record_count"] for i in gt["incidents"]},
        "delivered": made["delivered"],
        # 装置の時計のずれ(秒)。ファイルの記録の時刻とログの時刻に乗っている(正解。受ける側には渡さない)
        "clock_skew_s": made["clock_skew_s"],
        "sha256": {name: _sha256(out / name) for name in ("recharges.jsonl", "logs.txt") if (out / name).exists()},
    }
    _json(out / "manifest.json", manifest)
    shutil.rmtree(out / ".work")
    if not quiet:
        print(json.dumps({"counts": counts, "incidents": _summary(gt), "engine_seconds": round(made["seconds"], 1)}, indent=1))
    return manifest


def fresh(su: Setup, out: Path) -> dict:
    """過去を作らずに「いまから」始めるとき(本番の量で、過去を流し切れないとき)に要るもの。prepare の後に流す。
    - OCS の代役の初期状態: 加入者ごとの残高は期間の始まりの残高(送り手が過去なしで始めるときと同じ)。料金設定の版は、
      料金表の文書どおりのものだけ(過去の障害の版を入れると、始めた途端に取りすぎが続く)
    - 過去の終わりの状態(live_state.*)は消す(残っていると、送り手はその続きから始める)
    - world.json に苦情の材料が無ければ足す(古い版で作った世界)"""
    wpath = out / "world.json"
    wj = json.loads(wpath.read_text(encoding="utf-8"))
    if not wj.get("complaint_kit"):
        bitext = cmp.load_bitext(su.raw / "bitext" / BITEXT)
        wj["complaint_kit"] = cmp.kit(su.world, bitext, sub_rng(su.seed, "complaint-kit"))
        _write(wpath, json.dumps(wj, ensure_ascii=False))
    doc = {t["tariff_id"]: ({rg: list(v) for rg, v in t["rates"].items()}, sorted(t["zero_rated"])) for t in wj["tariffs"]}
    def as_doc(r: dict) -> bool:
        rates = {rg: [v["unit_size"], to_paise(v["price_per_unit"])] for rg, v in r["rates"].items()}
        return (rates, sorted(r["zero_rated_groups"])) == doc[r["tariff_id"]]
    config = [r for r in wj["releases"] if as_doc(r)]
    for name in ("live_state.json", "live_state.bin"):
        (out / name).unlink(missing_ok=True)
    subprocess.run([str(engine_path()), "opening", "--world", str(wpath), "--out", str(out)], check=True, capture_output=True)
    n = wj["subscribers_total"] or len(wj["types"])
    seed = {"as_of": ts(int(time.time())), "subscribers_file": "ocs_subscribers.csv", "subscribers": n,
            "tariff_config": config}
    _json(out / "ocs_seed.json", seed)
    return {"subscribers": n, "tariff_versions": len(config), "dropped": len(wj["releases"]) - len(config)}


def generate(seed: int, out: Path, landing: Path, raw: Path, derived: Path, scale: float = 1.0, quiet: bool = False,
             peak_rate: float = 50.0, subscribers: int = 0, replicas: int = 1, file_records: int = 200,
             shards: int | None = None, deliver: dict | None = None) -> dict:
    """3つの段を続けて流す(手元でデータセットを作るとき、試験)。"""
    su = Setup(seed, raw, derived, scale)
    prepare(su, out, landing, peak_rate=peak_rate, subscribers=subscribers, replicas=replicas, file_records=file_records)
    history(out, shards, deliver)
    return finish(su, out, landing, quiet=quiet)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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
    ap.add_argument("--replicas", type=int, default=1, help="中継の装置ごとの台数(過去づくりを並べる数は、これを割り切る)")
    ap.add_argument("--shards", type=int, default=None, help="過去づくりを並べる数(既定は装置の台数)")
    ap.add_argument("--file-records", type=int, default=200, help="利用ファイル1つの記録の上限")
    ap.add_argument("--inbox", default=None, help="受け取る側の置き場(ディレクトリか sftp://…)に直接届ける")
    ap.add_argument("--kafka", default=None, help="チャージとログを、この Kafka に直接流す")
    ap.add_argument("--max-backlog", type=int, default=None, help="置き場に溜まった利用ファイルがこの数を下回るまで待つ")
    ap.add_argument("--inbox-key", default=None)
    ap.add_argument("--known-hosts", default=None)
    ap.add_argument("--phase", choices=["all", "prepare", "history", "finish", "fresh"], default="all",
                    help="prepare(世界、台帳、タリフ)→ history(過去の記録)→ finish(苦情、正解、OCS の初期状態)")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    out = resolve(a.out)
    landing = resolve(a.landing) if a.landing else out.parent / "landing"
    local = lambda x: x and (x if x.startswith("sftp://") else str(resolve(x)))   # ほかのパスと同じく、リポジトリの根から
    deliver = ({"inbox": local(a.inbox), "kafka": a.kafka, "max-backlog": a.max_backlog, "inbox-key": local(a.inbox_key),
                "known-hosts": local(a.known_hosts)} if (a.inbox or a.kafka) else None)
    raw, derived = resolve(a.raw), resolve(a.derived)
    if a.phase == "all":
        generate(a.seed, out, landing, raw, derived, a.scale, a.quiet, a.peak_rate, a.subscribers, a.replicas,
                 a.file_records, a.shards, deliver)
    elif a.phase == "prepare":
        prepare(Setup(a.seed, raw, derived, a.scale), out, landing, peak_rate=a.peak_rate, subscribers=a.subscribers,
                replicas=a.replicas, file_records=a.file_records)
    elif a.phase == "history":
        print(json.dumps(history(out, a.shards, deliver)))
    elif a.phase == "fresh":
        print(json.dumps(fresh(Setup(a.seed, raw, derived, a.scale), out)))
    else:
        finish(Setup(a.seed, raw, derived, a.scale), out, landing, quiet=a.quiet)

if __name__ == "__main__":
    main()
