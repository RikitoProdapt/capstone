"""ミラノの公開データから「場所 × 週の中の時間」の活動の形だけを取り出す。

元のファイルは1日あたり約350MB。1行ずつ流して足し込み、小さな集計(100区画 × 168時間 × 3種)を
`data/derived/milano_pattern.json` に残す。2回目からはこの集計だけを読む。
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
from pathlib import Path

AREAS = 100  # ミラノの 100×100 の升目を 10×10 ずつまとめた区画
HOURS = 168  # 週の中の時間(月曜0時 = 0)。現地時間(UTC+1)で数える
SERIES = ("sms", "call", "internet")
CACHE_NAME = "milano_pattern.json"


def _aggregate_file(path: str) -> list[float]:
    acc = [0.0] * (AREAS * HOURS * 3)
    area_of = [0] * 10001
    for sq in range(1, 10001):
        row, col = (sq - 1) // 100, (sq - 1) % 100
        area_of[sq] = (row // 10) * 10 + col // 10
    with open(path, "rb", buffering=1 << 20) as f:
        for line in f:
            p = line.split(b"\t")
            if len(p) < 8:
                continue
            h = int(p[1]) // 3600000 + 1  # 現地時間(CET)の通算時間
            how = ((h // 24 + 3) % 7) * 24 + h % 24  # 1970-01-01 は木曜
            base = (area_of[int(p[0])] * HOURS + how) * 3
            if p[3]:
                acc[base] += float(p[3])
            if p[4]:
                acc[base] += float(p[4])
            if p[5]:
                acc[base + 1] += float(p[5])
            if p[6]:
                acc[base + 1] += float(p[6])
            inet = p[7].strip()
            if inet:
                acc[base + 2] += float(inet)
    return acc


def _source_signature(raw_dir: Path) -> list[dict]:
    files = sorted((raw_dir / "milano").glob("sms-call-internet-mi-*.txt"))
    return [{"name": f.name, "size": f.stat().st_size} for f in files]


def build_pattern(raw_dir: Path, derived_dir: Path) -> dict:
    sig = _source_signature(raw_dir)
    if not sig:
        raise FileNotFoundError(f"ミラノのデータが {raw_dir / 'milano'} にない")
    paths = [str(raw_dir / "milano" / s["name"]) for s in sig]
    with mp.Pool(min(len(paths), max(1, (os.cpu_count() or 2) - 1))) as pool:
        parts = pool.map(_aggregate_file, paths)
    total = [0.0] * (AREAS * HOURS * 3)
    for part in parts:
        for i, v in enumerate(part):
            total[i] += v
    out = {
        "source": sig,
        "areas": AREAS,
        "hours": HOURS,
        "series": list(SERIES),
        "note": "index = (area*168 + hour_of_week)*3 + series; hour_of_week は現地時間で月曜0時が0",
        "data": [round(v, 2) for v in total],
    }
    derived_dir.mkdir(parents=True, exist_ok=True)
    (derived_dir / CACHE_NAME).write_text(json.dumps(out), encoding="utf-8")
    return out


class Pattern:
    def __init__(self, raw: dict):
        self.data = raw["data"]

    def series(self, area: int, kind: str) -> list[float]:
        k = SERIES.index(kind)
        base = area * HOURS * 3
        return [self.data[base + h * 3 + k] for h in range(HOURS)]

    def area_total(self, area: int) -> float:
        base = area * HOURS * 3
        return sum(self.data[base : base + HOURS * 3])


def load_pattern(raw_dir: Path, derived_dir: Path) -> Pattern:
    """集計があればそれを使う。元データが変わっていたら作り直す。"""
    cache = derived_dir / CACHE_NAME
    if cache.exists():
        raw = json.loads(cache.read_text(encoding="utf-8"))
        sig = _source_signature(raw_dir)
        if not sig or sig == raw.get("source"):
            return Pattern(raw)
    return Pattern(build_pattern(raw_dir, derived_dir))
