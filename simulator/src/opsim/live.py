"""ずっと動き続ける通信会社の代わり。

    python -m opsim.live --bootstrap kafka:9092 --ocs http://ocs:8090 --inbox /inbox          # 受ける側の VM の上
    python -m opsim.live --bootstrap 10.0.0.4:29092 --ocs http://10.0.0.4:8090 --workers 4 \
        --inbox sftp://opsim@10.0.0.4:2222/inbox --inbox-key ~/.ssh/sender                    # 別の VM(sender-vm.sh)

`opsim.generate` が作った世界(加入者、装置、料金表、相手先)の続きを、壁時計の「いま」の時刻で作り続ける。
世界は manifest の種と倍率から `build_world` で作り直すので、データセットと同じもの。

届け方は本物に合わせる(`docs/contracts.md` 4章):
- 利用記録と精算は、ファイルとして受け取る側の inbox(`--inbox`)に置く(`opsim.landing`)。拾って取り込みに渡すのは
  受け取る側(`racopilot.collector`)。
- チャージとログは、1件ずつ Kafka の `op.recharge` `op.log` に流す。

- 量: 1日の波はミラノの集計(`data/derived/milano_pattern.json`)。加入者のクラスタと種類(音声・SMS・データ)
  ごとに、週の中の時間(インド時間)の活動量に比例させる。`--peak-rate` は週でいちばん多い時間の毎秒の件数。
  `--max` は待たずに作れるだけ作る(時刻はすべて「いま」)。
- 利用記録: 装置ごとに開いたファイルに入れ、区切り(ゲートウェイ10分、ほか60分)が終わるか、1ファイルの件数
  (`--file-records`、既定200)に達したら閉じる。区切りで閉じたファイルは 20〜90 秒後に inbox に置く(データセットと同じ)。
  連番と record_id は装置ごとに、データセット(と前回の続き)から通しで振る。
- 料金: OCS の代役の「いま有効な版」(`--ocs`、10秒ごとに読み直す)で計算する。タリフ文書の料金と違えば
  取りすぎのラベルを付ける(何のラベルかは、その料金を変えた障害。データセットのインシデント1の悪い版が有効なままなら
  `INC-GT-1`)。`--ocs` が無ければ文書どおり。
- 残高: 加入者ごとに OCS の初期残高(`ocs_seed.json`、データセットの終わりの残高)から続ける。足りなくなる利用の
  少し前にチャージが入り、それとは別に習慣のチャージがある。残高の連続はデータセットからつながる。
- ログ: ファイルを閉じた記録、料金設定の版の変化(OCS で版が変わったのを見たとき)、相手先との同期(6時間ごと)、
  ふだんの雑音(心拍、資格情報の混ざった行など)。
- 精算: 相手先ごと・利用日ごとに、相手先が数えた件数と金額を、翌日 02:00 UTC に inbox に置く。
- 障害: `opsim.inject` が状態の場所に書いた指示を1秒ごとに読み、起こしたり止めたりする。起こしたこと・
  止めたこと・当たったファイルは評価専用のトピック `eval.label` に書く(検知の側は読まない)。

状態(連番、残高、精算の途中、障害の状態)は `--state` の場所に10秒ごとに書き、起動し直すと続きから作る。
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import multiprocessing as mp
import os
import random
import signal
import sys
import time
from array import array
from bisect import bisect
from collections import deque
from heapq import heappop, heappush
from pathlib import Path

from . import formats as fmt
from .balance import DENOMS, Recharge
from .common import (
    DAY,
    DAYS,
    END_DATE,
    SETTLEMENT_DELAY_S,
    money,
    resolve,
    sub_rng,
    to_epoch,
    to_paise,
    ts,
    window,
    ymd,
)
from .emit import JsonlSink, KafkaSink, ensure_topics
from .incidents import FRAUD_CLUSTER
from .landing import open_inbox
from .logs import Noise, build_secrets
from .pattern import HOURS, load_pattern
from .population import Population, element_replicas, replica_label
from .usage import IST_OFFSET, MIN_GAP, Rec, UFile, draw_quantity, file_lines
from .world import NetworkElement, Subscriber, World, build_world

OP_TOPICS = ("op.recharge", "op.log")  # 1件ずつ流すもの。利用記録と精算はファイルで inbox に置く
EVAL_TOPIC = "eval.label"
CONTROL_FILE = "injections.json"
OCS_REFRESH_S = 10
STATE_EVERY_S = 10
CATCH_UP_STEP = 60  # 埋める時の1歩(秒)
PARTNER_SYNC_S = 6 * 3600
PARTNER_SYNC_FAILED_S = 2 * 3600
UNKNOWN_RATING = "OCS-CONF"  # 料金設定が文書と違うのに、どの障害のせいか分からない記録のラベル
_KIND_SERVICE = {"voice": "call", "sms": "sms", "data": "internet", "roaming": "internet"}


# ---------------------------------------------------------------- 世界


def load_world(data_dir: Path, raw_dir: Path, derived_dir: Path):
    """データセットと同じ世界と、その続きの状態を読む。→ (world, pattern, manifest, ocs_seed, live_state)"""
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    win_start, win_end = window(END_DATE, DAYS)
    pattern = load_pattern(raw_dir, derived_dir)
    world = build_world(manifest["seed"], manifest["scale"], raw_dir, pattern, win_start, win_end)
    ocs_seed = json.loads((data_dir / "ocs_seed.json").read_text(encoding="utf-8"))
    with open(data_dir / ocs_seed["subscribers_file"], encoding="utf-8") as f:
        next(f)
        first = [next(f).split(",", 1)[0] for _ in world.subscribers]
    if first != [s.msisdn for s in world.subscribers]:
        raise SystemExit(f"作り直した世界が {data_dir} の加入者と合わない(種か倍率か公開データが違う)")
    live_state = json.loads((data_dir / "live_state.json").read_text(encoding="utf-8"))
    return world, pattern, manifest, ocs_seed, live_state


def load_arrays(data_dir: Path) -> tuple[bytes, bytes]:
    """過去づくりの終わりの、加入者ごとの残高と最後に使った時刻。"""
    raw = (data_dir / "live_state.bin").read_bytes()
    return raw[: len(raw) // 2], raw[len(raw) // 2:]


class Mixer:
    """誰が、何を、いつ使うか。データセットの `baseline` と同じ分布を、時間ごとの強さに直したもの。

    (クラスタ, 種類) ごとに、加入者を「活動量 × その種類を選ぶ確からしさ」で引く。時間ごとの強さは、
    そのクラスタのミラノの区画の、その種類の週の中の形(平均で割ったもの)。
    """

    def __init__(self, world: World, pattern, subs: list[Subscriber], copies=None):
        groups: dict[tuple[str, str], tuple[array, array]] = {}
        for s in subs:
            n = copies(s.idx) if copies else 1  # この型の写しを何人受け持つか
            if s.activity <= 0 or n <= 0:
                continue
            v, m, d = s.mix
            r = s.roam_p
            for svc, p in (("voice", (1 - r) * v), ("sms", (1 - r) * m), ("data", (1 - r) * d), ("roaming", r)):
                if p <= 0:
                    continue
                idx, cum = groups.setdefault((s.home_cluster, svc), (array("i"), array("d")))
                idx.append(s.idx)
                cum.append((cum[-1] if cum else 0.0) + s.activity * p * n)
        self.cells = [(cl, svc, idx, cum) for (cl, svc), (idx, cum) in sorted(groups.items())]
        shape: dict[tuple[str, str], list[float]] = {}
        for cl, svc, _, _ in self.cells:
            kind = _KIND_SERVICE[svc]
            if (cl, kind) not in shape:
                series = pattern.series(world.cluster_area[cl], kind)
                mean = sum(series) / len(series) or 1.0
                shape[(cl, kind)] = [x / mean for x in series]
        self.by_how: list[tuple[list[float], float]] = []
        for how in range(HOURS):
            cum, tot = [], 0.0
            for cl, svc, _, scum in self.cells:
                tot += scum[-1] * shape[(cl, _KIND_SERVICE[svc])][how]
                cum.append(tot)
            self.by_how.append((cum, tot))
        self.peak = max(t for _, t in self.by_how)

    @staticmethod
    def how(t: float) -> int:
        local = int(t) + IST_OFFSET
        return ((local // DAY + 3) % 7) * 24 + (local % DAY) // 3600

    def level(self, t: float) -> float:
        """その時刻の量。週でいちばん多い時間を 1 とする。"""
        return self.by_how[self.how(t)][1] / self.peak

    def pick(self, rng: random.Random, t: float) -> tuple[int, str, int]:
        """→ (加入者, 種類, 組の番号)"""
        cum, tot = self.by_how[self.how(t)]
        ci = min(len(cum) - 1, bisect(cum, rng.random() * tot))
        return self.pick_in(rng, ci), self.cells[ci][1], ci

    def pick_in(self, rng: random.Random, ci: int) -> int:
        """同じ組(同じクラスタ・同じ種類。だから同じサークル、同じ装置)の中で、もう1人引く。"""
        _, _, idx, scum = self.cells[ci]
        return idx[min(len(idx) - 1, bisect(scum, rng.random() * scum[-1]))]


# ---------------------------------------------------------------- 障害


@dataclasses.dataclass
class Injection:
    """起こしている障害1つ。params は `opsim.inject` が書いたもの(既定値はここで決める)。"""

    id: str
    kind: str
    params: dict
    started_at: int = 0
    until: int | None = None
    targets: dict = dataclasses.field(default_factory=dict)
    counts: dict = dataclasses.field(default_factory=dict)
    status: str = "active"
    error: str = ""

    def add(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n

    def view(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "status": self.status, "params": self.params, "targets": self.targets,
            "started_at": ts(self.started_at) if self.started_at else None, "until": ts(self.until) if self.until else None,
            "counts": self.counts, "error": self.error,
        }


class LiveFile(UFile):
    """開いている(または閉じた)利用ファイル。"""

    __slots__ = ("due", "labels", "opened", "stage")

    def __init__(self, ne: NetworkElement, slot: int, opened: int):
        super().__init__(ne, slot, 0, [])
        self.stage = "both"  # 中継の欠落の起き方: both | mediation | transit
        self.due = 0  # 届ける時刻
        self.labels: set[str] = set()  # このファイルに当たった障害
        self.opened = opened


# ---------------------------------------------------------------- 本体


class Operator:
    def __init__(
        self,
        world: World,
        pattern,
        sink,
        inbox,
        *,
        world_seed: int,
        pop: Population | None = None,
        state: dict | None = None,
        arrays: tuple | None = None,
        state_dir: Path | None = None,
        peak_rate: float = 50.0,
        file_records: int = 200,
        shard: int = 0,
        shards: int = 1,
        ocs=None,
        book: list[dict] | None = None,
        tariff_label: dict[str, str] | None = None,
        opening: dict[int, int] | None = None,
        schedule: list[dict] | None = None,
        plan_199: dict | None = None,
        retention: dict[str, int] | None = None,
        recorder=None,
        release_lag: int = 0,
        habit_per_day: float = 0.05,
        log_ratio: float = 0.03,
        seed: int | None = None,
    ):
        """state は続きの状態(過去14日の終わりの状態など)。state_dir に状態があれば、そちらを使う。

        book は料金設定の版の履歴(OCS の初期状態と同じもの)。OCS が無いとき(過去を作るとき)、時刻に合わせて版を替える。
        schedule は決まった時刻に起こす障害、recorder は正解を作るための控え(過去を作るときだけ)。
        release_lag 秒より前のメッセージだけを送る(過去を作るとき、チャージとログを時刻の順に書くため)。
        """
        self.world, self.sink, self.inbox, self.ocs = world, sink, inbox, ocs
        self.rec = recorder
        self.release_lag = release_lag
        self.schedule = sorted(schedule or [], key=lambda i: i["start"])
        self.plan_199 = dict(plan_199) if plan_199 else None
        self.retention = retention or {}
        # 段取りした読み直し(過去のインシデント3)の範囲。当たる記録は、使った時点で2回分を引く
        # (二重に引かれた分も、残高の通し計算が使った時刻で合うように)。
        self.planned_dups = {
            lab: tuple(w) for i in self.schedule if i["kind"] == "duplicate" and i["params"].get("once")
            for lab, w in i["params"]["windows"].items()
        }
        self.state_dir = state_dir
        self.peak_rate = peak_rate
        self.file_records = file_records
        self.habit_per_day, self.log_ratio = habit_per_day, log_ratio
        self.rng = random.Random(seed)
        # 加入者と装置の写し。プロセス shard(shards 個のうち)は、写しの番号 k が k % shards == shard の加入者と、
        # r % shards == shard の装置の写しを受け持つ(population.py)
        self.pop = pop or Population(world)
        if self.pop.R % shards:
            raise ValueError(f"プロセスの数 {shards} は、装置の写しの数 {self.pop.R} を割り切ること")
        self.shard, self.shards = shard, shards
        self.B = self.pop.B
        self.mixer = Mixer(world, pattern, world.subscribers, lambda b: self.pop.owned(b, shard, shards))
        self.elements: dict[str, NetworkElement] = {e.label: e for e in element_replicas(world, self.pop.R)}
        self.by_host = {e.host: e for e in self.elements.values()}
        self.world_labels = {e.label for e in world.elements}
        R = self.pop.R
        inst = lambda e: [self.elements[replica_label(e.label, r)] for r in range(R)]  # noqa: E731
        self.gw = {c: inst(e) for e in world.elements_of("data-gateway") for c in e.circles}
        self.msc = {c: inst(e) for e in world.elements_of("voice-mediation") for c in e.circles}
        self.smsc = inst(world.elements_of("sms-mediation")[0])
        self.roam = inst(world.elements_of("roaming-mediation")[0])
        self.cfg_ne = world.elements_of("config-release")[0]
        self.leader = shard == 0  # 障害の始め・止め、OCS への書き込み、相手先との同期、精算の取りまとめを受け持つ
        self.partners = world.partners
        self.partner_cum = []
        acc = 0.0
        for p in self.partners:
            acc += p.weight
            self.partner_cum.append(acc)
        self.noise = Noise(world, build_secrets(sub_rng(world_seed, "secrets")))
        habit_w, acc = array("d"), 0.0
        self.habit_idx = array("i")
        for s in world.subscribers:
            if s.status != "suspended" and self.pop.owned(s.idx, shard, shards):
                acc += (0.3 + s.activity) * self.pop.owned(s.idx, shard, shards)
                habit_w.append(acc)
                self.habit_idx.append(s.idx)
        self.habit_cum = habit_w
        # 習慣のチャージ: 加入者1人あたり1日 habit_per_day 回(課題文: 5,000 万人で1日 400 万件ほど)
        active = sum(1 for s in world.subscribers if s.status != "suspended") / self.B
        self.habit_rate = self.habit_per_day * active * self.pop.N / shards / 86400  # 1秒あたり
        self.doc_rates = {t.tariff_id: (t.rates, t.zero_rated) for t in world.tariffs}
        self.rates = dict(self.doc_rates)  # いま有効な料金(OCS か、版の履歴から)
        self.active_version: dict[str, int] = {}
        self.book = _Book(book or [])
        self.tariff_label = dict(tariff_label or {})

        # 状態
        self.seq: dict[str, int] = {}
        self.counter: dict[str, int] = {}
        self.last_created: dict[str, int] = {}
        self.recharge_no = 0
        self.log_no = 0
        # 受け持つ加入者の残高と、最後に使った時刻(配列。添字は local(idx))
        size = self.pop.local_size(shards)
        if arrays is not None:
            self.bal, self.last = self._take_arrays(*arrays)
        else:
            self.bal = array("q", bytes(8 * size))
            self.last = array("q", bytes(8 * size))
            opening = opening or {}
            for li in range(size):
                idx = self._idx(li)
                if idx < self.pop.N:
                    self.bal[li] = opening[idx] if idx in opening else self.pop.opening(idx)
        self.settle: dict[tuple[str, int], dict[str, list]] = {}  # (相手先, 利用日) → rg → [件数, 金額, 当たった障害]
        self.settle_day = 0  # 複数のプロセスのとき: どの利用日まで控えを書いた(取りまとめた)か
        self.next_sync: dict[str, int] = {}
        self.injections: dict[str, Injection] = {}
        self.active: dict[str, list[Injection]] = {}  # 種類 → 起きている障害

        # 動いている間だけのもの
        self.open: dict[str, LiveFile] = {}
        self.outq: dict[str, deque[LiveFile]] = {}
        self.history: dict[str, deque[LiveFile]] = {}
        self.copies: list = []  # (作る時刻, 番号, 元のファイル, 障害)
        self.copy_no = 0
        self.unstalled: dict[str, int] = {}  # 装置 → 止まり(stall)が解けた時刻
        self.ours: dict[tuple[str, int], dict[str, list]] = {}  # 精算の突き合わせの控え: こちらに届いた件数と金額
        self.timed: list = []  # (時刻, 番号, トピック, キー, line_no, 値)
        self.timed_no = 0
        self.gap_after: dict[str, set[str]] = {}  # 装置 → 次のファイルに連番の飛びとして見える障害
        self.carry = {"usage": 0.0, "habit": 0.0, "noise": 0.0}
        self.fraud_carry: dict[str, float] = {}
        self.stats = {t: 0 for t in OP_TOPICS + (EVAL_TOPIC,)} | {"usage_files": 0, "settlement_files": 0}
        self.records = 0
        self.skipped = 0  # 使ったばかりの人しか引けず、作らなかった利用
        self.gen_until: float | None = None
        self.now = 0
        self.control_mtime = 0.0
        self.control_checked = 0.0
        self.last_state = 0.0
        self.last_ocs = 0.0
        saved = self._state_path() if state_dir is not None else None
        if saved is not None and saved.exists():
            self._load_state(json.loads(saved.read_text(encoding="utf-8")))
            raw = self._arrays_path().read_bytes()
            half = len(raw) // 2
            self.bal, self.last = self._take_arrays(raw[:half], raw[half:])
        elif state is not None:
            self._load_state(state)

    # ------------------------------------------------------------ 状態

    # ---- 受け持つ加入者の添字

    def _idx(self, li: int) -> int:
        """配列の添字 → 加入者の番号"""
        B = self.B
        return ((li // B) * self.shards + self.shard) * B + li % B

    def _li(self, idx: int) -> int:
        """加入者の番号 → 配列の添字"""
        B = self.B
        return (idx // B // self.shards) * B + idx % B

    def copy_of(self, b: int) -> int:
        """型 b の、受け持つ写しを1人引く。"""
        n = self.pop.owned(b, self.shard, self.shards)
        k = self.shard + self.shards * (self.rng.randrange(n) if n > 1 else 0)
        return b + self.B * k

    def _take_arrays(self, bal: bytes, last: bytes) -> tuple[array, array]:
        """残高と最後に使った時刻の配列。1つのプロセスで作った配列(過去づくりの終わり)なら、受け持ちの分を切り出す。"""
        out = []
        size = self.pop.local_size(self.shards)
        for raw in (bal, last):
            a = array("q")
            a.frombytes(raw)
            if len(a) != size:
                if len(a) != self.pop.local_size(1):
                    raise ValueError("残高の配列の大きさが、加入者の数と合わない")
                B, S = self.B, self.shards
                mine = array("q", bytes(8 * size))
                for j in range(size // B):  # 写し k = j*S + s の B 人ずつが、続いて並んでいる
                    k = j * S + self.shard
                    if (k + 1) * B <= len(a):
                        mine[j * B:(j + 1) * B] = a[k * B:(k + 1) * B]
                    elif k * B < len(a):
                        mine[j * B:j * B + len(a) - k * B] = a[k * B:]
                a = mine
            out.append(a)
        return out[0], out[1]

    @property
    def tag(self) -> str:
        return f"-s{self.shard}" if self.shards > 1 else ""

    @property
    def status_file(self) -> str:
        return f"status{self.tag}.json"

    def _state_path(self) -> Path:
        return self.state_dir / f"state{self.tag}.json"

    def _arrays_path(self) -> Path:
        return self.state_dir / f"state{self.tag}.bin"

    def _load_state(self, st: dict) -> None:
        self.seq.update(st["seq"])
        self.counter.update(st["counter"])
        self.last_created.update(st["last_created"])
        self.recharge_no, self.log_no = st["recharge_no"], st["log_no"]
        if self.leader or st.get("shards", 1) == self.shards:  # 1つのプロセスの状態を分けるとき、精算と同期は 0 が持つ
            self.settle = {(k.split("|")[0], int(k.split("|")[1])): v for k, v in st["settle"].items()}
            self.ours = {(k.split("|")[0], int(k.split("|")[1])): v for k, v in st.get("ours", {}).items()}
            self.next_sync = st["next_sync"]
        self.settle_day = st.get("settle_day", 0)
        self.tariff_label.update(st.get("tariff_label", {}))
        self.gen_until = st.get("time")
        self.carry.update(st.get("carry", {}))
        for d in st["injections"]:
            inj = Injection(**d)
            self.injections[inj.id] = inj
        self.reindex()

    def reindex(self) -> None:
        self.active = {}
        for i in self.injections.values():
            if i.status == "active":
                self.active.setdefault(i.kind, []).append(i)

    def state(self) -> dict:
        """続きを作るのに要る状態。time はどこまで作ったか(この時刻より前の利用は、もう作ってある)。"""
        return {
            "time": self.gen_until, "seq": self.seq, "counter": self.counter, "last_created": self.last_created,
            "recharge_no": self.recharge_no, "log_no": self.log_no,
            "subscribers": self.pop.N, "replicas": self.pop.R, "shard": self.shard, "shards": self.shards,
            "settle": {f"{p}|{d}": v for (p, d), v in self.settle.items()},
            "ours": {f"{p}|{d}": v for (p, d), v in self.ours.items()},
            "next_sync": self.next_sync, "settle_day": self.settle_day, "tariff_label": self.tariff_label, "carry": self.carry,
            "injections": [dataclasses.asdict(i) for i in self.injections.values()],
        }

    def save_state(self) -> None:
        if self.state_dir is None:
            return
        _atomic_write_bytes(self._arrays_path(), self.bal.tobytes() + self.last.tobytes())
        _atomic_write(self._state_path(), self.state())
        _atomic_write(self.state_dir / self.status_file, {i.id: i.view() for i in self.injections.values()})

    # ------------------------------------------------------------ 送る

    def send(self, when: int, topic: str, key: str, line_no: int, value: str) -> None:
        self.sink.send(when, topic, key, line_no, value)
        self.stats[topic] += 1

    def later(self, when: int, topic: str, key: str, line_no: int, value: str) -> None:
        self.timed_no += 1
        heappush(self.timed, (when, self.timed_no, topic, key, line_no, value))

    def log(self, when: int, ne: NetworkElement, level: str, comp: str, event: str, attrs: dict, msg: str) -> None:
        self.log_no += 1
        self.later(when, "op.log", ne.host, self.log_no, fmt.log_line(ts(when), ne.host, ne.ip, level, comp, event, attrs, msg))

    def label(self, when: int, key: str, value: dict) -> None:
        self.send(when, EVAL_TOPIC, key, 1, json.dumps(value, ensure_ascii=False, sort_keys=True))

    # ------------------------------------------------------------ 1回の見回り

    def step(self, now: float | None = None) -> None:
        """いまの時刻まで作って送る。

        決まった時刻の出来事(料金設定の版の切り替え、段取りした障害の始まりと終わり)をまたぐときは、
        その時刻で区切って作る(出来事の前の利用と後の利用が混ざらないように)。
        """
        now = time.time() if now is None else now
        t = int(now)
        self.now = t
        if self.state_dir is not None and now - self.control_checked >= 1:
            self.control_checked = now
            self.read_control(t)
        if self.ocs is not None and now - self.last_ocs >= OCS_REFRESH_S:
            self.refresh_rates(t)
            self.last_ocs = now
        if self.gen_until is None:
            self.gen_until = now
        if self.book.log_from is None:
            self.book.log_from = int(self.gen_until)
            self.events_until(int(self.gen_until))
        while now > self.gen_until:
            edge = self.next_edge(self.gen_until, now)
            self.generate(self.gen_until, edge)
            self.gen_until = edge
            self.events_until(int(edge))
        self.close_due(t)
        self.make_copies(t)
        self.partner_sync(t)
        self.settlement(t)
        self.flush(t)
        if now - self.last_state >= STATE_EVERY_S:
            self.save_state()
            self.last_state = now

    def next_edge(self, t0: float, t1: float) -> float:
        """t0 より後、t1 まで のうち、いちばん早い決まった出来事の時刻(無ければ t1)。"""
        edge = t1
        nxt = self.book.next_after(int(t0)) if self.ocs is None else None
        if nxt is not None and t0 < nxt < edge:
            edge = nxt
        for item in self.schedule:
            for at in (item["start"], item["until"]):
                if t0 < at < edge:
                    edge = at
        for inj in [i for v in self.active.values() for i in v]:
            if inj.until is not None and t0 < inj.until < edge:
                edge = inj.until
        return edge

    def events_until(self, t: int) -> None:
        """t までに起きる決まった出来事を起こす(版の切り替え、段取りした障害、時間切れの障害)。"""
        if self.ocs is None:
            for tid, ver in self.book.released(t):
                self.rates[tid] = (ver["rates"], ver["zero_rated"])
                self.active_version[tid] = ver["config_version"]
                if ver["log"] and self.leader:
                    self.log(ver["at"], self.cfg_ne, "INFO", "charging", "TARIFF_RELEASE",
                             {"tariff": tid, "config_version": ver["config_version"], "released_by": ver["released_by"]},
                             f"charging config release {ver['change_ref']} applied: {ver['note']}")
        for item in self.schedule:
            if item["start"] <= t and item["id"] not in self.injections:
                self.start(item, item["start"])
        for inj in [i for v in self.active.values() for i in v]:
            if inj.until is not None and t >= inj.until:
                self.stop(inj, inj.until)

    # ------------------------------------------------------------ 作る

    def generate(self, t0: float, t1: float) -> None:
        """[t0, t1) の利用を作る。"""
        rng = self.rng
        self.carry["usage"] += self.peak_rate * self.mixer.level(t0) * (t1 - t0)
        n = int(self.carry["usage"])
        self.carry["usage"] -= n
        lo, hi = int(t0), max(int(t0), int(t1) - 1)  # [t0, t1) の秒
        events = []
        for _ in range(n):
            start = rng.randint(lo, hi)
            events.append((start, *self.mixer.pick(rng, start)))
        events.sort()
        vol = self.active.get("surge", []) + self.active.get("decline", [])
        for start, b, svc, ci in events:
            idx = self.free(b, ci, start)
            if idx is not None:
                self.usage_event(self.pop.sub(idx), svc, start, vol, ci=ci)
        self.fraud(t0, t1)
        # 習慣のチャージ(加入者1人あたり1日 habit_per_day 回)と、ふだんのログ(利用の件数に比例)
        self.carry["habit"] += self.habit_rate * (t1 - t0)
        k = int(self.carry["habit"])
        self.carry["habit"] -= k
        for _ in range(k):
            b = self.habit_idx[min(len(self.habit_idx) - 1, bisect(self.habit_cum, rng.random() * self.habit_cum[-1]))]
            self.habit_recharge(self.pop.sub(self.copy_of(b)), rng.randint(lo, hi))
        self.carry["noise"] += n * self.log_ratio
        k = int(self.carry["noise"])
        self.carry["noise"] -= k
        for _ in range(k):
            when = rng.randint(lo, hi)
            self.log_no += 1
            line = self.noise.line(rng, when)
            self.later(when, "op.log", line.split(" ", 2)[1].removeprefix("host="), self.log_no, line)

    def free(self, b: int, ci: int, start: int) -> int | None:
        """型 b の写しを1人引く。同じ加入者の利用は5秒以上あける。使ったばかりなら、同じ組の別の人に替える
        (時刻はずらさない)。"""
        for _ in range(8):
            idx = self.copy_of(b)
            if start >= self.last[self._li(idx)] + MIN_GAP:
                return idx
            b = self.mixer.pick_in(self.rng, ci)
        self.skipped += 1
        return None

    def route(self, sub: Subscriber, svc: str) -> NetworkElement:
        r = sub.idx // self.B % self.pop.R  # 装置の写し
        if svc == "data":
            return self.gw[sub.circle][r]
        if svc == "voice":
            return self.msc[sub.circle][r]
        if svc == "sms":
            return self.smsc[r]
        return self.roam[r]

    def usage_event(self, sub: Subscriber, svc: str, start: int, vol: list, label: str = "", ci: int = -1) -> None:
        rng = self.rng
        ne = self.route(sub, svc)
        if vol and not label:
            mult = 1.0
            hit = []
            for inj in vol:
                if _matches(inj, ne.label, svc, sub):
                    f = inj.params["factor"] if inj.kind == "surge" else max(
                        0.0, 1.0 - inj.params["per_hour"] * (start - inj.started_at) / 3600
                    )
                    mult *= f
                    hit.append(inj)
            if hit:
                if mult < 1.0 and rng.random() >= mult:
                    for inj in hit:
                        inj.add("records_absent")
                    return
                extra = mult - 1.0
                while extra > 0 and (extra >= 1 or rng.random() < extra):
                    extra -= 1
                    other = self.free(self.mixer.pick_in(rng, ci), ci, start)
                    if other is not None:
                        self.usage_event(self.pop.sub(other), svc, start, vol, hit[0].id, ci)
        if svc == "roaming":
            r = rng.random()
            rg = "roam-data" if r < 0.60 else ("roam-voice" if r < 0.88 else "roam-sms")
            p = self.partners[min(len(self.partners) - 1, bisect(self.partner_cum, rng.random() * self.partner_cum[-1]))]
            cell, pid = rng.choice(p.cells), p.partner_id
        else:
            if svc == "voice":
                rg = "local" if rng.random() < 0.75 else "std"
            elif svc == "sms":
                rg = "sms"
            else:
                r = rng.random()
                rg = "default" if r < 0.70 else ("zr-social" if r < 0.92 else "zr-edu")
            r = rng.random()
            cell, pid = sub.cells[0 if r < 0.70 else (1 if r < 0.85 else 2)], ""
        rec = Rec(sub, svc, rg, start, draw_quantity(rng, rg), cell, pid)
        if label:
            rec.gt = label
            self.injections[label].add("records_labelled")
        self.place(rec, ne)

    def fraud(self, t0: float, t1: float) -> None:
        """0円の不正: 選んだ回線が zr-social を1回あたり数 GB 流す。zero-rated でないタリフでも 0 円。"""
        for inj in self.active.get("fraud", []):
            for idx in inj.targets["subscriber_idx"]:
                if idx >= self.pop.N or idx // self.B % self.shards != self.shard:
                    continue  # ほかのプロセスが受け持つ回線
                sub = self.pop.sub(idx)
                key = f"{inj.id}/{idx}"
                if key not in self.fraud_carry:  # 回線ごとに積み始めをばらす(全部の回線の1回目が同じ頃にならないように)
                    self.fraud_carry[key] = self.rng.random()
                self.fraud_carry[key] += inj.params["per_hour"] * (t1 - t0) / 3600
                while self.fraud_carry[key] >= 1:
                    self.fraud_carry[key] -= 1
                    start = self.rng.randint(int(t0), max(int(t0), int(t1) - 1))
                    qty = max(500_000, int(self.rng.lognormvariate(15.07, 0.4)))  # 中央値 約3.5GB
                    rec = Rec(sub, "data", "zr-social", start, qty, self.rng.choice(self.world.cluster_cells[inj.targets["cluster"]]))
                    rec.gt = inj.id
                    self.place(rec, self.route(sub, "data"), zero=True)
                    inj.add("records_labelled")
                    inj.add("amount_under_paise", rec.expected)

    def place(self, rec: Rec, ne: NetworkElement, zero: bool = False) -> None:
        """課金し、残高を動かし、装置の開いたファイルに入れる。"""
        sub = rec.sub
        li = self._li(sub.idx)
        last = self.last[li]
        if rec.start < last + MIN_GAP:
            rec.start = last + MIN_GAP + self.rng.randrange(20)
        # 相手先の障害: 届かない記録、未課金の記録
        pinj = None
        if rec.partner:
            pinj = next((i for i in self.active.get("partner-gap", ()) if i.targets["partner_id"] == rec.partner), None)
        if self.plan_199 is not None and not rec.gt:
            self._maybe_199(rec, ne)
        rates, zr = self.rates[rec.tariff] if self.ocs is not None or not self.book else self.book.at(rec.tariff, rec.start)
        doc_rates, doc_zr = self.doc_rates[rec.tariff]
        rec.expected = 0 if rec.rg in doc_zr else -(-rec.qty // doc_rates[rec.rg][0]) * doc_rates[rec.rg][1]
        if zero:
            rec.rated = 0
        else:
            rec.rated = 0 if rec.rg in zr else -(-rec.qty // rates[rec.rg][0]) * rates[rec.rg][1]
            if rec.rated != rec.expected and not rec.gt:
                rec.gt = self.tariff_label.get(rec.tariff, UNKNOWN_RATING)
                inj = self.injections.get(rec.gt)
                if inj is not None:
                    inj.add("records_labelled")
                    inj.add("amount_over_paise", rec.rated - rec.expected)
        if pinj is not None:
            if self.rng.random() < pinj.params["missing"]:
                rec.state = "missing"
                rec.rated = None
                pinj.add("records_absent")
                pinj.add("amount_under_paise", rec.expected)
                self._settle_add(rec, pinj.id)
                if self.rec is not None:
                    self.rec.missing(rec, pinj.id)
                self.last[li] = rec.start
                return
            if pinj.params["unrated"]:
                rec.rated = None
                rec.gt = pinj.id
                pinj.add("records_labelled")
                pinj.add("amount_under_paise", rec.expected)
        f = self.open_file(ne, rec.start)
        if f.lost:
            rec.state = "dropped"
        else:
            for inj in self.active.get("drop", ()):
                if inj.targets["element"] == ne.label and not rec.gt:
                    if self.rng.random() < inj.params["fraction"]:
                        rec.state = "dropped"
                        f.labels.add(inj.id)
                        f.stage = inj.params["stage"]
                        inj.add("records_absent")
                        inj.add("amount_under_paise", rec.expected)
                    break
        if rec.state == "ok" and rec.rated:
            w = self.planned_dups.get(ne.label) if self.planned_dups else None
            self.charge(sub, rec, rec.rated * (2 if w and w[0] <= rec.start < w[1] else 1))
        else:
            self.last[li] = max(last, rec.start)
        rec.ne = ne
        f.recs.append(rec)
        self.records += 1
        if len(f.recs) >= self.file_records:
            self.close(f, self.now + self.rng.randint(2, 10))

    def _maybe_199(self, rec: Rec, ne: NetworkElement) -> None:
        """段取りどおり、ちょうど 199.00 になる量の記録を1件作る(読み直しで二重になる時間帯の、ゲートウェイの記録)。"""
        p = self.plan_199
        if ne.label != p["element"] or not p["from"] + 1800 <= rec.start < p["to"]:
            return
        t = self.world.tariff_by_id[rec.tariff]
        if rec.rg in t.zero_rated:
            return
        unit_size, price = t.rates[rec.rg]
        if 19900 % price or 19900 // price > 4096:
            return
        rec.qty = (19900 // price - 1) * unit_size + self.rng.randint(1, unit_size)
        self.plan_199 = None
        if self.rec is not None:
            self.rec.special_199(rec)

    def charge(self, sub: Subscriber, rec: Rec, amount: int) -> None:
        li = self._li(sub.idx)
        bal = self.bal[li]
        last = self.last[li]
        if bal < amount:
            need = amount - bal
            top = next((d for d in DENOMS if d >= need), -(-need // 10000) * 10000)
            if rec.start <= last + 1:
                rec.start = last + 2
            rt = self.rng.randint(max(last + 1, rec.start - 1800), rec.start - 1)
            self.recharge(sub, rt, top, self._channel(sub))
            bal = self.bal[li]
        self.bal[li] = bal - amount
        self.last[li] = rec.start

    def habit_recharge(self, sub: Subscriber, t: int) -> None:
        li = self._li(sub.idx)
        t = max(t, self.last[li] + 1)
        centre = 3 + min(6, int(sub.monthly // 15))
        amount = DENOMS[max(0, min(len(DENOMS) - 1, centre + self.rng.randint(-3, 2)))]
        self.recharge(sub, t, amount, self._channel(sub))
        self.last[li] = t

    def _channel(self, sub: Subscriber) -> str:
        if self.rng.random() < 0.7:
            return sub.preferred_channel
        return self.rng.choice(["retail", "wallet", "partner"])

    def recharge(self, sub: Subscriber, t: int, amount: int, channel: str) -> None:
        li = self._li(sub.idx)
        before = self.bal[li]
        after = before + amount
        self.bal[li] = after
        self.recharge_no += 1
        rid = f"RCH{self.shard:X}{ymd(t)[2:]}{self.recharge_no:08d}" if self.shards > 1 else f"RCH{ymd(t)[2:]}{self.recharge_no:07d}"
        value = (
            f'{{"recharge_id":"{rid}","msisdn":"{sub.msisdn}","channel":"{channel}","amount":{money(amount)},'
            f'"balance_before":{money(before)},"balance_after":{money(after)},"timestamp":"{ts(t)}"}}'
        )
        self.later(t, "op.recharge", sub.msisdn, self.recharge_no, value)
        if self.rec is not None:
            self.rec.recharge(Recharge(sub, t, channel, amount, before, after, rid))

    # ------------------------------------------------------------ ファイル

    def open_file(self, ne: NetworkElement, start: int) -> LiveFile:
        slot = start // ne.rotation_s * ne.rotation_s
        f = self.open.get(ne.host)
        if f is not None and f.slot < slot:
            self.close(f, f.slot + ne.rotation_s + self.rng.randint(20, 90))
            f = None
        if f is None:
            f = LiveFile(ne, slot, start)
            for inj in self.active.get("drop", ()):
                if inj.targets["element"] == ne.label and self.rng.random() < inj.params["lost_files"]:
                    f.lost = True
                    f.labels.add(inj.id)
                    inj.add("files_lost")
            self.open[ne.host] = f
        return f

    def close_due(self, t: int) -> None:
        for host, f in list(self.open.items()):
            if f.slot + f.ne.rotation_s <= t:
                self.close(f, f.slot + f.ne.rotation_s + self.rng.randint(20, 90))

    def close(self, f: LiveFile, created: int) -> None:
        ne = f.ne
        if self.open.get(ne.host) is f:
            del self.open[ne.host]
        label = ne.label
        created = max(created, self.last_created.get(label, 0) + 1)
        self.last_created[label] = created
        f.created = created
        self.seq[label] = self.seq.get(label, 0) + 1
        f.seq = self.seq[label]
        day = ymd(f.slot if f.copy_of is None else created)
        f.name = fmt.usage_file_name(label, day, f.seq, ne.fmt)
        f.recs.sort(key=lambda r: (r.start, r.sub.idx))
        for r in f.recs:
            self.counter[label] = self.counter.get(label, 0) + 1
            r.rid = f"{ne.code}{day[2:]}{self.counter[label]:09d}"
        present = len(f.present)
        f.records_in = len(f.recs)
        f.declared = present if f.stage == "mediation" else len(f.recs)
        when = created + self.rng.randint(1, 3)
        if f.lost:
            self.log(when, ne, "ERROR", "mediation", "COLLECT_TIMEOUT", {"seq": f.seq, "retries": 3},
                     "collection from network element timed out, output file not written")
            for inj_id in sorted(f.labels):
                self.injections[inj_id].add("records_absent", len(f.recs))
                self.injections[inj_id].add("amount_under_paise", sum(r.expected for r in f.recs))
                self.gap_after.setdefault(ne.host, set()).add(inj_id)
                self._eval_file(created, inj_id, f.name)
                if self.rec is not None:
                    self.rec.lost_file(inj_id, f)
        else:
            out = f.records_in if f.stage == "transit" else present
            msg = "file closed" if f.copy_of is None else "file closed (reprocess batch)"
            if out != f.records_in:
                msg = "file closed with record loss"
            self.log(when, ne, "INFO" if out == f.records_in else "WARN", "mediation", "FILE_CLOSE",
                     {"file": f.name, "seq": f.seq, "records_in": f.records_in, "records_out": out}, msg)
            for inj_id in sorted(self.gap_after.pop(ne.host, set()) | f.labels):
                self._eval_file(created, inj_id, f.name)
            for inj_id in sorted(f.labels):
                if inj_id in self.injections:
                    self.injections[inj_id].add("files_affected")
                if self.rec is not None and present < f.records_in and f.copy_of is None:
                    self.rec.short_file(inj_id, f, out)
        for r in f.recs:
            if r.partner and f.copy_of is None:
                self._settle_add(r, r.gt if r.gt in self.injections else "")
                if r.state == "ok" and not f.lost:
                    cell = self.ours.setdefault((r.partner, r.start // DAY * DAY), {}).setdefault(r.rg, [0, 0])
                    cell[0] += 1
                    cell[1] += r.rated or 0
            if self.rec is not None:
                if r.state == "dropped":
                    self.rec.dropped(r, sorted(f.labels))
                elif r.gt and not f.lost:
                    self.rec.labelled(r, f)
            if r.rated is None and r.state == "ok" and r.gt and self.rng.random() < 0.7:
                self.log(r.start + self.rng.randint(2, 40), self.cfg_charging(), "ERROR", "charging", "RATING_ERROR",
                         {"record": r.rid, "reason": "PARTNER_RATE_NOT_FOUND"},
                         f"no rate for partner {r.partner} rating group {r.rg}, record forwarded unrated")
        extra = 0
        for inj in self.active.get("delay", ()):
            if _element_hit(inj, ne.label):
                extra = max(extra, int(float(inj.params["minutes"]) * 60))
        f.due = created + extra
        self.outq.setdefault(ne.host, deque()).append(f)
        if f.copy_of is None and not f.lost:
            # 読み直しのために、装置ごとに決めた秒数ぶん(既定 1 時間)の閉じたファイルを残す
            hist = self.history.setdefault(ne.host, deque())
            hist.append(f)
            keep = self.retention.get(ne.label, 3600)
            while hist and hist[0].created < created - keep:
                hist.popleft()
            for inj in self.active.get("duplicate", ()):
                if ne.label in inj.targets["elements"] and not inj.params.get("once"):
                    self._copy_later(created + self.rng.randint(30, 120), f, inj.id)

    def _copy_later(self, when: int, f: LiveFile, inj_id: str) -> None:
        self.copy_no += 1
        heappush(self.copies, (when, self.copy_no, f, inj_id))

    def cfg_charging(self) -> NetworkElement:
        return self.rng.choice(self.world.elements_of("charging"))

    def make_copies(self, t: int) -> None:
        while self.copies and self.copies[0][0] <= t:
            when, _, orig, inj_id = heappop(self.copies)
            self.copy_file(orig, when, inj_id)

    def copy_file(self, orig: LiveFile, when: int, inj_id: str) -> None:
        inj = self.injections[inj_id]
        clones = []
        for r in orig.present:
            c = Rec(r.sub, r.service, r.rg, r.start, r.qty, r.cell, r.partner)
            c.tariff, c.rated, c.expected, c.ne, c.gt = r.tariff, r.rated, r.expected, r.ne, inj_id
            clones.append(c)
            if c.rated:
                if not inj.params.get("once"):  # 段取りした読み直しは、使った時点で引いてある
                    self.bal[self._li(c.sub.idx)] -= c.rated  # 二重に引かれる
                inj.add("amount_over_paise", c.rated)
        inj.add("records_labelled", len(clones))
        inj.add("files_affected")
        nf = LiveFile(orig.ne, orig.slot, when)
        nf.recs = clones
        nf.copy_of = orig
        nf.labels.add(inj_id)
        self.close(nf, when)
        self._eval_file(when, inj_id, nf.name)
        if self.rec is not None:
            self.rec.dup_file(orig, nf)

    # ------------------------------------------------------------ 送り出し

    def flush(self, t: int, force: bool = False) -> None:
        """届ける時刻が来たものを送る。force なら全部(届ける時刻がまだなら、その時刻を付けて)。"""
        stalled = {lab for i in self.active.get("stall", ()) for lab in i.targets["elements"]}
        for host, q in self.outq.items():
            if self.by_host[host].label in stalled and not force:
                continue
            while q and (force or q[0].due <= t):
                f = q.popleft()
                if f.lost:
                    continue
                # 届いた時刻は、本来届く時刻(埋める時も本来の時刻)。止まっていた装置の分は、止まりが解けた時刻
                arrived = max(t, f.due) if force else max(f.due, self.unstalled.get(host, 0))
                self.inbox.put("usage", f.name, file_lines(f), arrived, sub=f.ne.label)
                self.stats["usage_files"] += 1
        while self.timed and self.timed[0][0] <= t - self.release_lag:
            when, _, topic, key, line_no, value = heappop(self.timed)
            self.send(when, topic, key, line_no, value)

    def drain(self) -> None:
        """止める前に、開いているファイルを閉じて全部を送る。止まっている(stall の)装置の分も置く。"""
        t = self.now
        for f in list(self.open.values()):
            self.close(f, t)
        self.flush(t, force=True)
        while self.timed:
            when, _, topic, key, line_no, value = heappop(self.timed)
            self.send(when, topic, key, line_no, value)

    # ------------------------------------------------------------ 精算と同期

    def _settle_add(self, rec: Rec, inj_id: str) -> None:
        day = rec.start // DAY * DAY
        cell = self.settle.setdefault((rec.partner, day), {}).setdefault(rec.rg, [0, 0, []])
        cell[0] += 1
        cell[1] += rec.rated if (rec.rated is not None and rec.state == "ok") else rec.expected
        if inj_id and inj_id not in cell[2]:
            cell[2].append(inj_id)

    def settlement(self, t: int) -> None:
        """相手先の精算ファイル(相手先ごと・利用日ごと)を置く。プロセスが複数あれば、ほかのプロセスは利用日ごとの
        控え(state の settle/)を書き、プロセス 0 が全員分そろってから足し合わせて置く。"""
        if self.shards > 1 and self.state_dir is not None:
            self._settle_parts(t)
            if not self.leader:
                return
        for (pid, day) in sorted(k for k in self.settle if k[1] + SETTLEMENT_DELAY_S <= t):
            if self.shards > 1 and day > self.settle_day:
                continue  # ほかのプロセスの控えがまだそろっていない
            rows = self.settle.pop((pid, day))
            name = fmt.settlement_file_name(pid, ymd(day))
            date = ymd(day, "-")
            lines = [f"#HDR,{name},{pid},{date}"]
            lines += [f"{pid},{date},roaming,{rg},{c},{money(a)}" for rg, (c, a, _) in sorted(rows.items())]
            lines.append(f"#TRL,{name},{len(rows)}")
            self.inbox.put("settlement", name, lines, t)
            self.stats["settlement_files"] += 1
            ours = self.ours.pop((pid, day), {})
            if self.rec is not None:
                for rg, (c, a, _) in sorted(rows.items()):
                    mine = ours.get(rg, [0, 0])
                    if mine[0] != c or mine[1] != a:
                        self.rec.settlement_mismatch(name, pid, day, rg, c, a, mine[0], mine[1], t)
            for inj_id in sorted({i for c in rows.values() for i in c[2]}):
                self._eval_file(t, inj_id, name)

    def _settle_parts(self, t: int) -> None:
        d = self.state_dir / "settle"
        if not self.settle_day:  # 始めたとき: 届け時を過ぎたいちばん新しい日から、控えを書く
            self.settle_day = (t - SETTLEMENT_DELAY_S) // DAY * DAY - DAY
        due = sorted({day for _, day in self.settle if day + SETTLEMENT_DELAY_S <= t})
        if not self.leader:
            for day in due:
                part = {pid: self.settle.pop((pid, dd)) for (pid, dd) in list(self.settle) if dd == day}
                _atomic_write(d / f"{day}-s{self.shard}.json", part)
            # 利用が無かった日も、無かったと書く(プロセス 0 が待たずに済むように)
            for day in range(self.settle_day + DAY, (t - SETTLEMENT_DELAY_S) // DAY * DAY + 1, DAY):
                if not (d / f"{day}-s{self.shard}.json").exists():
                    _atomic_write(d / f"{day}-s{self.shard}.json", {})
            self.settle_day = max(self.settle_day, (t - SETTLEMENT_DELAY_S) // DAY * DAY)
            return
        for day in range(self.settle_day + DAY, (t - SETTLEMENT_DELAY_S) // DAY * DAY + 1, DAY):
            parts = [d / f"{day}-s{s}.json" for s in range(1, self.shards)]
            if not all(p.exists() for p in parts):
                break
            for p in parts:
                for pid, rows in json.loads(p.read_text(encoding="utf-8")).items():
                    mine = self.settle.setdefault((pid, day), {})
                    for rg, (c, a, labs) in rows.items():
                        cell = mine.setdefault(rg, [0, 0, []])
                        cell[0] += c
                        cell[1] += a
                        cell[2] += [x for x in labs if x not in cell[2]]
                p.unlink()
            self.settle_day = day

    def partner_sync(self, t: int) -> None:
        if not self.leader:
            return
        for p in self.partners:
            nxt = self.next_sync.get(p.partner_id)
            if nxt is None:
                self.next_sync[p.partner_id] = t + self.rng.randrange(PARTNER_SYNC_S)
                continue
            if t < nxt:
                continue
            failed = any(i.targets["partner_id"] == p.partner_id and i.params["unrated"] for i in self.active.get("partner-gap", ()))
            self.log(t, self.roam[0], "ERROR" if failed else "INFO", "mediation", "PARTNER_SYNC",
                     {"partner": p.partner_id, "status": "FAILED" if failed else "OK"},
                     "partner rate sheet sync failed: remote closed connection" if failed else "partner rate sheet in sync")
            self.next_sync[p.partner_id] = t + (PARTNER_SYNC_FAILED_S if failed else PARTNER_SYNC_S)

    # ------------------------------------------------------------ 料金(OCS)

    def refresh_rates(self, t: int) -> None:
        for tid in sorted(self.doc_rates):
            try:
                cfg = self.ocs.get(f"/tariff-config/{tid}").raise_for_status().json()
            except Exception as e:  # OCS が落ちていたら、前に読んだ料金のまま
                print(json.dumps({"warn": f"OCS を読めない: {e}"}), file=sys.stderr)
                return
            rates = {r["rating_group"]: (r["unit_size"], round(r["price_per_unit"] * 100)) for r in cfg["rates"]}
            self.rates[tid] = (rates, list(cfg.get("zero_rated_groups", [])))
            v = cfg["active_version"]
            prev = self.active_version.get(tid)
            self.active_version[tid] = v
            if prev is not None and prev != v:
                ver = next((x for x in cfg["versions"] if x["config_version"] == v), {})
                if self.leader:
                    self.log(t, self.cfg_ne, "INFO", "charging", "TARIFF_RELEASE",
                             {"tariff": tid, "config_version": v, "released_by": ver.get("released_by") or "u_relops_01"},
                             f"charging config release {ver.get('change_ref') or 'CR-' + str(v)} applied: "
                             f"{ver.get('note') or 'version change'}")
                for inj in list(self.active.get("tariff", ())):
                    if inj.targets["tariff_id"] == tid and v == inj.targets["good_version"]:
                        self.stop(inj, t, rolled_back=True)

    # ------------------------------------------------------------ 障害の指示

    def read_control(self, t: int) -> None:
        """障害の指示を読む。プロセス 0 は指示から起こし・止める。ほかのプロセスは、プロセス 0 が起こした中身
        (選んだ装置、相手先、OCS の版)をその状態のファイルから写して、同じ障害を自分の受け持ちに当てる。"""
        p = self.state_dir / (CONTROL_FILE if self.leader else "status-s0.json")
        try:
            mtime = p.stat().st_mtime
        except FileNotFoundError:
            return
        if mtime == self.control_mtime:
            return
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return
        self.control_mtime = mtime
        if self.leader:
            for item in doc.get("items", []):
                inj = self.injections.get(item["id"])
                if inj is None and not item.get("stop_requested_at"):
                    self.start(item, t)
                elif inj is not None and inj.status == "active" and item.get("stop_requested_at"):
                    self.stop(inj, t)
        else:
            for v in doc.values():
                inj = self.injections.get(v["id"])
                if inj is None and v["status"] == "active":
                    self.adopt(v, t)
                elif inj is not None and inj.status == "active" and v["status"] != "active":
                    self.stop(inj, t)
        self.save_state()

    def adopt(self, v: dict, t: int) -> None:
        """プロセス 0 が起こした障害を、このプロセスでも起こす(選び直さない)。"""
        start = to_epoch(v["started_at"]) if v.get("started_at") else t
        inj = Injection(v["id"], v["kind"], dict(v["params"]), started_at=start, targets=dict(v["targets"]))
        if v.get("until"):
            inj.until = to_epoch(v["until"])
        self.injections[inj.id] = inj
        if inj.kind == "tariff":
            self.tariff_label[inj.targets["tariff_id"]] = inj.id
            self.last_ocs = 0
        elif inj.kind == "duplicate":
            self._reprocess(inj, t, random.Random(inj.id))
        self.reindex()

    def start(self, item: dict, t: int) -> Injection:
        inj = Injection(item["id"], item["kind"], dict(item.get("params") or {}), started_at=t)
        if item.get("until"):
            inj.until = int(item["until"])
        elif item.get("minutes"):
            inj.until = t + int(float(item["minutes"]) * 60)
        self.injections[inj.id] = inj
        try:
            self._resolve(inj, t)
        except Exception as e:  # 起こせなかった(OCS が無い、名前が違う など)
            inj.status, inj.error = "failed", str(e)
            return inj
        self.reindex()
        if self.leader:
            self.label(t, inj.id, {"injection_id": inj.id, "event": "start", "kind": inj.kind, "at": ts(t),
                                   "params": inj.params, "targets": _public_targets(inj)})
        return inj

    def stop(self, inj: Injection, t: int, rolled_back: bool = False) -> None:
        if inj.kind == "tariff" and not rolled_back and self.ocs is not None and self.leader:
            cfg = self.ocs.get(f"/tariff-config/{inj.targets['tariff_id']}").raise_for_status().json()
            if cfg["active_version"] != inj.targets["good_version"]:
                self.ocs.post(f"/tariff-config/{inj.targets['tariff_id']}/rollback",
                              json={"to_version": inj.targets["good_version"]}).raise_for_status()
                self.refresh_rates(t)
        inj.status = "stopped"
        inj.targets["stopped_at"] = ts(t)
        self.reindex()
        if inj.kind == "stall":
            inj.counts["files_held"] = sum(len(q) for h, q in self.outq.items() if self.by_host[h].label in inj.targets["elements"])
            for h in self.outq:
                if self.by_host[h].label in inj.targets["elements"]:
                    self.unstalled[h] = t
        counts = dict(inj.counts)
        for k in ("amount_over_paise", "amount_under_paise"):
            if k in counts:
                counts[k.replace("_paise", "")] = counts.pop(k) / 100
        if self.leader:  # 数はプロセス 0 の分(ほかのプロセスの分は、それぞれの状態のファイルにある)
            self.label(t, inj.id, {"injection_id": inj.id, "event": "stop", "kind": inj.kind, "at": ts(t), "counts": counts,
                                   "rolled_back_by_system": rolled_back})

    def _reprocess(self, inj: Injection, t: int, rng: random.Random) -> None:
        """読み直し: windows があれば、装置ごとにその時間帯の区切りのファイル。無ければ直近 lookback 分。
        このプロセスが受け持つ装置のファイルだけ(装置の写しはプロセスごとに分かれている)。"""
        p = inj.params
        windows = p.get("windows")
        picked = []
        for lab in inj.targets["elements"]:
            ne = self.elements[lab]
            if not self.owns(ne):
                continue
            if windows:
                lo, hi = windows[lab]
                old = [f for f in self.history.get(ne.host, ()) if lo <= f.slot < hi and f.present]
            else:
                old = [f for f in self.history.get(ne.host, ())
                       if f.created >= t - float(p["lookback_minutes"]) * 60 and f.present]
            self.log(t - rng.randint(5, 30), ne, "WARN", "mediation", "REPROCESS_START", {"files": len(old)},
                     "collector restarted from stale checkpoint, re-reading files already delivered")
            picked += old
        picked.sort(key=lambda f: (f.ne.host, f.slot, f.created))
        for i, f in enumerate(picked):
            self._copy_later(t + i * 11, f, inj.id)

    def owns(self, ne: NetworkElement) -> bool:
        """この装置(の写し)のファイルを、このプロセスが書くか。"""
        if not ne.fmt:
            return self.leader
        _, _, r = ne.label.rpartition("-r")
        return (int(r) if r.isdigit() and ne.label not in self.world_labels else 0) % self.shards == self.shard

    def _eval_file(self, t: int, inj_id: str, name: str) -> None:
        self.label(t, name, {"injection_id": inj_id, "event": "file", "source_file": name})

    def _resolve(self, inj: Injection, t: int) -> None:
        """既定値を埋め、起こす。"""
        p = inj.params
        rng = random.Random(inj.id)
        mediation = [e for e in self.elements.values() if e.fmt]  # 写しも含む
        gws = self.world.elements_of("data-gateway")
        fraud_circles = set()
        busy = {
            lab for i in self.injections.values() if i.status == "active" and i is not inj
            for lab in ([i.targets.get("element")] + list(i.targets.get("elements", [])))
            if lab
        }

        def pick_element(default_pool) -> str:
            name = p.get("element")
            if name:
                lab = name.split(".")[0]
                if lab == "all":
                    return "all"
                if lab not in self.elements:
                    raise ValueError(f"装置 {name} がない")
                return lab
            pool = [e for e in default_pool if e.label not in busy] or default_pool
            return rng.choice(pool).label

        if inj.kind == "tariff":
            if self.ocs is None:
                raise ValueError("料金の誤りには OCS の代役が要る(--ocs)")
            rg = p.setdefault("rating_group", "roam-data")
            factor = float(p.setdefault("factor", 3.0))
            tid = p.get("tariff")
            if not tid:  # 加入者がいちばん多いタリフのうち、いま正しく動いているもの
                counts: dict[str, int] = {}
                for s in self.world.subscribers:
                    if s.status == "active" and self.rates[s.tariff_id] == self.doc_rates[s.tariff_id]:
                        counts[s.tariff_id] = counts.get(s.tariff_id, 0) + 1
                tid = max(sorted(counts), key=lambda x: counts[x])
            if tid not in self.doc_rates:
                raise ValueError(f"タリフ {tid} がない")
            cfg = self.ocs.get(f"/tariff-config/{tid}").raise_for_status().json()
            doc_unit, doc_price = self.doc_rates[tid][0][rg]
            now_rates = {r["rating_group"]: (r["unit_size"], round(r["price_per_unit"] * 100)) for r in cfg["rates"]}
            if now_rates[rg] != (doc_unit, doc_price):
                raise ValueError(f"{tid} の {rg} はすでにタリフ文書と違う。先に巻き戻すか、別のタリフを選ぶ")
            bad = round(doc_price * factor)
            who = f"u_relops_{rng.randint(1, 9):02d}"
            rel = self.ocs.post(f"/tariff-config/{tid}/release", json={
                "rates": {rg: {"unit_size": doc_unit, "price_per_unit": bad / 100}}, "released_by": who,
                "note": f"{'roaming zone table refresh' if rg.startswith('roam') else 'rate card refresh'}",
                "change_ref": f"CR-{rng.randint(10000, 99999)}",
            }).raise_for_status().json()
            p["tariff"] = tid
            inj.targets = {"tariff_id": tid, "good_version": cfg["active_version"], "bad_version": rel["active_version"],
                           "documented_price": doc_price / 100, "charged_price": bad / 100}
            self.tariff_label[tid] = inj.id
            self.last_ocs = 0  # すぐに読み直す(版の変化はログに出る)
            self.refresh_rates(t)
        elif inj.kind == "drop":
            pool = [e for e in gws if len(e.circles) == 4 and not fraud_circles & set(e.circles)] or gws
            lab = pick_element(pool)
            p.setdefault("fraction", 0.9)
            p.setdefault("lost_files", 0.1)
            p.setdefault("stage", "both")
            if p["stage"] not in ("both", "mediation", "transit"):
                raise ValueError("stage は both | mediation | transit")
            inj.targets = {"element": lab}
        elif inj.kind == "duplicate":
            labs = p.get("elements") or ([p["element"]] if p.get("element") else None)
            if not labs:
                voice = rng.choice(self.world.elements_of("voice-mediation"))
                gw = rng.choice([e for e in gws if e.label not in busy] or gws)
                labs = [voice.label, gw.label]
            labs = [x.split(".")[0] for x in labs]
            for lab in labs:
                if lab not in self.elements:
                    raise ValueError(f"装置 {lab} がない")
            inj.targets = {"elements": labs}
            if not p.get("windows"):
                p.setdefault("lookback_minutes", 60)
            self._reprocess(inj, t, rng)
        elif inj.kind == "partner-gap":
            pid = p.get("partner") or max(self.partners, key=lambda x: x.weight).partner_id
            if pid not in self.world.partner_by_id:
                raise ValueError(f"相手先 {pid} がない")
            p["partner"] = pid
            p.setdefault("missing", 0.15)
            p.setdefault("unrated", True)
            inj.targets = {"partner_id": pid}
            if p["unrated"]:
                if self.leader:
                    self.log(t, self.roam[0], "ERROR", "mediation", "PARTNER_SYNC", {"partner": pid, "status": "FAILED"},
                             "partner rate sheet sync failed: certificate rejected by peer")
                self.next_sync[pid] = t + PARTNER_SYNC_FAILED_S
        elif inj.kind == "fraud":
            cluster = p.setdefault("cluster", FRAUD_CLUSTER)
            if cluster not in self.world.cluster_cells:
                raise ValueError(f"クラスタ {cluster} がない")
            n = int(p.setdefault("lines", 8))
            p.setdefault("per_hour", 12.0)
            taken = {
                idx for i in self.injections.values() if i.kind == "fraud" and i is not inj
                for idx in i.targets.get("subscriber_idx", [])
            }
            zero = lambda s: "zr-social" in self.doc_rates[s.tariff_id][1]  # noqa: E731
            if p.get("subscribers"):  # 段取りで決めた回線
                chosen = [self.pop.sub(i) for i in p["subscribers"]]
            else:  # 新しく開通した回線から。zero-rated でないタリフを 5/8、zero-rated のタリフを 3/8
                cands = [s for s in self.world.subscribers
                         if s.home_cluster == cluster and s.status == "active" and s.idx not in taken]
                cands.sort(key=lambda s: (s.activation_date, s.msisdn), reverse=True)
                k = round(n * 5 / 8)
                chosen = [s for s in cands if not zero(s)][:k] + [s for s in cands if zero(s)][: n - k]
            if not chosen:
                raise ValueError(f"クラスタ {cluster} に使える回線がない")
            inj.targets = {"cluster": cluster, "subscriber_idx": [s.idx for s in chosen],
                           "lines": len(chosen), "lines_on_non_zero_rated_tariff": sum(not zero(s) for s in chosen)}
        elif inj.kind in ("delay", "stall", "surge", "decline"):
            lab = pick_element([e for e in mediation])
            labs = [e.label for e in mediation] if lab == "all" else [lab]
            inj.targets = {"elements": labs}
            if inj.kind == "delay":
                p.setdefault("minutes", 30)
            elif inj.kind == "surge":
                p.setdefault("factor", 3.0)
            elif inj.kind == "decline":
                p.setdefault("per_hour", 0.05)
        else:
            raise ValueError(f"知らない種類: {inj.kind}")


class _Book:
    """料金設定の版の履歴(OCS の初期状態と同じもの)。OCS を呼ばずに、ある時刻に有効だった料金を引く。"""

    def __init__(self, releases: list[dict]):
        self.versions: dict[str, list[tuple[int, dict]]] = {}
        events = []
        for r in releases:
            at = to_epoch(r["released_at"])
            ver = {
                "at": at, "config_version": r["config_version"], "released_by": r["released_by"],
                "change_ref": r.get("change_ref", ""), "note": r.get("note", ""),
                "rates": {rg: (v["unit_size"], to_paise(str(v["price_per_unit"]))) for rg, v in r["rates"].items()},
                "zero_rated": list(r["zero_rated_groups"]),
            }
            self.versions.setdefault(r["tariff_id"], []).append((at, ver))
            events.append((at, r["tariff_id"], r["config_version"], ver))
        for v in self.versions.values():
            v.sort(key=lambda x: (x[0], x[1]["config_version"]))
        self.events = sorted(events, key=lambda e: (e[0], e[1], e[2]))
        self.pos = 0
        self.log_from: int | None = None

    def __bool__(self) -> bool:
        return bool(self.events)

    def at(self, tariff_id: str, t: int) -> tuple[dict, list]:
        vs = self.versions[tariff_id]
        i = bisect([x[0] for x in vs], t) - 1
        v = vs[max(i, 0)][1]
        return v["rates"], v["zero_rated"]

    def next_after(self, t: int) -> int | None:
        return next((e[0] for e in self.events[self.pos:] if e[0] > t), None)

    def released(self, t: int):
        """t までに出た版で、まだ当てていないもの → [(tariff_id, 版)]。期間より前の版は、ログに出さない印を付ける。"""
        out = []
        while self.pos < len(self.events) and self.events[self.pos][0] <= t:
            at, tid, _, ver = self.events[self.pos]
            ver = dict(ver, log=self.log_from is not None and at >= self.log_from)
            out.append((tid, ver))
            self.pos += 1
        return out


def _matches(inj: Injection, label: str, svc: str, sub: Subscriber) -> bool:
    """量の障害(surge / decline)が、この利用に当たるか。装置・種類・サークルのうち指定したものがすべて合えば当たる。"""
    p = inj.params
    if p.get("service") and p["service"] != svc:
        return False
    if p.get("circle") and p["circle"] != sub.circle:
        return False
    return _element_hit(inj, label)


def _element_hit(inj: Injection, label: str) -> bool:
    return label in inj.targets.get("elements", ())


def _public_targets(inj: Injection) -> dict:
    """eval.label に書く的。加入者の番号は書かない(平文の識別子を下流に出さない)。"""
    return {k: v for k, v in inj.targets.items() if k != "subscriber_idx"}


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _atomic_write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------- 起動


def run(a: argparse.Namespace, shard: int, shards: int) -> dict:
    data_dir = resolve(a.data)
    world, pattern, manifest, ocs_seed, live_state = load_world(data_dir, resolve(a.raw), resolve(a.derived))
    peak = a.peak_rate if a.peak_rate is not None else manifest["peak_rate"]
    if a.dry_run:
        sink = JsonlSink(resolve(a.dry_run if shards == 1 else f"{a.dry_run}.{shard}"))
    else:
        sink = KafkaSink(a.bootstrap, {
            "linger.ms": 50, "batch.size": 1_000_000, "compression.type": "lz4",
            "queue.buffering.max.messages": 2_000_000, "queue.buffering.max.kbytes": 1_048_576,
        })
    inbox = open_inbox(a.inbox if a.inbox.startswith("sftp://") else str(resolve(a.inbox)), a.inbox_key)
    ocs = None
    if a.ocs:
        import httpx

        ocs = httpx.Client(base_url=a.ocs, timeout=10)
    state_dir = None if a.no_state else resolve(a.state)
    pop = Population(world, manifest.get("subscribers_total", 0), manifest.get("replicas", 1), manifest["seed"])
    saved = state_dir is not None and (state_dir / f"state{'-s' + str(shard) if shards > 1 else ''}.json").exists()
    op = Operator(
        world, pattern, sink, inbox, world_seed=manifest["seed"], pop=pop, state_dir=state_dir,
        # 続きの状態: 自分の状態が無ければ、データセットの終わり(live_state.json と .bin)から
        state=live_state, arrays=None if saved else load_arrays(data_dir),
        peak_rate=peak / shards, file_records=manifest.get("file_records", 200),
        shard=shard, shards=shards, ocs=ocs, book=ocs_seed["tariff_config"],
        seed=None if a.seed is None else a.seed * 1000 + shard,
    )
    stop = {"now": False}

    def on_signal(*_):
        stop["now"] = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    t_start = time.time()
    last_report, last_records, last_msgs = t_start, 0, 0
    while not stop["now"]:
        now = time.time()
        if a.duration and now - t_start >= a.duration:
            break
        if op.gen_until is not None and op.gen_until < now - CATCH_UP_STEP:
            # 状態の時刻(データセットの終わり、止まっていた間)から「いま」まで、待たずに埋める。
            # 届いた時刻は、それぞれの本来の時刻にする(切れ目なく続いていたのと同じ姿になる)
            op.step(min(op.gen_until + CATCH_UP_STEP, now))
        else:
            op.step(now)
            time.sleep(max(0.0, 0.25 - (time.time() - now)))
        if now - last_report >= a.report_every:
            msgs = sum(v for k, v in op.stats.items() if k in OP_TOPICS)
            dt = now - last_report
            print(json.dumps({
                "at": ts(int(now)), "shard": shard, "records_per_s": round((op.records - last_records) / dt, 1),
                "messages_per_s": round((msgs - last_msgs) / dt, 1), "level": round(op.mixer.level(now), 3),
                "skipped": op.skipped,
                "behind_s": round(now - (op.gen_until or now), 1),  # いまより何秒遅れて作っているか(追いつけているか)
                "sent": op.stats, "errors": sink.errors,
                "active": [i.id for i in op.injections.values() if i.status == "active"],
            }), flush=True)
            last_report, last_records, last_msgs = now, op.records, msgs
    # 止める時は、開いているファイルを閉じて置き、待っているものを全部送ってから止まる。捨てると、ラベルも残高も
    # 数えたのに届かない記録ができる(起こし直しで、続きの残高が合わなくなる)
    op.drain()
    op.save_state()
    sink.close()
    if hasattr(inbox, "close"):
        inbox.close()
    elapsed = time.time() - t_start
    return {"shard": shard, "records": op.records, "seconds": round(elapsed, 1),
            "records_per_s": round(op.records / max(elapsed, 1e-9), 1), "sent": op.stats, "errors": sink.errors}


def _child(a, shard, shards, q):
    q.put(run(a, shard, shards))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="ずっと動き続ける通信会社の代わり")
    ap.add_argument("--bootstrap", default=os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092"))
    ap.add_argument("--ocs", default=os.environ.get("OPSIM_OCS_URL"), help="OCS の代役(無ければ料金は文書どおり)")
    ap.add_argument("--data", default=os.environ.get("OPSIM_DATA_DIR", "data/generated"))
    ap.add_argument("--raw", default=os.environ.get("OPSIM_RAW_DIR", "data/raw"))
    ap.add_argument("--derived", default=os.environ.get("OPSIM_DERIVED_DIR", "data/derived"))
    ap.add_argument("--state", default=os.environ.get("OPSIM_LIVE_STATE", "data/runtime/live"))
    ap.add_argument("--inbox", default=os.environ.get("OPSIM_INBOX", "data/runtime/inbox"),
                    help="受け取る側の受け口(利用記録と精算のファイルを置く)。sftp://user@host:port/path なら SFTP で置く")
    ap.add_argument("--inbox-key", default=os.environ.get("OPSIM_INBOX_KEY"), help="SFTP の鍵(ed25519 の秘密鍵のファイル)")
    ap.add_argument("--no-state", action="store_true", help="状態を読まず書かない(試し)")
    ap.add_argument("--peak-rate", type=float, default=float(os.environ["OPSIM_PEAK_RATE"]) if os.environ.get("OPSIM_PEAK_RATE") else None,
                   help="週でいちばん多い時間の、毎秒の利用記録の件数(既定はデータセットと同じ値。変えると過去と量が合わない)")
    ap.add_argument("--workers", type=int, default=int(os.environ.get("OPSIM_WORKERS", "1")),
                    help="送り手のプロセスの数(装置の台数 replicas を割り切ること。続きは同じ数で)")
    ap.add_argument("--duration", type=float, default=0, help="この秒数で止める(0 は止めない)")
    ap.add_argument("--report-every", type=float, default=10)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--dry-run", default=None, metavar="JSONL", help="Kafka に送らず、メッセージをこのファイルに書く")
    a = ap.parse_args(argv)
    if not a.dry_run:
        ensure_topics(a.bootstrap, 4, OP_TOPICS + (EVAL_TOPIC,))
    if a.workers == 1:
        print(json.dumps(run(a, 0, 1)), flush=True)
        return
    q = mp.Queue()
    procs = [mp.Process(target=_child, args=(a, i, a.workers, q)) for i in range(a.workers)]
    for p in procs:
        p.start()

    def forward(*_):
        for p in procs:
            if p.pid:
                os.kill(p.pid, signal.SIGTERM)

    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)
    results = [q.get() for _ in procs]
    for p in procs:
        p.join()
    total = sum(r["records"] for r in results)
    secs = max(r["seconds"] for r in results)
    print(json.dumps({"workers": results, "records": total, "records_per_s": round(total / max(secs, 1e-9), 1)}), flush=True)


if __name__ == "__main__":
    main()
