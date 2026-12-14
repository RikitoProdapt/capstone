"""利用記録1件とファイル1つの形、量の引き方、装置ごとの番号の書き方。"""

from __future__ import annotations

import math
import random

from . import formats as fmt
from .common import money, ts
from .world import NetworkElement, Subscriber

IST_OFFSET = 19800  # 加入者の生活時間はインド標準時(UTC+5:30)
MIN_GAP = 5  # 同じ加入者の利用は5秒以上あける(重複課金の検査がふだんの日に鳴らないように)


class Rec:
    """利用記録1件。金額はパイサ。"""

    __slots__ = (
        "sub", "service", "rg", "start", "qty", "cell", "tariff", "rated", "expected",
        "partner", "gt", "ne", "rid", "state",
    )

    def __init__(self, sub: Subscriber, service: str, rg: str, start: int, qty: int, cell: str, partner: str = ""):
        self.sub = sub
        self.service = service
        self.rg = rg
        self.start = start
        self.qty = qty
        self.cell = cell
        self.tariff = sub.tariff_id
        self.rated: int | None = None  # 実際に課金された額。None は未課金
        self.expected = 0  # タリフ文書どおりの額
        self.partner = partner
        self.gt = ""
        self.ne: NetworkElement | None = None
        self.rid = ""
        self.state = "ok"  # ok | dropped(装置で消えた) | missing(相手先にはあるが届かない)


class UFile:
    """利用ファイル1つ。"""

    __slots__ = ("ne", "slot", "created", "recs", "declared", "lost", "seq", "name", "copy_of", "records_in")

    def __init__(self, ne: NetworkElement, slot: int, created: int, recs: list[Rec]):
        self.ne = ne
        self.slot = slot
        self.created = created
        self.recs = recs
        self.declared = len(recs)  # トレーラに書く件数
        self.records_in = len(recs)  # 装置が受け取った件数(FILE_CLOSE の records_in)
        self.lost = False  # ファイルごと消えた(連番だけ進む)
        self.seq = 0
        self.name = ""
        self.copy_of: UFile | None = None

    @property
    def present(self) -> list[Rec]:
        return [r for r in self.recs if r.state == "ok"]


def _lognorm(rng: random.Random, median: float, sigma: float, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(rng.lognormvariate(math.log(median), sigma))))


def draw_quantity(rng: random.Random, rg: str) -> int:
    if rg in ("local", "std"):
        return _lognorm(rng, 95, 0.9, 3, 3600)
    if rg in ("sms", "roam-sms"):
        return 1
    if rg == "default":
        return _lognorm(rng, 30000, 1.1, 50, 3_000_000)
    if rg == "zr-social":
        return _lognorm(rng, 18000, 1.0, 50, 2_000_000)
    if rg == "zr-edu":
        return _lognorm(rng, 40000, 0.9, 50, 2_000_000)
    if rg == "roam-voice":
        return _lognorm(rng, 120, 0.8, 5, 3600)
    if rg == "roam-data":
        return _lognorm(rng, 9000, 1.0, 50, 800_000)
    raise ValueError(rg)


def msisdn_as_written(ne: NetworkElement, msisdn: str) -> str:
    """装置ごとに番号の書き方が違う(取り込みの正規化が要る理由)。"""
    if ne.kind == "roaming-mediation":
        return "+91" + msisdn
    if ne.fmt == "fw":
        return "91" + msisdn
    return msisdn


def record_fields(r: Rec) -> dict:
    return {
        "record_id": r.rid,
        "msisdn": msisdn_as_written(r.ne, r.sub.msisdn),
        "imsi": r.sub.imsi,
        "imei": r.sub.imei,
        "service": r.service,
        "start_time": ts(r.start),
        "quantity": r.qty,
        "cell_id": r.cell,
        "tariff_id": r.tariff,
        "rated_amount": "" if r.rated is None else money(r.rated),
        "rating_group": r.rg,
        "partner_id": r.partner,
        "gt_incident_id": r.gt,
    }


def file_lines(f: UFile) -> list[str]:
    """ファイルの行: 見出し、届いた記録、締め(締めの件数は declared)。"""
    created = ts(f.created)
    if f.ne.fmt == "csv":
        lines = [fmt.csv_header(f.name, f.ne.host, f.seq, created)]
        lines += [fmt.csv_record(record_fields(r)) for r in f.present]
        lines.append(fmt.csv_trailer(f.name, f.declared))
    else:
        lines = [fmt.fw_header(f.name, f.ne.host, f.seq, created)]
        lines += [fmt.fw_record(record_fields(r)) for r in f.present]
        lines.append(fmt.fw_trailer(f.name, f.declared))
    return lines
