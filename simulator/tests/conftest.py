"""テストは実物の生成物で確かめる。縮小版(--scale 0.2)を一時ディレクトリに1回だけ作る。"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from opsim import formats as fmt
from opsim.common import repo_root, resolve
from opsim.generate import generate

SEED = 7
SCALE = 0.2


class Dataset:
    """生成物を読み戻したもの。書いたコードの内部の状態は使わない。"""

    def __init__(self, out: Path, landing: Path):
        self.out, self.landing = out, landing
        self.gt = json.loads((out / "ground_truth.json").read_text(encoding="utf-8"))
        self.manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        self.tariffs = {t["tariff_id"]: t for t in json.loads((out / "tariffs.json").read_text(encoding="utf-8"))}
        self.sensitive = json.loads((out / "seeded_sensitive.json").read_text(encoding="utf-8"))
        self.files = []  # {name, fmt, header, trailer, records, path}
        for path in sorted((out / "usage").glob("*/*")):
            kind = "csv" if path.suffix == ".csv" else "fw"
            lines = path.read_bytes().decode("utf-8").splitlines()
            parsed = [fmt.parse_usage_line(line, kind) for line in lines]
            assert parsed[0][0] == "HEADER" and parsed[-1][0] == "TRAILER"
            self.files.append(
                {"name": path.name, "fmt": kind, "header": parsed[0][1], "trailer": parsed[-1][1],
                 "records": [p[1] for p in parsed[1:-1]], "lines": lines, "path": path}
            )
        self.records = [dict(r, file=f["name"], ne_host=f["header"]["ne_host"]) for f in self.files for r in f["records"]]
        for r in self.records:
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
    generate(SEED, base / "generated", base / "landing", _raw(), resolve("data/derived"), SCALE, quiet=True)
    return Dataset(base / "generated", base / "landing")


@pytest.fixture(scope="session")
def full() -> Dataset:
    """自分で1回走らせた全量の生成物(data/generated)。無ければ飛ばす。"""
    out = repo_root() / "data" / "generated"
    if not (out / "manifest.json").exists():
        pytest.skip("全量の生成物がない。先に `uv run python -m opsim.generate --seed 7 --out data/generated`")
    if json.loads((out / "manifest.json").read_text(encoding="utf-8"))["scale"] != 1.0:
        pytest.skip("data/generated は全量ではない")
    return Dataset(out, out.parent / "landing")


@pytest.fixture(scope="session", params=["small", "full"])
def ds(request) -> Dataset:
    """縮小版と全量の両方で同じ性質を確かめる。"""
    return request.getfixturevalue(request.param)
