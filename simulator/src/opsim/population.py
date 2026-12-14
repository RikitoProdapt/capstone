"""加入者の全体と、装置の写し。本番相当(加入者 5,000 万人、毎秒 2 万件)まで広げられる。

加入者は、公開データから作った「型」(`world.subscribers`、7,043 人。倍率を下げればもっと少ない)と、番号 idx から
計算で出す。1 人ずつのオブジェクトは持たない。

- idx の型は `idx % B`(B は型の数)、写しの番号は `k = idx // B`。k = 0 は型そのもの(データセットの加入者)。
- 暮らし方(サークル、タリフ、住むクラスタ、よく使うセル、活動量、音声・SMS・データの割合、ローミングの多さ、
  チャージの経路)は型と同じ。番号、IMSI、IMEI、口座、氏名、住所、身分証の番号、メールアドレスは idx から作る。
- 写しの電話番号は、サークルごとに足した番号帯(`number_series.csv` にも載せる)から、重ならないように振る。
- 装置は R 台ずつの写しを持つ(本番の量なら、中継の装置は何十台もある)。写し r は `k % R` の加入者を受け持つ。
  r = 0 は元の名前のまま(データセットの装置)。
- 送り手を S 個のプロセスに分けるとき(S は R を割り切る)、プロセス s は `k % S == s` の加入者と、
  `r % S == s` の装置の写しを受け持つ。だから、どの記録も1つのプロセスだけが書く。
"""

from __future__ import annotations

import dataclasses
import math

from .common import luhn_check_digit, sub_rng
from .world import FIRST_NAMES, LAST_NAMES, STREETS, NetworkElement, Subscriber, World

SERIAL = 10**6  # 番号帯1つ(先頭4桁)あたりの番号の数
_MULT = 7919  # 10 と互いに素。番号帯の中で並びを散らす(1対1)


class SubView:
    """写しの加入者1人。型の暮らし方と、idx から作った番号を持つ。"""

    __slots__ = (
        "idx", "msisdn", "imsi", "imei", "circle", "tariff_id", "home_cluster", "cells", "activity", "mix",
        "roam_p", "preferred_channel", "monthly", "status", "activation_date", "base",
    )


