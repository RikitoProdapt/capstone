"""テストは実物の生成物で確かめる。縮小版(--scale 0.2、山で毎秒 0.3 件)を一時ディレクトリに1回だけ作る。"""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from opsim import formats as fmt
from opsim.common import repo_root, resolve, to_epoch, ts
from opsim.generate import generate

SEED = 7
SCALE = 0.2  # 加入者と苦情の倍率
PEAK = 0.3  # 週でいちばん多い時間の、毎秒の利用記録の件数(縮小版)


def usage_line(line: str, kind: str) -> tuple[str, dict]:
    """1行を読む。壊れた行(途中で切れた、番号が空、量が数でない、時刻の形が違う)は ("BAD", {})。"""
    try:
        k, v = fmt.parse_usage_line(line, kind)
    except ValueError:
        return "BAD", {}
    if k == "RECORD" and (not v["msisdn"] or not v["quantity"].isdigit() or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", v["start_time"])):
        return "BAD", {}
    return k, v


class Dataset:
    """生成物を読み戻したもの。書いたコードの内部の状態は使わない。"""

    def __init__(self, out: Path, landing: Path):
        self.out, self.landing = out, landing
        self.gt = json.loads((out / "ground_truth.json").read_text(encoding="utf-8"))
        self.manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        self.tariffs = {t["tariff_id"]: t for t in json.loads((out / "tariffs.json").read_text(encoding="utf-8"))}
        self.sensitive = json.loads((out / "seeded_sensitive.json").read_text(encoding="utf-8"))
        self.files = []  # {name, fmt, header, trailer, records, path}
        self.bad_lines = 0  # ふだんから混ざる壊れた行(受ける側ははじく)
        for path in sorted((out / "usage").glob("*/*")):
            kind = "csv" if path.suffix == ".csv" else "fw"
            lines = path.read_bytes().decode("utf-8").splitlines()
            parsed = [usage_line(line, kind) for line in lines]
            assert parsed[0][0] == "HEADER" and parsed[-1][0] == "TRAILER"
            self.bad_lines += sum(1 for p in parsed if p[0] == "BAD")
            self.files.append(
                {"name": path.name, "fmt": kind, "header": parsed[0][1], "trailer": parsed[-1][1],
                 "records": [p[1] for p in parsed[1:-1] if p[0] == "RECORD"], "lines": lines, "path": path,
                 "bad": sum(1 for p in parsed[1:-1] if p[0] == "BAD")}
            )
        self.records = [dict(r, file=f["name"], ne_host=f["header"]["ne_host"]) for f in self.files for r in f["records"]]
        skew = self.manifest["clock_skew_s"]
        for r in self.records:
            # 装置の時計のずれを除いた、本当の時刻(正解と比べるとき)
            r["true_start"] = ts(to_epoch(r["start_time"]) - skew.get(r["ne_host"].split(".")[0], 0))
            d = "".join(ch for ch in r["msisdn"] if ch.isdigit())
            r["msisdn10"] = d[2:] if len(d) == 12 and d.startswith("91") else d
        self.recharges = [
            json.loads(line, parse_float=Decimal)
            for line in (out / "recharges.jsonl").read_bytes().decode("utf-8").splitlines()
        ]
        self.log_lines = (out / "logs.txt").read_bytes().decode("utf-8").splitlines()
        self.logs = [fmt.parse_log_line(line) for line in self.log_lines]
        with open(landing / "subscribers.csv", newline="", encoding="utf-8") as f:
            self.subscribers = list(csv.DictReader(f))
        with open(landing / "ref" / "cells.csv", newline="", encoding="utf-8") as f:
            self.cells = {r["cell_id"]: r for r in csv.DictReader(f)}
        with open(landing / "ref" / "network_elements.csv", newline="", encoding="utf-8") as f:
            self.elements = list(csv.DictReader(f))
        with open(landing / "ref" / "number_series.csv", newline="", encoding="utf-8") as f:
            self.series = {r["prefix4"]: r["circle"] for r in csv.DictReader(f)}

    def incident(self, n: int) -> dict:
        return self.gt["incidents"][n - 1]

    def expected_amount(self, r: dict) -> Decimal:
        """取り決めの式: ceil(quantity / unit_size) * price_per_unit。zero-rated は 0。"""
        t = self.tariffs[r["tariff_id"]]
        if r["rating_group"] in t["zero_rated_groups"]:
            return Decimal("0.00")
        rate = next(x for x in t["rates"] if x["rating_group"] == r["rating_group"])
        units = -(-int(r["quantity"]) // rate["unit_size"])
        return (units * Decimal(str(rate["price_per_unit"]))).quantize(Decimal("0.01"))

    def by_label(self) -> dict[str, list[dict]]:
        out = defaultdict(list)
        for r in self.records:
            out[r["gt_incident_id"]].append(r)
        return out


def _raw() -> Path:
    raw = resolve("data/raw")
    if not (raw / "telco-churn").exists():
        pytest.skip("公開データ(data/raw)がない")
    return raw


@pytest.fixture(scope="session")
def small(tmp_path_factory) -> Dataset:
    base = tmp_path_factory.mktemp("small")
    generate(SEED, base / "generated", base / "landing", _raw(), resolve("data/derived"), SCALE, quiet=True, peak_rate=PEAK)
    return Dataset(base / "generated", base / "landing")


@pytest.fixture(scope="session")
def ds(small) -> Dataset:
    """データセットの性質の試験は、縮小版で確かめる(全量は数千万件になり、読み戻しきれない)。"""
    return small
