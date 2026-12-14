"""事業者の持ち物: サークル、番号帯、セル、装置、相手先、タリフ、加入者。

すべて種(seed)と公開データから決まる。ここに答えを直接書いたものはない。
"""

from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass, field
from pathlib import Path

from .common import DAY, RATING_GROUPS, luhn_check_digit, sub_rng, ymd
from .pattern import Pattern

DOMAIN = "opnet.example"

# 22 のサークル。名前は CIRCLE01..22。州と都市の略号はセル ID を作るためだけに使う。
_CIRCLE_BASE = [
    ("AP", "HYD", 17.38, 78.48, 7.0), ("AS", "GUW", 26.14, 91.74, 2.0), ("BR", "PAT", 25.59, 85.14, 6.0),
    ("DL", "DEL", 28.61, 77.21, 9.0), ("GJ", "AHM", 23.02, 72.57, 6.0), ("HR", "GGN", 28.46, 77.03, 3.0),
    ("HP", "SML", 31.10, 77.17, 1.0), ("JK", "SXR", 34.08, 74.80, 1.2), ("KA", "BLR", 12.97, 77.59, 7.0),
    ("KL", "COK", 9.93, 76.27, 4.0), ("KO", "KOL", 22.57, 88.36, 5.0), ("MP", "BPL", 23.26, 77.41, 5.0),
    ("MH", "PUN", 18.52, 73.86, 7.5), ("MU", "MUM", 19.08, 72.88, 8.5), ("NE", "SHL", 25.58, 91.89, 1.2),
    ("OR", "BBS", 20.30, 85.82, 3.0), ("PB", "CHD", 30.73, 76.78, 3.5), ("RJ", "JAI", 26.91, 75.79, 5.0),
    ("TN", "CHN", 13.08, 80.27, 7.0), ("UE", "LKO", 26.85, 80.95, 7.0), ("UW", "AGR", 27.18, 78.01, 5.0),
    ("WB", "SIL", 26.73, 88.40, 4.0),
]

# 相手先(ローミング)。TADIG 風の合成コード。重みは利用の割合。
_PARTNER_BASE = [
    ("AREX1", "Gulf Mobile (UAE)", "DXB", 0.34), ("SGPX2", "Lion City Tel (SG)", "SIN", 0.22),
    ("GBRX3", "Thames Wireless (UK)", "LON", 0.16), ("USAX4", "Liberty Cellular (US)", "NYC", 0.12),
    ("THAX5", "Siam Connect (TH)", "BKK", 0.09), ("LKAX6", "Lanka Link (LK)", "CMB", 0.07),
]

FIRST_NAMES = (
    "Aarav Aditi Akash Amit Ananya Anil Anjali Arjun Asha Bhavna Chetan Deepa Deepak Divya Farhan Gaurav Geeta "
    "Harish Imran Isha Jaya Karan Kavita Kiran Lakshmi Madhav Manish Meena Mohan Naveen Neha Nikhil Nisha Pankaj "
    "Pooja Prakash Priya Rahul Rajesh Rakesh Ramesh Rekha Ritu Rohan Sandeep Sanjay Sapna Seema Shalini Shreya "
    "Sunil Sunita Suresh Swati Tanvi Uma Varun Vijay Vikram Vinod Yash Zoya Kunal Meera Nandini Omkar Parth Tara"
).split()
LAST_NAMES = (
    "Agarwal Ahmed Bansal Bhat Chatterjee Chauhan Chopra Das Desai Deshmukh Dutta Fernandes Gill Goel Gupta Iyer "
    "Jain Jha Joshi Kapoor Khan Kulkarni Kumar Malhotra Mehta Menon Mishra Mukherjee Nair Naidu Pandey Patel "
    "Pillai Rao Rathore Reddy Saxena Sen Shah Sharma Shetty Singh Sinha Srinivasan Thakur Tiwari Varma Verma Yadav"
).split()
STREETS = (
    "MG Road|Station Road|Gandhi Nagar|Nehru Street|Park Avenue|Lake View Road|Temple Street|Market Lane|"
    "Ring Road|Civil Lines|Shastri Nagar|Rajaji Salai|Sector 14|Sector 22|Model Town|Indira Colony|"
    "Patel Chowk|Ashok Vihar|Green Park|Subhash Marg"
).split("|")