class Population:
    def __init__(self, world: World, total: int = 0, replicas: int = 1, seed: int = 7):
        self.world = world
        self.base = world.subscribers
        self.B = len(self.base)
        self.N = max(total or self.B, self.B)
        self.R = max(1, replicas)
        self.pos: list[int] = []
        self.bc: dict[str, int] = {}
        for s in self.base:
            self.pos.append(self.bc.get(s.circle, 0))
            self.bc[s.circle] = self.bc.get(s.circle, 0) + 1
        # 写しの電話番号のために、サークルごとに番号帯を足す(使っていない先頭4桁から)
        rng = sub_rng(seed, "population")
        used = {p for c in world.circles for p in c.prefixes}
        pool = [str(x) for x in range(6000, 10000) if str(x) not in used]
        rng.shuffle(pool)
        kmax = self.max_copies() - 1
        self.extra: dict[str, list[str]] = {}
        for c in sorted(world.circles, key=lambda c: c.code):
            need = math.ceil(kmax * self.bc.get(c.code, 0) / SERIAL) if kmax > 0 else 0
            self.extra[c.code] = sorted(pool.pop() for _ in range(need))

    # ---- 数え方

    def copies(self, b: int) -> int:
        """型 b の写しの数(k = 0 を含む)。"""
        return (self.N - b + self.B - 1) // self.B

    def max_copies(self) -> int:
        return self.copies(0)

    def owned(self, b: int, s: int, S: int) -> int:
        """型 b の写しのうち、プロセス s(S 個のうち)が受け持つ数。"""
        c = self.copies(b)
        return (c - 1 - s) // S + 1 if c > s else 0

    def local_size(self, S: int) -> int:
        """プロセスごとの配列の大きさ。"""
        return math.ceil(self.max_copies() / S) * self.B

    # ---- 番号

    def msisdn(self, idx: int) -> str:
        b, k = idx % self.B, idx // self.B
        if k == 0:
            return self.base[b].msisdn
        c = self.base[b].circle
        j = (k - 1) * self.bc[c] + self.pos[b]
        return self.extra[c][j // SERIAL] + f"{(j % SERIAL * _MULT + 12345) % SERIAL:06d}"

    def imsi(self, idx: int) -> str:
        if idx < self.B:
            return self.base[idx].imsi
        return "40499" + f"{(idx * 7 + 3) % 10**10:010d}"  # 型の IMSI は 40499 で始まらない

    def imei(self, idx: int) -> str:
        if idx < self.B:
            return self.base[idx].imei
        body = "86" + f"{idx // SERIAL % SERIAL:06d}" + f"{idx % SERIAL:06d}"
        return body + luhn_check_digit(body)

    def sub(self, idx: int):
        """加入者1人。型そのもの(k = 0)は型の Subscriber、写しは SubView。"""
        if idx < self.B:
            return self.base[idx]
        b = self.base[idx % self.B]
        v = SubView()
        v.idx, v.base = idx, b
        v.msisdn, v.imsi, v.imei = self.msisdn(idx), self.imsi(idx), self.imei(idx)
        v.circle, v.tariff_id, v.home_cluster, v.cells = b.circle, b.tariff_id, b.home_cluster, b.cells
        v.activity, v.mix, v.roam_p = b.activity, b.mix, b.roam_p
        v.preferred_channel, v.monthly, v.status, v.activation_date = b.preferred_channel, b.monthly, b.status, b.activation_date
        return v

    def ledger_row(self, idx: int) -> list:
        """台帳(subscribers.csv)の1行。写しの氏名・住所・身分証などは idx から作る(本物らしい形の合成)。"""
        b = self.base[idx % self.B]
        if idx < self.B:
            s = b
            return [s.msisdn, s.imsi, s.imei, s.account_no, s.name, s.address, s.id_doc_no, s.circle, s.tariff_id,
                    s.activation_date, s.status, s.email, s.segment, s.preferred_channel, s.src_ref]
        h = (idx * 2654435761) % 2**32
        name = f"{FIRST_NAMES[h % len(FIRST_NAMES)]} {LAST_NAMES[(h >> 8) % len(LAST_NAMES)]}"
        city = self.world.circle_by_code[b.circle].city
        address = f"{h % 480 + 1}, {STREETS[(h >> 4) % len(STREETS)]}, {city}-{(h >> 12) % 60 + 1}, PIN {110000 + h % 745000}"
        id_doc = f"1{idx:011d}"  # Aadhaar の形(12桁)。型の身分証は 2〜9 で始まるので重ならない
        email = f"{name.lower().replace(' ', '.')}.{idx}@mail.example"
        return [self.msisdn(idx), self.imsi(idx), self.imei(idx), f"PPB{idx:010d}", name, address, id_doc, b.circle,
                b.tariff_id, b.activation_date, b.status, email, b.segment, b.preferred_channel,
                f"{b.src_ref}-{idx // self.B}"]

    def opening(self, idx: int) -> int:
        """期間の始まりの残高(パイサ)。型の残高は generate が決める。写しは idx から。"""
        return ((idx * 2654435761) % 146 + 5) * 100

    def number_series(self) -> list[tuple[str, str]]:
        out = [(p, c.code) for c in self.world.circles for p in c.prefixes]
        out += [(p, c) for c, ps in self.extra.items() for p in ps]
        return out


def element_replicas(world: World, replicas: int) -> list[NetworkElement]:
    """装置の一覧。中継の装置(ファイルを出すもの)は R 台ずつの写しを持つ。写し 0 は元の名前のまま。"""
    out = []
    for e in world.elements:
        out.append(e)
        if not e.fmt:
            continue
        label, _, rest = e.host.partition(".")
        _, _, c, d = e.ip.split(".")
        for r in range(1, replicas):
            out.append(dataclasses.replace(
                e, host=f"{label}-r{r}.{rest}", ip=f"10.{100 + r}.{c}.{d}", code=f"{e.code}{r:X}",
            ))
    return out


def replica_label(label: str, r: int) -> str:
    return label if r == 0 else f"{label}-r{r}"


__all__ = ["Population", "SubView", "Subscriber", "element_replicas", "replica_label", "SERIAL"]
