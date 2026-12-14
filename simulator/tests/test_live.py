"""ずっと動く送り手(opsim.live)と、障害の指示(opsim.inject)。

時計はフェイクを使い、Kafka の代わりにメッセージを、inbox の代わりにファイルを手元に貯める。
確かめるのは送ったメッセージと置いたファイルだけ。
"""

from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from opsim import formats as fmt
from opsim import inject
from opsim.common import resolve, to_epoch, to_paise
from opsim.landing import ListInbox
from opsim.live import Operator, load_arrays, load_world
from opsim.ocs import create_app
from opsim.population import Population

T0 = to_epoch("2026-12-14T00:00:00Z")  # データセットの終わり。送り手はここから続ける


class ListSink:
    def __init__(self):
        self.msgs: list[dict] = []
        self.errors = 0
        self.sent = 0

    def send(self, when, topic, key, line_no, value):
        self.msgs.append({"when": when, "topic": topic, "key": key, "line_no": line_no, "value": value})
        self.sent += 1

    def close(self):
        pass


class Clock:
    def __init__(self, t):
        self.t = float(t)

    def __call__(self):
        return self.t


class Run:
    """送り手1つと、送ったものを読み戻すヘルパー。"""

    def __init__(self, small, tmp_path, ocs=None, state=True, **kw):
        self.small = small
        self.world, self.pattern, self.manifest, self.ocs_seed, self.live_state = load_world(
            small.out, resolve("data/raw"), resolve("data/derived")
        )
        self.gt = small.gt
        self.sink = ListSink()
        self.inbox = ListInbox()
        self.clock = Clock(T0)
        self.state = tmp_path / "state" if state else None
        self.continues = kw.pop("continues", state)
        self.ocs = ocs
        self.kw = {"peak_rate": 20.0, "seed": 1, **kw}
        self.op = self.make()

    def make(self):
        m = self.manifest
        kw = dict(self.kw)
        pop = Population(self.world, kw.pop("subscribers", m["subscribers_total"]), kw.pop("replicas", m["replicas"]), m["seed"])
        return Operator(self.world, self.pattern, self.sink, self.inbox, world_seed=m["seed"], pop=pop,
                        state=self.live_state if self.continues else None,
                        arrays=load_arrays(self.small.out) if self.continues else None, state_dir=self.state,
                        ocs=self.ocs, book=self.ocs_seed["tariff_config"], **kw)

    def advance(self, seconds, step=5):
        end = self.clock.t + seconds
        while self.clock.t < end:
            self.clock.t = min(end, self.clock.t + step)
            self.op.step(self.clock.t)

    def inject(self, kind, auto_stop=None, **params):
        item = inject.start(self.state, kind, params, auto_stop, now=int(self.clock.t))
        self.advance(1, step=1)
        st = self.op.injections[item["id"]]
        assert st.status == "active", st.error
        return item["id"]

    def stop(self, inj_id):
        inject.stop(self.state, inj_id)
        self.advance(1, step=1)

    # ---- 読み戻し

    def files(self) -> list[dict]:
        """inbox に置いた利用ファイル。arrived は置いた時刻(ファイルの時刻)。"""
        out = []
        names = set()
        for it in self.inbox.items:
            if it["kind"] != "usage":
                continue
            name = it["name"]
            assert name not in names, name  # 同じ名前を2回置かない
            names.add(name)
            assert it["sub"] == name.split("_")[1]  # 装置ごとの場所に置く
            kind = "csv" if name.endswith(".csv") else "fw"
            parsed = [fmt.parse_usage_line(line, kind) for line in it["lines"]]
            assert parsed[0][0] == "HEADER" and parsed[-1][0] == "TRAILER", name
            out.append({"name": name, "header": parsed[0][1], "trailer": parsed[-1][1],
                        "records": [p[1] for p in parsed[1:-1]], "arrived": it["when"]})
        return out

    def settlement(self) -> list[dict]:
        return [it for it in self.inbox.items if it["kind"] == "settlement"]

    def logs(self, event=None) -> list[dict]:
        out = [fmt.parse_log_line(m["value"]) for m in self.sink.msgs if m["topic"] == "op.log"]
        return [x for x in out if event is None or x["event"] == event]

    def labels(self) -> list[dict]:
        return [json.loads(m["value"]) for m in self.sink.msgs if m["topic"] == "eval.label"]

    def recharges(self) -> list[dict]:
        return [json.loads(m["value"], parse_float=Decimal) for m in self.sink.msgs if m["topic"] == "op.recharge"]


