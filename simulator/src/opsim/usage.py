"""利用記録。ふだんの利用を作り、装置ごとのファイルに分ける。"""

from __future__ import annotations

import math
import random
from bisect import bisect

from .common import DAY, ymd
from .pattern import Pattern
from .world import NetworkElement, Subscriber, World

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


class TimeSampler:
    """クラスタ(=ミラノの区画)と種類ごとに、期間の中の1時間を活動量に比例して選ぶ。"""

    def __init__(self, world: World, pattern: Pattern, win_start: int, win_end: int):
        self.world = world
        self.pattern = pattern
        self.win_start = win_start
        self.hours = (win_end - win_start) // 3600
        self._cache: dict[tuple[str, str], list[float]] = {}
        # 期間の各時間が、週の中のどの時間に当たるか(インド時間で)
        self.how = []
        for h in range(self.hours):
            local = win_start + h * 3600 + IST_OFFSET
            self.how.append(((local // DAY + 3) % 7) * 24 + (local % DAY) // 3600)

    def _cum(self, cluster: str, kind: str) -> list[float]:
        key = (cluster, kind)
        cum = self._cache.get(key)
        if cum is None:
            series = self.pattern.series(self.world.cluster_area[cluster], kind)
            total, cum = 0.0, []
            for h in range(self.hours):
                total += series[self.how[h]] + 1e-9
                cum.append(total)
            self._cache[key] = cum
        return cum

    def sample(self, rng: random.Random, cluster: str, kind: str, lo: int | None = None, hi: int | None = None) -> int:
        cum = self._cum(cluster, kind)
        h0 = 0 if lo is None else max(0, (lo - self.win_start) // 3600)
        h1 = self.hours if hi is None else min(self.hours, -(-(hi - self.win_start) // 3600))
        base = cum[h0 - 1] if h0 > 0 else 0.0
        x = base + rng.random() * (cum[h1 - 1] - base)
        h = min(h1 - 1, bisect(cum, x, h0, h1))
        return self.win_start + h * 3600 + rng.randrange(3600)


_PATTERN_KIND = {"voice": "call", "sms": "sms", "data": "internet", "roaming": "internet"}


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


def baseline(world: World, sampler: TimeSampler, rng: random.Random, n_events: int) -> list[Rec]:
    """ふだんの利用。加入者は活動量に比例、時刻はその場所の活動の形に比例して選ぶ。"""
    subs = [s for s in world.subscribers if s.activity > 0]
    cum, total = [], 0.0
    for s in subs:
        total += s.activity
        cum.append(total)
    partners = world.partners
    partner_w = [p.weight for p in partners]
    recs: list[Rec] = []
    for sub in rng.choices(subs, cum_weights=cum, k=n_events):
        if rng.random() < sub.roam_p:
            service = "roaming"
            rg = rng.choices(("roam-data", "roam-voice", "roam-sms"), (0.60, 0.28, 0.12))[0]
            partner = rng.choices(partners, partner_w)[0]
            cell, pid = rng.choice(partner.cells), partner.partner_id
        else:
            service = rng.choices(("voice", "sms", "data"), sub.mix)[0]
            if service == "voice":
                rg = "local" if rng.random() < 0.75 else "std"
            elif service == "sms":
                rg = "sms"
            else:
                rg = rng.choices(("default", "zr-social", "zr-edu"), (0.70, 0.22, 0.08))[0]
            cell, pid = rng.choices(sub.cells, (0.70, 0.15, 0.15))[0], ""
        start = sampler.sample(rng, sub.home_cluster, _PATTERN_KIND[service])
        recs.append(Rec(sub, service, rg, start, draw_quantity(rng, rg), cell, pid))
    return recs


def space_out(recs: list[Rec], rng: random.Random, win_end: int) -> list[Rec]:
    """同じ加入者の開始時刻が重ならないように少しずらす。期間をはみ出したものは捨てる。"""
    by_sub: dict[int, list[Rec]] = {}
    for r in recs:
        by_sub.setdefault(r.sub.idx, []).append(r)
    out: list[Rec] = []
    for idx in sorted(by_sub):
        prev = -(10**12)
        for r in sorted(by_sub[idx], key=lambda r: r.start):
            if r.start < prev + MIN_GAP:
                r.start = prev + MIN_GAP + rng.randrange(20)
            prev = r.start
            if r.start < win_end:
                out.append(r)
    return out


def rate_all(world: World, recs: list[Rec]) -> None:
    for r in recs:
        r.expected = world.tariff_by_id[r.tariff].rate(r.rg, r.qty)
        r.rated = r.expected


def route(world: World, recs: list[Rec]) -> None:
    """利用を出す装置を決める。データと音声は加入者のサークルで決まる。"""
    gw = {c: e for e in world.elements_of("data-gateway") for c in e.circles}
    msc = {c: e for e in world.elements_of("voice-mediation") for c in e.circles}
    smsc = world.elements_of("sms-mediation")[0]
    roam = world.elements_of("roaming-mediation")[0]
    for r in recs:
        if r.service == "data":
            r.ne = gw[r.sub.circle]
        elif r.service == "voice":
            r.ne = msc[r.sub.circle]
        elif r.service == "sms":
            r.ne = smsc
        else:
            r.ne = roam


def build_files(recs: list[Rec], rng: random.Random, max_records: int = 200) -> list[UFile]:
    """装置と時間の区切りごとにファイルにする。空の区切りはファイルを出さない。200件で分ける。"""
    groups: dict[tuple[str, int], list[Rec]] = {}
    ne_of = {}
    for r in recs:
        slot = r.start // r.ne.rotation_s * r.ne.rotation_s
        groups.setdefault((r.ne.host, slot), []).append(r)
        ne_of[r.ne.host] = r.ne
    files: list[UFile] = []
    for host, slot in sorted(groups):
        ne = ne_of[host]
        rs = sorted(groups[(host, slot)], key=lambda r: (r.start, r.sub.idx))
        created = slot + ne.rotation_s + rng.randint(20, 90)
        for i in range(0, len(rs), max_records):
            files.append(UFile(ne, slot, created + i // max_records, rs[i : i + max_records]))
    return files


def number_files(files: list[UFile]) -> None:
    """装置ごとに、作られた順に連番と記録の ID を振る。消えたファイルも番号は使う。"""
    from .formats import usage_file_name

    seq: dict[str, int] = {}
    counter: dict[str, int] = {}
    files.sort(key=lambda f: (f.created, f.ne.host, f.slot))
    for f in files:
        host = f.ne.host
        seq[host] = seq.get(host, 0) + 1
        f.seq = seq[host]
        day = ymd(f.slot if f.copy_of is None else f.created)
        f.name = usage_file_name(f.ne.label, day, f.seq, f.ne.fmt)
        for r in f.recs:
            counter[host] = counter.get(host, 0) + 1
            r.rid = f"{f.ne.code}{day[2:]}{counter[host]:09d}"


def msisdn_as_written(ne: NetworkElement, msisdn: str) -> str:
    """装置ごとに番号の書き方が違う(取り込みの正規化が要る理由)。"""
    if ne.kind == "roaming-mediation":
        return "+91" + msisdn
    if ne.fmt == "fw":
        return "91" + msisdn
    return msisdn