@dataclass
class Circle:
    code: str
    st: str
    city: str
    lat: float
    lon: float
    weight: float
    prefixes: list[str] = field(default_factory=list)
    clusters: list[str] = field(default_factory=list)


@dataclass
class Cell:
    cell_id: str
    lat: float
    lon: float
    cluster: str
    circle: str


@dataclass
class NetworkElement:
    host: str  # FQDN
    ip: str
    kind: str
    fmt: str  # "csv" | "fw" | ""
    circles: list[str]
    code: str  # record_id の先頭2文字
    rotation_s: int  # ファイルを閉じる間隔

    @property
    def label(self) -> str:
        return self.host.split(".")[0]


@dataclass
class Partner:
    partner_id: str
    name: str
    cells: list[str]
    weight: float


@dataclass
class Tariff:
    tariff_id: str
    name: str
    family: str
    doc_version: str
    effective_from: str
    circles: list[str]
    pack_price: int  # パイサ
    validity_days: int
    rates: dict[str, tuple[int, int]]  # rating_group → (unit_size, price_per_unit パイサ)
    zero_rated: list[str]
    weight: float
    config_version: int  # 期間の前から動いている料金設定の版

    def rate(self, rg: str, qty: int, rates: dict | None = None) -> int:
        """`ceil(quantity / unit_size) * price_per_unit`。zero-rated は 0。"""
        if rg in self.zero_rated:
            return 0
        unit_size, price = (rates or self.rates)[rg]
        return -(-qty // unit_size) * price

    def to_public(self) -> dict:
        return {
            "tariff_id": self.tariff_id,
            "doc_version": self.doc_version,
            "effective_from": self.effective_from,
            "name": self.name,
            "circles": self.circles,
            "pack_price": self.pack_price / 100,
            "validity_days": self.validity_days,
            "rates": [
                {
                    "service": RATING_GROUPS[rg][0],
                    "rating_group": rg,
                    "unit": RATING_GROUPS[rg][1],
                    "unit_size": us,
                    "price_per_unit": p / 100,
                }
                for rg, (us, p) in self.rates.items()
            ],
            "zero_rated_groups": self.zero_rated,
            "source_doc": f"{self.tariff_id}_v{self.doc_version}.pdf",
        }


@dataclass
class Subscriber:
    idx: int
    msisdn: str
    imsi: str
    imei: str
    account_no: str
    name: str
    address: str
    id_doc_no: str
    circle: str
    tariff_id: str
    activation_date: str
    status: str
    email: str
    segment: str
    preferred_channel: str
    src_ref: str
    home_cluster: str
    cells: list[str]  # [自宅, 同じクラスタ, 同じサークルの別クラスタ]
    activity: float
    mix: tuple[float, float, float]  # voice, sms, data
    roam_p: float
    monthly: float


@dataclass
class World:
    seed: int
    circles: list[Circle]
    cells: list[Cell]
    elements: list[NetworkElement]
    partners: list[Partner]
    tariffs: list[Tariff]
    subscribers: list[Subscriber]
    cluster_area: dict[str, int]  # クラスタ → ミラノの区画
    cluster_cells: dict[str, list[str]]
    peer_ips: list[str]

    def __post_init__(self):
        self.tariff_by_id = {t.tariff_id: t for t in self.tariffs}
        self.circle_by_code = {c.code: c for c in self.circles}
        self.cell_by_id = {c.cell_id: c for c in self.cells}
        self.element_by_label = {e.label: e for e in self.elements}
        self.partner_by_id = {p.partner_id: p for p in self.partners}

    def elements_of(self, kind: str) -> list[NetworkElement]:
        return [e for e in self.elements if e.kind == kind]


# ---------------------------------------------------------------- 参照データ


def _build_circles(rng: random.Random) -> list[Circle]:
    circles = [
        Circle(f"CIRCLE{i + 1:02d}", st, city, lat, lon, w) for i, (st, city, lat, lon, w) in enumerate(_CIRCLE_BASE)
    ]
    # 番号帯: 先頭4桁。6〜9 で始まる。サークルの大きさに応じて 3〜8 個。
    pool = rng.sample(range(6000, 10000), 22 * 8)
    it = iter(pool)
    for c in circles:
        n = 3 + min(5, int(c.weight // 1.6))
        c.prefixes = sorted(str(next(it)) for _ in range(n))
    # クラスタ: C-101..C-200 を、基本4つずつ、大きいサークルに1つ足して配る。
    counts = {c.code: 4 for c in circles}
    for c in sorted(circles, key=lambda c: -c.weight)[:12]:
        counts[c.code] += 1
    n = 101
    for c in circles:
        for _ in range(counts[c.code]):
            c.clusters.append(f"C-{n}")
            n += 1
    return circles


def _build_cells(rng: random.Random, circles: list[Circle]) -> tuple[list[Cell], dict[str, list[str]]]:
    cells: list[Cell] = []
    by_cluster: dict[str, list[str]] = {}
    numbers = rng.sample(range(1000, 99999), 400)
    k = 0
    for c in circles:
        for cl in c.clusters:
            clat = c.lat + rng.uniform(-0.25, 0.25)
            clon = c.lon + rng.uniform(-0.25, 0.25)
            ids = []
            for _ in range(4):
                cid = f"{c.st}-{c.city}-{numbers[k]:05d}"
                k += 1
                cells.append(
                    Cell(cid, round(clat + rng.uniform(-0.02, 0.02), 5), round(clon + rng.uniform(-0.02, 0.02), 5), cl, c.code)
                )
                ids.append(cid)
            by_cluster[cl] = ids
    return cells, by_cluster


def _build_elements(rng: random.Random, circles: list[Circle]) -> list[NetworkElement]:
    codes = [c.code for c in circles]
    order = codes[:]
    rng.shuffle(order)
    # データのゲートウェイは5台。受け持ちは 4,4,4,5,5 サークル。
    sizes = [4, 4, 4, 5, 5]
    sites = ["blr", "del", "mum", "hyd", "chn"]
    out: list[NetworkElement] = []
    pos = 0
    for i, n in enumerate(sizes):
        out.append(
            NetworkElement(
                f"med-gw-{i + 1:02d}.{sites[i]}.{DOMAIN}", f"10.12.3.{11 + i}", "data-gateway", "csv",
                sorted(order[pos : pos + n]), f"G{i + 1}", 600,
            )
        )
        pos += n
    half = sorted(codes[:11]), sorted(codes[11:])
    out.append(NetworkElement(f"med-msc-01.del.{DOMAIN}", "10.12.7.21", "voice-mediation", "fw", half[0], "M1", 3600))
    out.append(NetworkElement(f"med-msc-02.mum.{DOMAIN}", "10.12.7.22", "voice-mediation", "fw", half[1], "M2", 3600))
    out.append(NetworkElement(f"med-smsc-01.del.{DOMAIN}", "10.12.7.40", "sms-mediation", "fw", codes, "S1", 3600))
    out.append(NetworkElement(f"med-roam-01.mum.{DOMAIN}", "10.12.9.5", "roaming-mediation", "csv", codes, "R1", 3600))
    # 利用ファイルは出さないが、ログには出てくる装置。
    out.append(NetworkElement(f"ocs-chg-01.del.{DOMAIN}", "10.20.1.10", "charging", "", codes, "", 0))
    out.append(NetworkElement(f"ocs-chg-02.mum.{DOMAIN}", "10.20.1.11", "charging", "", codes, "", 0))
    out.append(NetworkElement(f"cfg-rel-01.del.{DOMAIN}", "10.20.4.7", "config-release", "", codes, "", 0))
    return out


def _build_partners(rng: random.Random) -> list[Partner]:
    out = []
    for pid, name, city, w in _PARTNER_BASE:
        nums = rng.sample(range(100, 99999), 12)
        out.append(Partner(pid, name, [f"X{pid[:2]}-{city}-{n:05d}" for n in nums], w))
    return out


# ---------------------------------------------------------------- タリフ

_FAMILIES = {
    # family: (名前の候補, 数, 家族の中の人気)
    "talk": (["Smart Talk", "Voice Value", "Talktime Plus", "Rural Talk", "Family Talk", "Night Caller"], 6),
    "data": (["Data Booster", "Net Max", "Stream Pack", "Work From Home", "Data Lite", "Surf Daily", "Giga Saver"], 7),
    "social": (["Social Unlimited", "Chat & Scroll", "Social Lite", "Reels Pack", "Messenger Plus"], 5),
    "student": (["Student Connect", "Campus Learn", "Exam Prep Pack", "Scholar Data"], 4),
    "roam": (["Roam Freedom", "Traveller Pass", "Global Hop", "Business Roamer"], 4),
    "basic": (["Starter", "Everyday Saver", "Value Basic", "Simple Prepaid"], 4),
}
_PACK_PRICES = [99, 149, 179, 199, 239, 299, 349, 399, 449, 499, 599, 666, 719]


def _build_tariffs(rng: random.Random, circles: list[Circle], win_start: int) -> list[Tariff]:
    codes = [c.code for c in circles]
    out: list[Tariff] = []
    n = 0
    for fam, (names, count) in _FAMILIES.items():
        fam_weights = sorted((rng.uniform(0.4, 1.6) for _ in range(count)), reverse=True)
        if fam == "roam":
            fam_weights = [0.45, 0.25, 0.20, 0.10]
        for i in range(count):
            n += 1
            pack = rng.choice(_PACK_PRICES)
            if rng.random() < 0.25 and fam != "roam":
                unit_local, local = 1, rng.choice([1, 2])  # 秒単位の課金
            else:
                unit_local, local = 60, rng.choice([30, 40, 50] if fam == "talk" else [60, 75, 90, 100])
            std = (1, local + 1) if unit_local == 1 else (60, local + rng.choice([20, 30, 50]))
            data = rng.choice([5, 10] if fam == "data" else [10, 20, 25, 50])
            rates = {
                "local": (unit_local, local),
                "std": std,
                "sms": (1, rng.choice([25, 50, 75, 100])),
                "default": (1024, data),
                "zr-social": (1024, data),
                "zr-edu": (1024, data),
                "roam-voice": (60, rng.choice([100, 150, 199] if fam == "roam" else [199, 250, 300, 398])),
                "roam-data": (1024, rng.choice([100, 150, 200] if fam == "roam" else [250, 300, 400, 500])),
                "roam-sms": (1, rng.choice([150, 200, 300, 500])),
            }
            if fam == "social":
                zero = ["zr-social"] + (["zr-edu"] if rng.random() < 0.3 else [])
            elif fam == "student":
                zero = (["zr-social"] if rng.random() < 0.5 else []) + ["zr-edu"]
            elif fam == "data":
                zero = ["zr-social"] if rng.random() < 0.3 else []
            else:
                zero = []
            national = fam == "roam" or rng.random() < 0.55
            t_circles = codes[:] if national else sorted(rng.sample(codes, rng.randint(5, 9)))
            eff = win_start - rng.randint(20, 320) * DAY
            out.append(
                Tariff(
                    tariff_id=f"TRF-{n:03d}",
                    name=f"{names[i]} {pack}",
                    family=fam,
                    doc_version=f"{rng.randint(1, 4)}.{rng.randint(0, 3)}",
                    effective_from=ymd(eff, "-"),
                    circles=t_circles,
                    pack_price=pack * 100,
                    validity_days=rng.choice([14, 24, 28, 28, 56, 84]),
                    rates=rates,
                    zero_rated=zero,
                    weight=fam_weights[i],
                    config_version=rng.randint(2, 9),
                )
            )
    return out


# ---------------------------------------------------------------- 加入者


def _family_probs(row: dict) -> dict[str, float]:
    p = {"talk": 0.20, "data": 0.24, "social": 0.16, "student": 0.10, "roam": 0.14, "basic": 0.16}
    inet = row["InternetService"]
    if inet == "No":
        p = {"talk": 0.50, "data": 0.05, "social": 0.03, "student": 0.02, "roam": 0.10, "basic": 0.30}
    elif inet == "Fiber optic":
        p["data"] += 0.10
        p["social"] += 0.06
        p["talk"] -= 0.10
        p["basic"] -= 0.06
    if row["SeniorCitizen"] == "1":
        p["talk"] += p["student"]
        p["student"] = 0.0
    if row["Contract"] == "Two year":
        p["roam"] += 0.04
    return p


def _build_subscribers(
    rng: random.Random,
    churn_csv: Path,
    scale: float,
    circles: list[Circle],
    tariffs: list[Tariff],
    cluster_cells: dict[str, list[str]],
    cluster_area: dict[str, int],
    pattern: Pattern,
    win_end: int,
) -> list[Subscriber]:
    with open(churn_csv, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if scale < 1.0:
        keep = sorted(rng.sample(range(len(rows)), max(50, round(len(rows) * scale))))
        rows = [rows[i] for i in keep]

    circle_w = [c.weight for c in circles]
    by_family: dict[str, list[Tariff]] = {}
    for t in tariffs:
        by_family.setdefault(t.family, []).append(t)
    cluster_w = {cl: math.sqrt(pattern.area_total(a)) for cl, a in cluster_area.items()}
    used: set[str] = set()
    subs: list[Subscriber] = []

    def uniq(make):
        while True:
            v = make()
            if v not in used:
                used.add(v)
                return v

    for i, row in enumerate(rows):
        circle = rng.choices(circles, circle_w)[0]
        msisdn = uniq(lambda: rng.choice(circle.prefixes) + f"{rng.randrange(10**6):06d}")
        imsi = uniq(lambda: rng.choice(["40410", "40445", "40492", "40586"]) + f"{rng.randrange(10**10):010d}")

        def make_imei() -> str:
            body = rng.choice(["35332811", "86754203", "35699110", "35204507", "86012304"]) + f"{rng.randrange(10**6):06d}"
            return body + luhn_check_digit(body)

        imei = uniq(make_imei)
        account = uniq(lambda: f"PPA{rng.randrange(10**10):010d}")
        name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
        pin = f"{rng.randint(110, 855)}{rng.randint(0, 999):03d}"
        address = f"{rng.randint(1, 480)}, {rng.choice(STREETS)}, {circle.city}-{rng.randint(1, 60)}, PIN {pin}"
        if rng.random() < 0.7:
            id_doc = uniq(lambda: f"{rng.randint(2, 9)}{rng.randrange(10**11):011d}")  # Aadhaar 形式(12桁)
        else:
            letters = "ABCDEFGHJKLMNPRSTUVWXYZ"
            id_doc = uniq(
                lambda: "".join(rng.choice(letters) for _ in range(5)) + f"{rng.randrange(10**4):04d}" + rng.choice(letters)
            )  # PAN 形式
        email = uniq(lambda: f"{name.lower().replace(' ', '.')}{rng.randint(1, 9999)}@mail.example")

        probs = _family_probs(row)
        fam = rng.choices(list(probs), list(probs.values()))[0]
        cands = [t for t in by_family[fam] if circle.code in t.circles] or [
            t for t in tariffs if circle.code in t.circles
        ]
        tariff = rng.choices(cands, [t.weight for t in cands])[0]

        tenure = int(row["tenure"] or 0)
        activation = win_end - DAY * (tenure * 30 + rng.randint(15, 44))
        churned = row["Churn"] == "Yes"
        status = "dormant" if churned else ("suspended" if rng.random() < 0.01 else "active")
        monthly = float(row["MonthlyCharges"] or 30)
        activity = rng.gammavariate(2.0, 0.5) * (0.5 + monthly / 70.0)
        if status == "dormant":
            activity *= 0.2
        elif status == "suspended":
            activity = 0.0

        voice, sms, data = 0.28, 0.14, 0.58
        if row["InternetService"] == "No":
            voice, sms, data = 0.62, 0.26, 0.12
        elif row["InternetService"] == "Fiber optic":
            voice, sms, data = 0.20, 0.10, 0.70
        if row["PhoneService"] == "No":
            voice *= 0.3
        if row["SeniorCitizen"] == "1":
            voice *= 1.5
            data *= 0.7
        tot = voice + sms + data
        channel = {
            "Electronic check": "wallet",
            "Mailed check": "retail",
            "Bank transfer (automatic)": "partner",
            "Credit card (automatic)": "wallet",
        }.get(row["PaymentMethod"], "retail")

        cl = rng.choices(circle.clusters, [cluster_w[c] for c in circle.clusters])[0]
        home = rng.choice(cluster_cells[cl])
        near = rng.choice([c for c in cluster_cells[cl] if c != home])
        other_cl = rng.choice([c for c in circle.clusters if c != cl])
        work = rng.choice(cluster_cells[other_cl])

        subs.append(
            Subscriber(
                idx=i, msisdn=msisdn, imsi=imsi, imei=imei, account_no=account, name=name, address=address,
                id_doc_no=id_doc, circle=circle.code, tariff_id=tariff.tariff_id,
                activation_date=ymd(activation, "-"), status=status, email=email,
                segment={"Month-to-month": "casual", "One year": "regular", "Two year": "loyal"}[row["Contract"]],
                preferred_channel=channel, src_ref=row["customerID"], home_cluster=cl, cells=[home, near, work],
                activity=activity, mix=(voice / tot, sms / tot, data / tot),
                roam_p=0.45 if tariff.family == "roam" else 0.03, monthly=monthly,
            )
        )
    return subs


def build_world(seed: int, scale: float, raw_dir: Path, pattern: Pattern, win_start: int, win_end: int) -> World:
    rng = sub_rng(seed, "world")
    circles = _build_circles(rng)
    cells, cluster_cells = _build_cells(rng, circles)
    clusters = [cl for c in circles for cl in c.clusters]
    areas = rng.sample(range(100), 100)
    cluster_area = dict(zip(clusters, areas))
    elements = _build_elements(rng, circles)
    partners = _build_partners(rng)
    tariffs = _build_tariffs(sub_rng(seed, "tariffs"), circles, win_start)
    subs = _build_subscribers(
        sub_rng(seed, "subscribers"),
        raw_dir / "telco-churn" / "WA_Fn-UseC_-Telco-Customer-Churn.csv",
        scale, circles, tariffs, cluster_cells, cluster_area, pattern, win_end,
    )
    prng = sub_rng(seed, "peers")
    peer_ips = [f"10.{prng.choice([12, 20, 31])}.{prng.randint(1, 9)}.{prng.randint(2, 250)}" for _ in range(16)]
    peer_ips += [f"172.16.{prng.randint(1, 30)}.{prng.randint(2, 250)}" for _ in range(6)]
    return World(seed, circles, cells, elements, partners, tariffs, subs, cluster_area, cluster_cells, sorted(set(peer_ips)))