def msisdn10(s: str) -> str:
    d = "".join(c for c in s if c.isdigit())
    return d[2:] if len(d) == 12 and d.startswith("91") else d


@pytest.fixture()
def run(small, tmp_path):
    return Run(small, tmp_path)


# ---------------------------------------------------------------- ふだん


def test_files_continue_the_dataset_and_rate_by_the_document(run, small):
    run.advance(2 * 3600)
    run.op.drain()
    files = run.files()
    assert len(files) > 20
    generated_ids = {r["record_id"] for r in small.records}
    gt1 = small.incident(1)["dims"]["tariff_id"]
    seen_ids = set()
    by_host = defaultdict(list)
    for f in files:
        h, t = f["header"], f["trailer"]
        assert t["record_count"] == len(f["records"])                      # 締めの行の件数 = 届いた行
        assert to_epoch(h["created_utc"]) <= f["arrived"]                  # 作られてから届く
        by_host[h["ne_host"]].append(h["seq"])
        for r in f["records"]:
            assert r["record_id"] not in generated_ids and r["record_id"] not in seen_ids
            seen_ids.add(r["record_id"])
            if r["gt_incident_id"]:  # データセットのインシデント1の悪い版は、巻き戻されるまで効いている
                assert r["gt_incident_id"] == "INC-GT-1" and r["tariff_id"] == gt1 and r["rating_group"] == "roam-data"
                assert Decimal(r["rated_amount"]) == 3 * small.expected_amount(r)
            else:
                assert Decimal(r["rated_amount"]) == small.expected_amount(r)  # ほかは文書どおり
            assert T0 - 60 <= to_epoch(r["start_time"]) <= T0 + 2 * 3600
    for host, seqs in by_host.items():
        label = host.split(".")[0]
        first = run.live_state["seq"][label] + 1
        assert sorted(seqs) == list(range(first, first + len(seqs))), host  # 連番はデータセットの続きで、飛ばない
    closes = {x["attrs"]["file"]: x for x in run.logs("FILE_CLOSE")}
    for f in files:
        c = closes[f["name"]]
        assert c["attrs"]["records_in"] == c["attrs"]["records_out"] == str(len(f["records"]))
    assert len(run.logs()) > len(files)  # ふだんの雑音も出る


def test_balance_continues_from_the_ocs_seed(run, small):
    run.advance(3 * 3600)
    run.op.drain()  # 開いたままのファイル(引いた分)も届ける
    events = defaultdict(list)
    for f in run.files():
        for r in f["records"]:
            if r["rated_amount"]:
                events[msisdn10(r["msisdn"])].append((to_epoch(r["start_time"]), 1, to_paise(r["rated_amount"])))
    for c in run.recharges():
        events[c["msisdn"]].append((to_epoch(c["timestamp"]), 0, c))
    seed_bal = {m: to_paise(b) for m, b, _ in ocs_rows(small)}
    checked = 0
    for m, evs in events.items():
        bal = seed_bal[m]
        for _, kind, v in sorted(evs, key=lambda e: (e[0], e[1])):
            if kind == 1:
                bal -= v
                continue
            assert to_paise(str(v["balance_before"])) == bal, m
            assert to_paise(str(v["balance_before"])) + to_paise(str(v["amount"])) == to_paise(str(v["balance_after"]))
            bal = to_paise(str(v["balance_after"]))
            checked += 1
    assert checked > 50


def test_volume_follows_the_daily_wave(run):
    lo_t = hi_t = None
    for h in range(24):
        t = T0 + h * 3600
        lv = run.op.mixer.level(t)
        lo_t = t if lo_t is None or lv < run.op.mixer.level(lo_t) else lo_t
        hi_t = t if hi_t is None or lv > run.op.mixer.level(hi_t) else hi_t
    counts = {}
    for name, t in sorted((("lo", lo_t), ("hi", hi_t)), key=lambda x: x[1]):  # 時計は戻さない
        run.clock.t = t
        run.op.gen_until = None
        before = run.op.records
        run.advance(1800)
        counts[name] = run.op.records - before
    ratio = run.op.mixer.level(hi_t) / run.op.mixer.level(lo_t)
    assert counts["hi"] > counts["lo"] * ratio * 0.6
    expected = 20.0 * run.op.mixer.level(hi_t) * 1800
    assert abs(counts["hi"] - expected) < expected * 0.1
    assert run.op.skipped < 0.02 * run.op.records  # 使ったばかりの人しか引けなかった分は少ない


def test_restart_continues_numbering_and_balances(small, tmp_path):
    a = Run(small, tmp_path)
    a.advance(1800)
    a.op.drain()
    a.op.save_state()
    seq = dict(a.op.seq)
    bal = a.op.bal.tobytes()
    b = Run(small, tmp_path)
    b.clock.t = a.clock.t
    assert b.op.seq == seq and b.op.bal.tobytes() == bal
    b.advance(1800)
    first = {}
    for f in b.files():
        lab = f["header"]["ne_host"].split(".")[0]
        first[lab] = min(first.get(lab, 10**9), f["header"]["seq"])
    for lab, s in first.items():
        assert s == seq[lab] + 1


def test_settlement_arrives_next_day_at_two(small, tmp_path):
    """精算は利用日の翌日 02:00。データセットの最後の日(12-13)の分も、続きの中で届く。"""
    r = Run(small, tmp_path, peak_rate=3.0)
    r.advance(26 * 3600 + 120, step=30)
    stl = r.settlement()
    days = {}
    for it in stl:
        d = fmt.parse_settlement_line(it["lines"][0])[1]["usage_date"]
        days.setdefault(d, []).append(it)
        assert it["when"] >= to_epoch(d) + 26 * 3600
    assert set(days) == {"2026-12-13", "2026-12-14"}
    assert {it["name"] for it in days["2026-12-14"]} == {f"STL_{p.partner_id}_20261214.csv" for p in r.world.partners}
    # 相手先が数えた件数 = こちらに届いた件数(障害がなければ合う)。12-14 はインシデントが終わった後の日
    ours = defaultdict(int)
    for f in r.files():
        for rec in f["records"]:
            if rec["partner_id"] and rec["start_time"].startswith("2026-12-14"):
                ours[(rec["partner_id"], rec["rating_group"])] += 1
    theirs = {}
    for it in days["2026-12-14"]:
        for line in it["lines"]:
            kind, d = fmt.parse_settlement_line(line)
            if kind == "LINE":
                theirs[(d["partner_id"], d["rating_group"])] = d["record_count"]
    assert theirs == dict(ours)
    # 12-13 の分は、データセットの中で数えた続き(相手先には、インシデント4で届かなかった分も入る)
    gt4 = small.incident(4)
    pid = gt4["dims"]["partner_id"]
    their13 = sum(fmt.parse_settlement_line(x)[1]["record_count"] for it in days["2026-12-13"] if pid in it["name"]
                  for x in it["lines"][1:-1])
    our13 = sum(1 for rec in small.records if rec["partner_id"] == pid and rec["start_time"].startswith("2026-12-13")
                and rec["gt_incident_id"] != "INC-GT-3")
    assert their13 - our13 == gt4["detail"]["missing_by_day"].get("2026-12-13", 0) > 0


# ---------------------------------------------------------------- 障害


def test_drop_both_lost_files_and_labels(run):
    iid = run.inject("drop", element="med-gw-01", fraction=0.9, lost_files=0.3)
    run.advance(2 * 3600)
    run.stop(iid)
    run.advance(3600)
    gw = [f for f in run.files() if f["header"]["ne_host"].startswith("med-gw-01.")]
    short = [f for f in gw if f["trailer"]["record_count"] > len(f["records"])]
    assert short                                                           # 件数の差(C2)
    diffs = [x for x in run.logs("FILE_CLOSE") if x["attrs"]["records_in"] != x["attrs"]["records_out"]]
    assert diffs                                                           # 入出の差(C3)
    assert run.logs("COLLECT_TIMEOUT")                                      # ファイルごと消えた(C1)
    seqs = sorted(f["header"]["seq"] for f in gw)
    assert seqs[-1] - seqs[0] + 1 > len(seqs)                              # 連番が飛ぶ
    lab = run.labels()
    start = [x for x in lab if x.get("event") == "start"][0]
    stop = [x for x in lab if x.get("event") == "stop"][0]
    files = {x["source_file"] for x in lab if x.get("event") == "file"}
    assert start["targets"] == {"element": "med-gw-01"} and stop["counts"]["records_absent"] > 0
    assert {f["name"] for f in short} <= files
    # 止めた後は戻る
    later = [f for f in gw if to_epoch(f["header"]["created_utc"]) > to_epoch(stop["at"]) + 700]
    assert later and all(f["trailer"]["record_count"] == len(f["records"]) for f in later)


@pytest.mark.parametrize("stage,trailer_short,inout_diff", [("mediation", False, True), ("transit", True, False)])
def test_drop_stage_shows_only_one_control(run, stage, trailer_short, inout_diff):
    run.inject("drop", element="med-gw-02", fraction=0.5, lost_files=0.0, stage=stage)
    run.advance(3600)
    gw = [f for f in run.files() if f["header"]["ne_host"].startswith("med-gw-02.")]
    assert any(f["trailer"]["record_count"] > len(f["records"]) for f in gw) == trailer_short
    closes = [x for x in run.logs("FILE_CLOSE") if x["host"].startswith("med-gw-02.")]
    assert any(x["attrs"]["records_in"] != x["attrs"]["records_out"] for x in closes) == inout_diff


def test_duplicate_reprocesses_recent_and_new_files(run):
    run.advance(1800)
    iid = run.inject("duplicate", element="med-gw-03", lookback_minutes=30)
    run.advance(1800)
    recs = [(f, r) for f in run.files() if f["header"]["ne_host"].startswith("med-gw-03.") for r in f["records"]]
    copies = [r for _, r in recs if r["gt_incident_id"] == iid]
    assert copies
    originals = {(r["msisdn"], r["start_time"], r["quantity"]): r["record_id"] for _, r in recs if not r["gt_incident_id"]}
    for c in copies:
        assert originals[(c["msisdn"], c["start_time"], c["quantity"])] != c["record_id"]  # 同じ利用、新しい record_id
    assert run.logs("REPROCESS_START")


def test_partner_gap_unrated_missing_and_settlement(small, tmp_path):
    r = Run(small, tmp_path, peak_rate=5.0)
    iid = r.inject("partner-gap", partner="SGPX2", missing=0.3)
    r.advance(26 * 3600 + 120, step=30)
    roam = [rec for f in r.files() for rec in f["records"] if rec["partner_id"] == "SGPX2"]
    assert roam and all(rec["rated_amount"] == "" and rec["gt_incident_id"] == iid for rec in roam)
    assert any(x["attrs"]["status"] == "FAILED" for x in r.logs("PARTNER_SYNC"))
    assert r.logs("RATING_ERROR")
    lines = [fmt.parse_settlement_line(line) for it in r.settlement() for line in it["lines"]]
    theirs = sum(d["record_count"] for k, d in lines
                 if k == "LINE" and d["partner_id"] == "SGPX2" and d["usage_date"] == "2026-12-14")
    ours = sum(1 for rec in roam if rec["start_time"].startswith("2026-12-14"))
    assert theirs > ours                                                   # 届かなかった分が精算にだけある
    assert any(x.get("source_file", "").startswith("STL_SGPX2_20261214") for x in r.labels())


def test_fraud_zero_rates_heavy_social_use(run, small):
    iid = run.inject("fraud", per_hour=20)
    run.advance(3600)
    recs = [r for f in run.files() for r in f["records"] if r["gt_incident_id"] == iid]
    assert len(recs) > 50
    assert all(r["rating_group"] == "zr-social" and Decimal(r["rated_amount"]) == 0 for r in recs)
    assert all(int(r["quantity"]) >= 500_000 for r in recs)
    cells = {c for c, v in small.cells.items() if v["cell_cluster"] == "C-118"}
    assert {r["cell_id"] for r in recs} <= cells
    assert any(small.expected_amount(r) > 0 for r in recs)                 # zero-rated でないタリフの回線もある


def test_stall_holds_then_backlog_arrives(run):
    iid = run.inject("stall", element="med-msc-01")
    t_start = run.clock.t
    run.advance(3 * 3600)
    held = [f for f in run.files() if f["header"]["ne_host"].startswith("med-msc-01.")]
    assert not [f for f in held if f["arrived"] > t_start + 120]           # 止まっている間は届かない
    run.stop(iid)
    run.advance(60)
    msc = [f for f in run.files() if f["header"]["ne_host"].startswith("med-msc-01.")]
    burst = [f for f in msc if f["arrived"] >= run.clock.t - 61]
    assert len(burst) >= 2
    assert max(f["arrived"] - to_epoch(f["header"]["created_utc"]) for f in burst) > 2 * 3600  # 溜まっていた分(D7)
    assert [x for x in run.labels() if x.get("event") == "stop"][0]["counts"]["files_held"] >= 2


def test_delay_and_surge_and_decline(run):
    run.inject("delay", element="med-gw-04", minutes=45)
    run.inject("surge", element="med-smsc-01", factor=4)
    run.inject("decline", element="med-gw-05", per_hour=0.5)
    run.advance(4 * 3600)
    late = [f for f in run.files() if f["header"]["ne_host"].startswith("med-gw-04.")]
    assert late and all(f["arrived"] - to_epoch(f["header"]["created_utc"]) >= 45 * 60 for f in late)
    counts = {i.kind: i.counts for i in run.op.injections.values()}
    assert counts["surge"]["records_labelled"] > 0
    assert counts["decline"]["records_absent"] > 0
    per_hour = defaultdict(int)
    for f in run.files():
        if f["header"]["ne_host"].startswith("med-gw-05."):
            for r in f["records"]:
                per_hour[(to_epoch(r["start_time"]) - T0) // 3600] += 1
    assert per_hour[3] < per_hour[0]                                       # だんだん減る


def test_tariff_release_overcharges_until_rollback(small, tmp_path):
    seed = small.out / "ocs_seed.json"
    with TestClient(create_app(tmp_path / "ocs.sqlite", seed)) as ocs:
        r = Run(small, tmp_path, ocs=ocs)
        gt1 = small.incident(1)["dims"]["tariff_id"]
        r.advance(1800)
        # データセットのインシデント1の悪い版は、巻き戻されるまで効いている
        over1 = [x for f in r.files() for x in f["records"] if x["tariff_id"] == gt1 and x["rating_group"] == "roam-data"]
        assert all(x["gt_incident_id"] == "INC-GT-1" for x in over1)
        iid = r.inject("tariff", rating_group="default", factor=2.0)
        tid = r.op.injections[iid].targets["tariff_id"]
        assert tid != gt1
        rel = [x for x in r.logs("TARIFF_RELEASE") if x["attrs"]["tariff"] == tid]
        assert rel and rel[-1]["attrs"]["config_version"] == str(r.op.injections[iid].targets["bad_version"])
        r.advance(1800)
        recs = [x for f in r.files() for x in f["records"] if x["tariff_id"] == tid and x["rating_group"] == "default"]
        bad = [x for x in recs if x["gt_incident_id"] == iid]
        assert bad and all(Decimal(x["rated_amount"]) == 2 * small.expected_amount(x) for x in bad)
        # 巻き戻すのは人(是正)。送り手は版が戻ったのを見て、その障害を止まったことにする
        good = r.op.injections[iid].targets["good_version"]
        ocs.post(f"/tariff-config/{tid}/rollback", json={"to_version": good}).raise_for_status()
        r.advance(20)
        assert r.op.injections[iid].status == "stopped"
        stop = [x for x in r.labels() if x.get("event") == "stop"][0]
        assert stop["rolled_back_by_system"] is True and stop["counts"]["amount_over"] > 0
        r.advance(1800)
        r.op.drain()
        for f in r.files():
            for rec in f["records"]:
                if rec["tariff_id"] == tid and to_epoch(rec["start_time"]) > to_epoch(stop["at"]) + 20:
                    assert rec["gt_incident_id"] == ""


def test_stop_command_and_auto_stop(run):
    a = run.inject("surge", element="med-gw-01", factor=2)
    b = run.inject("stall", auto_stop=10, element="med-roam-01")
    run.stop(a)
    run.advance(11 * 60)
    assert run.op.injections[a].status == "stopped" and run.op.injections[b].status == "stopped"
    st = inject.statuses(run.state)
    assert st[a][0]["status"] == "stopped"


def test_failed_injection_is_reported(run):
    item = inject.start(run.state, "tariff", {}, None, now=int(run.clock.t))  # OCS が無い
    run.advance(2, step=1)
    assert run.op.injections[item["id"]].status == "failed"
    assert "OCS" in inject.statuses(run.state)[item["id"]][0]["error"]


def test_scenario_names_map_to_kinds():
    assert inject.SCENARIOS["D7"] == ("stall", {}, 60.0)
    assert inject.SCENARIOS["C4"][1]["unrated"] is False
    assert set(k for k, _, _ in inject.SCENARIOS.values()) <= set(inject.KINDS)


# ---------------------------------------------------------------- 何分で見つかったか


def test_detection_report_matches_records_and_files():
    labels = [
        {"injection_id": "INJ-0001", "event": "start", "kind": "fraud", "at": "2026-12-15T10:00:00Z"},
        {"record_id": "G1261215000000007", "gt_incident_id": "INJ-0001"},
        {"injection_id": "INJ-0002", "event": "start", "kind": "drop", "at": "2026-12-15T10:00:00Z"},
        {"injection_id": "INJ-0002", "event": "file", "source_file": "USG_med-gw-01_20261215_000123.csv"},
        {"injection_id": "INJ-0003", "event": "start", "kind": "stall", "at": "2026-12-15T10:00:00Z"},
        {"injection_id": "INJ-0001", "event": "stop", "kind": "fraud", "at": "2026-12-15T11:00:00Z", "counts": {}},
    ]
    findings = [
        {"control": "INVALID_ZERO_RATING", "ref_id": "G1261215000000007", "detected_at": "2026-12-15T10:07:30.120Z"},
        {"control": "FILE_COUNT_MISMATCH", "ref_id": "USG_med-gw-01_20261215_000123.csv#TRL",
         "detected_at": "2026-12-15T10:12:00Z"},
        {"control": "RATING_MISMATCH", "ref_id": "OTHER", "detected_at": "2026-12-15T10:01:00Z"},
        {"control": "FILE_SEQUENCE_GAP", "ref_id": "USG_med-gw-01_20261215_000123.csv",
         "detected_at": "2026-12-15T10:03:00Z", "detail": {"status": "open"}},          # 後で解消した(数えない)
        {"control": "FILE_SEQUENCE_GAP", "ref_id": "USG_med-gw-01_20261215_000123.csv",
         "detected_at": "2026-12-15T10:03:00Z", "detail": {"status": "resolved"}},
    ]
    rows = {r["injection_id"]: r for r in inject.detection_report(labels, findings)}
    assert rows["INJ-0001"]["minutes_to_detect"] == 7.5 and rows["INJ-0001"]["first_control"] == "INVALID_ZERO_RATING"
    assert rows["INJ-0002"]["minutes_to_detect"] == 12.0
    assert rows["INJ-0003"]["minutes_to_detect"] is None and "程度側" in rows["INJ-0003"]["note"]


# ---------------------------------------------------------------- 本番の量の持ち方


def test_population_replicas_and_processes(small, tmp_path):
    """加入者を型から広げ、装置を写しに分け、2つのプロセスで作る。記録は重ならず、障害はプロセス 0 が選んで
    ほかのプロセスも当て、精算はプロセス 0 が全員分を足して置く。"""
    B = len(small_world(small).subscribers)
    # 過去の続きではなく、まっさらから(この写しの数の過去は作っていないので)
    runs = [Run(small, tmp_path, continues=False, subscribers=3 * B + 5, replicas=2, shard=s, shards=2, peak_rate=3.0)
            for s in (0, 1)]

    def advance(seconds):
        end = runs[0].clock.t + seconds
        while runs[0].clock.t < end:
            for r in runs:
                r.clock.t = min(end, r.clock.t + 30)
                r.op.step(r.clock.t)

    advance(60)
    iid = inject.start(runs[0].state, "partner-gap", {}, None, now=int(runs[0].clock.t))["id"]
    advance(5)
    assert all(r.op.injections[iid].status == "active" for r in runs)
    pid = runs[0].op.injections[iid].targets["partner_id"]
    assert runs[1].op.injections[iid].targets == runs[0].op.injections[iid].targets
    advance(28 * 3600)
    for r in runs:
        r.op.drain()
    files = [f for r in runs for f in r.files()]
    ids = [x["record_id"] for f in files for x in f["records"]]
    assert len(ids) == len(set(ids))                                              # 記録の ID は重ならない
    hosts = [{f["header"]["ne_host"].split(".")[0] for f in r.files()} for r in runs]
    assert all("-r1" not in h for h in hosts[0]) and all(h.endswith("-r1") for h in hosts[1])
    base = {s.msisdn for s in small_world(small).subscribers}
    seen = {msisdn10(x["msisdn"]) for f in files for x in f["records"]}
    assert len(seen - base) > len(seen & base)                                    # 写しの加入者が大半
    unrated = [x for f in runs[1].files() for x in f["records"] if x["gt_incident_id"] == iid]
    assert unrated                                                                # プロセス 1 にも当たった
    assert not runs[1].settlement() and runs[0].settlement()                      # 精算はプロセス 0 だけが置く
    roam = defaultdict(int)
    for f in files:
        for x in f["records"]:
            if x["partner_id"] == pid:
                roam[x["start_time"][:10]] += 1
    day = min(roam)
    got = [it for it in runs[0].settlement() if pid in it["name"] and day.replace("-", "") in it["name"]]
    assert got
    lines = got[0]["lines"][1:-1]
    assert sum(int(line.split(",")[4]) for line in lines) >= roam[day]            # 両方のプロセスの分(届かない分も)
    assert [x for x in runs[0].labels() if x.get("event") == "start"] and not [
        x for x in runs[1].labels() if x.get("event") == "start"]                 # 始めたラベルは1回だけ


def small_world(small):
    return load_world(small.out, resolve("data/raw"), resolve("data/derived"))[0]


def ocs_rows(small):
    import csv

    with open(small.out / "ocs_subscribers.csv", newline="", encoding="utf-8") as f:
        rows = csv.reader(f)
        next(rows)
        return list(rows)


def test_cli_stop_places_open_files_and_saves_state(small, tmp_path, capsys):
    """止める時は、開いているファイル(区切りが終わっていないもの)も閉じて inbox に置く。"""
    from opsim.live import main

    inbox, state = tmp_path / "inbox", tmp_path / "state"
    main(["--data", str(small.out), "--dry-run", str(tmp_path / "m.jsonl"), "--inbox", str(inbox), "--state", str(state),
          "--peak-rate", "400", "--duration", "3", "--report-every", "100"])
    res = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    placed = [p for p in inbox.rglob("USG_*") if p.is_file()]
    assert res["records"] > 0 and placed                                      # 区切りの途中でも置いた
    assert sum(len(p.read_text().splitlines()) - 2 for p in placed) == res["records"]
    assert (state / "state.json").exists()


def test_cli_continues_from_the_dataset_end_without_a_gap(small, tmp_path, capsys):
    """状態が無ければ、データセットの終わりから「いま」まで待たずに埋め、届いた時刻を本来の時刻にする。"""
    import time as _time

    from opsim.live import main

    if _time.time() < T0 + 3600:
        pytest.skip("時計がデータセットの終わりより前")
    inbox, state = tmp_path / "inbox", tmp_path / "state"
    main(["--data", str(small.out), "--dry-run", str(tmp_path / "m.jsonl"), "--inbox", str(inbox), "--state", str(state),
          "--duration", "20", "--report-every", "100"])
    live_state = json.loads((small.out / "live_state.json").read_text(encoding="utf-8"))
    placed = sorted((p for p in inbox.rglob("USG_*") if p.is_file()), key=lambda p: p.stat().st_mtime)
    assert placed
    first = {}
    for p in placed:
        lab = p.parent.name
        seq = int(p.stem.rsplit("_", 1)[1])
        first.setdefault(lab, seq)
    assert all(first[lab] == live_state["seq"][lab] + 1 for lab in first)       # 連番は続き
    assert placed[0].stat().st_mtime < T0 + 3600                                  # 最初のファイルは終わりの直後に届いた形
    starts = sorted(to_epoch(line.split(",")[5]) for p in placed if p.suffix == ".csv"
                    for line in p.read_text().splitlines()[1:-1])
    assert starts[0] < T0 + 900                                                    # 利用も終わりの直後から
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert max(gaps) < 3 * 3600                                                    # 大きな切れ目が無い
    st = json.loads((state / "state.json").read_text(encoding="utf-8"))
    assert st["time"] > _time.time() - 120                                         # いまに追いついた
