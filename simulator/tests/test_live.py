"""生きた送り手(Rust の `opsim-engine live`)と、障害の指示(opsim.inject)。

縮小版のデータセットの終わりから、時計を速めて回す(`--clock-start`、`--speed`)。Kafka の代わりにメッセージを
JSON Lines に書かせ(`--dry-run`)、inbox は一時ディレクトリ。確かめるのは置いたファイルと送ったメッセージだけ。
"""

from __future__ import annotations

import csv
import json
import os
import signal
import socket
import subprocess
import threading
import time
from collections import defaultdict
from decimal import Decimal

import pytest

from opsim import formats as fmt
from opsim import inject
from opsim.common import to_epoch, to_paise
from opsim.generate import engine_path

from conftest import usage_line

T0 = to_epoch("2026-12-14T00:00:00Z")  # データセットの終わり。送り手はここから続ける


def msisdn10(m: str) -> str:
    d = "".join(ch for ch in m if ch.isdigit())
    return d[2:] if len(d) == 12 and d.startswith("91") else d


class Live:
    """送り手1つ(状態の場所、inbox、メッセージのファイル)と、置いたもの・送ったものの読み戻し。"""

    def __init__(self, small, tmp_path, name="a"):
        self.small = small
        self.dir = tmp_path / name
        self.state, self.inbox, self.landing = self.dir / "state", self.dir / "inbox", self.dir / "landing"
        self.runs = 0
        self.proc = None

    def cmd(self, clock_start, speed, duration, peak=None, ocs=None, extra=()) -> list[str]:
        self.runs += 1
        c = [str(engine_path()), "live", "--world", str(self.small.out / "world.json"), "--init", str(self.small.out),
             "--state", str(self.state), "--inbox", str(self.inbox), "--landing", str(self.landing),
             "--dry-run", str(self.dir / f"msgs.{self.runs}.jsonl"),
             "--clock-start", str(clock_start), "--speed", str(speed), "--duration", str(duration), "--report-every", "100000",
             "--seed", str(self.runs)]
        if peak:
            c += ["--peak-rate", str(peak)]
        if ocs:
            c += ["--ocs", ocs]
        c += list(extra)
        self.dir.mkdir(parents=True, exist_ok=True)
        return c

    def run(self, clock_start, speed, duration, **kw) -> dict:
        r = subprocess.run(self.cmd(clock_start, speed, duration, **kw), capture_output=True, text=True, timeout=300, check=True)
        self.stderr = r.stderr
        return json.loads(r.stdout.strip().splitlines()[-1])

    def start(self, clock_start, speed, duration, **kw) -> None:
        self.proc = subprocess.Popen(self.cmd(clock_start, speed, duration, **kw), stdout=subprocess.PIPE, text=True)

    def wait(self) -> dict:
        out, _ = self.proc.communicate(timeout=300)
        assert self.proc.returncode == 0
        return json.loads(out.strip().splitlines()[-1])

    def inject(self, kind, minutes=None, **params) -> str:
        item = inject.start(self.state, kind, params, minutes)
        for _ in range(200):
            st = inject.statuses(self.state).get(item["id"])
            if st:
                assert st[0]["status"] == "active", st[0]["error"]
                return item["id"]
            time.sleep(0.05)
        raise AssertionError("送り手が指示を読まない")

    # ---- 読み戻し

    def files(self) -> list[dict]:
        out = []
        for p in sorted((self.inbox / "usage").glob("*/*")):
            if p.name.startswith("."):
                continue
            kind = "csv" if p.suffix == ".csv" else "fw"
            parsed = [usage_line(line, kind) for line in p.read_text().splitlines()]
            assert parsed[0][0] == "HEADER" and parsed[-1][0] == "TRAILER", p.name
            assert p.parent.name == p.name.split("_")[1]  # 装置ごとの場所に置く
            created = parsed[0][1]["created_utc"]
            assert all(x[1]["start_time"] <= created for x in parsed[1:-1] if x[0] == "RECORD"), p.name  # まだ起きていない記録は入らない
            out.append({"name": p.name, "header": parsed[0][1], "trailer": parsed[-1][1],
                        "records": [x[1] for x in parsed[1:-1] if x[0] == "RECORD"], "arrived": int(p.stat().st_mtime),
                        "bad": sum(1 for x in parsed[1:-1] if x[0] == "BAD")})
        return out

    def msgs(self) -> list[dict]:
        out = []
        for i in range(1, self.runs + 1):
            p = self.dir / f"msgs.{i}.jsonl"
            if p.exists():
                out += [json.loads(line) for line in p.read_text().splitlines()]
        return out

    def logs(self, event=None) -> list[dict]:
        xs = [fmt.parse_log_line(m["value"]) for m in self.msgs() if m["topic"] == "op.log"]
        return [x for x in xs if event is None or x["event"] == event]

    def labels(self) -> list[dict]:
        return [json.loads(m["value"]) for m in self.msgs() if m["topic"] == "eval.label"]

    def recharges(self) -> list[dict]:
        return [json.loads(m["value"], parse_float=Decimal) for m in self.msgs() if m["topic"] == "op.recharge"]


@pytest.fixture()
def live(small, tmp_path):
    return Live(small, tmp_path)


def test_continues_the_dataset(live, small):
    """データセットの終わりの続き: 連番と record_id、残高、料金(悪い版はまだ効いている)。"""
    res = live.run(T0, 3600, 3)  # 3 秒で 3 時間ぶん
    files = live.files()
    assert res["records"] > 0 and files
    end = json.loads((small.out / "live_state.json").read_text(encoding="utf-8"))
    first = {}
    for f in files:
        lab = f["header"]["ne_host"].split(".")[0]
        first[lab] = min(first.get(lab, 10**9), f["header"]["seq"])
        skew = small.manifest["clock_skew_s"].get(lab, 0)  # 装置の時計のずれ
        assert f["arrived"] >= to_epoch(f["header"]["created_utc"]) - skew  # 閉じてから届く
        assert f["trailer"]["record_count"] == len(f["records"]) + f["bad"]
    assert all(s == end["seq"][lab] + 1 for lab, s in first.items())
    ids = [r["record_id"] for f in files for r in f["records"]]
    assert len(ids) == len(set(ids))
    assert min(to_epoch(r["start_time"]) for f in files for r in f["records"]) >= T0
    gt1 = small.incident(1)["dims"]["tariff_id"]
    for f in files:
        for r in f["records"]:
            if r["tariff_id"] == gt1 and r["rating_group"] == "roam-data" and r["rated_amount"]:
                assert r["gt_incident_id"] == "INC-GT-1" and Decimal(r["rated_amount"]) == 3 * small.expected_amount(r)
            elif r["rated_amount"] and not r["gt_incident_id"]:
                assert Decimal(r["rated_amount"]) == small.expected_amount(r)
    # 残高: OCS の初期残高(データセットの終わり)から、利用とチャージで通し計算が合う
    with open(small.out / "ocs_subscribers.csv", newline="", encoding="utf-8") as f:
        bal = {m: to_paise(b) for m, b, _ in list(csv.reader(f))[1:]}
    ev = defaultdict(list)
    skew = small.manifest["clock_skew_s"]
    for f in files:
        s = skew.get(f["header"]["ne_host"].split(".")[0], 0)  # 装置の時計のずれを除いた時刻で並べる
        for r in f["records"]:
            if r["rated_amount"]:
                ev[msisdn10(r["msisdn"])].append((to_epoch(r["start_time"]) - s, 1, to_paise(r["rated_amount"])))
    for c in live.recharges():
        ev[c["msisdn"]].append((to_epoch(c["timestamp"]), 0, c))
    checked = broken = 0
    for m, xs in ev.items():
        b = bal[m]
        for _, kind, v in sorted(xs, key=lambda e: (e[0], e[1])):
            if kind == 1:
                b -= v
                continue
            broken += to_paise(str(v["balance_before"])) != b  # 壊れた行で読めなかった利用が間にある
            b = to_paise(str(v["balance_after"]))
            checked += 1
    assert checked > 20 and broken <= sum(f["bad"] for f in files)


def test_restart_continues_numbering_and_balances(live):
    live.run(T0, 3600, 2)
    st1 = json.loads((live.state / "state.json").read_text(encoding="utf-8"))
    n1 = {f["name"] for f in live.files()}
    live.run(int(st1["time"]), 3600, 2)  # 続きから
    files = [f for f in live.files() if f["name"] not in n1]
    first = {}
    for f in files:
        lab = f["header"]["ne_host"].split(".")[0]
        first[lab] = min(first.get(lab, 10**9), f["header"]["seq"])
    assert first and all(s == st1["seq"][lab] + 1 for lab, s in first.items())


def test_injections_are_applied_and_labelled(live, small):
    """プロセスの外から指示を書くと、送り手が起こし、止め、eval.label に書く。"""
    live.start(T0, 120, 16, peak=20)  # 16 秒で 32 分ぶん
    time.sleep(1)
    ids = {
        "partner-gap": live.inject("partner-gap", missing=0.2),
        "fraud": live.inject("fraud", per_hour=600),
        "drop": live.inject("drop", element="med-gw-01", fraction=0.9, lost_files=0.0),
        "surge": live.inject("surge", element="med-gw-02", factor=3),
    }
    time.sleep(8)  # ゲートウェイのファイルが閉じて届いてから(10 分ごと)
    ids["duplicate"] = live.inject("duplicate", element="med-gw-03", lookback_minutes=30)
    time.sleep(3)
    assert inject.stop(live.state, "all")
    res = live.wait()
    assert res["records"] > 0
    labels = live.labels()
    for kind, iid in ids.items():
        ev = {x["event"] for x in labels if x["injection_id"] == iid}
        assert {"start", "stop"} <= ev, (kind, ev)
    recs = [r for f in live.files() for r in f["records"]]
    by = defaultdict(list)
    for r in recs:
        by[r["gt_incident_id"]].append(r)
    assert by[ids["partner-gap"]] and all(r["rated_amount"] == "" for r in by[ids["partner-gap"]])
    assert by[ids["fraud"]] and all(r["rating_group"] == "zr-social" and r["rated_amount"] == "0.00" for r in by[ids["fraud"]])
    assert by[ids["surge"]]                                                  # 増えた分に印
    dup_files = [x["source_file"] for x in labels if x["injection_id"] == ids["duplicate"] and x["event"] == "file"]
    assert dup_files and all("med-gw-03" in n for n in dup_files)
    short = [f for f in live.files() if f["header"]["ne_host"].startswith("med-gw-01.") and f["trailer"]["record_count"] > len(f["records"]) + f["bad"]]
    assert short                                                              # 落とした分だけ締めの件数より少ない
    stop = next(x for x in labels if x["injection_id"] == ids["drop"] and x["event"] == "stop")
    assert stop["counts"]["records_absent"] > 0
    st = inject.statuses(live.state)
    assert all(st[i][0]["status"] == "stopped" for i in ids.values())


def complaints(live) -> list[dict]:
    out = []
    for p in sorted((live.landing / "complaints").glob("CMP-*")):
        head, body = p.read_text(encoding="utf-8").split("\n\n", 1)
        out.append({"file": p.name, "h": dict(x.split(": ", 1) for x in head.splitlines()), "body": body.strip()})
    return out


def test_complaints_follow_overcharges(live, small):
    """取りすぎ(重複課金)に当たった加入者が、気づいてから苦情を出す。形と置き場は過去の分と同じ。正解は eval.label。"""
    live.start(T0, 3600, 30, peak=5)  # 30 秒で 30 時間ぶん
    time.sleep(1)
    iid = live.inject("duplicate", minutes=300)
    res = live.wait()
    assert res["records"] > 0
    cs = complaints(live)
    labels = [x for x in live.labels() if x.get("event") == "complaint"]
    by_file = {x["source_file"]: x for x in labels}
    ours = [c for c in cs if by_file.get(c["file"], {}).get("injection_id") == iid]
    assert ours, "重複課金の苦情が来ない"
    # 頭の項目は過去の分と同じ。メールはメールの頭も付く
    for c in cs:
        assert list(c["h"])[:6] == ["complaint_id", "msisdn", "received_at", "channel", "circle", "plan"]
        assert c["file"] == f"{c['h']['complaint_id']}.{'eml' if c['h']['channel'] == 'email' else 'txt'}"
        assert to_epoch(c["h"]["received_at"]) >= T0 and c["body"]
        if c["file"].endswith(".eml"):
            assert {"From", "To", "Subject", "Date", "Message-ID"} <= set(c["h"])
    assert len({c["h"]["complaint_id"] for c in cs}) == len(cs)
    # 苦情を出したのは、二重に引かれた加入者だけ(写しの記録に印がある人)
    hit = {msisdn10(r["msisdn"]) for f in live.files() for r in f["records"] if r["gt_incident_id"] == iid}
    assert {c["h"]["msisdn"] for c in ours} <= hit
    # 当たった人の全員ではない(気づかない人、問い合わせない人がいる)
    assert len({c["h"]["msisdn"] for c in ours}) < len(hit)
    # もう一度書いた苦情は、前の苦情の番号を添える
    ids = {c["h"]["complaint_id"] for c in cs}
    for c in ours:
        if by_file[c["file"]]["kind"] == "followup":
            assert any(i in c["body"] for i in ids)
    # 本文に正解の印は入れない
    assert not any(iid in c["body"] or "INC-GT" in c["body"] for c in cs)


def test_starts_without_past(small, tmp_path):
    """過去を作っていない世界(負荷試験で世界だけ作ったとき)からでも、いまから始める。過去の障害の段取りは使わない。"""
    d = tmp_path / "fresh"
    r = subprocess.run([str(engine_path()), "live", "--world", str(small.out / "world.json"), "--state", str(d / "state"),
                        "--inbox", str(d / "inbox"), "--dry-run", str(d / "m.jsonl"), "--peak-rate", "50", "--duration", "5",
                        "--report-every", "100000"], capture_output=True, text=True, timeout=120, check=True)
    res = json.loads(r.stdout.strip().splitlines()[-1])
    assert res["records"] > 0 and (d / "state" / "state.json").exists()
    st = json.loads((d / "state" / "state.json").read_text(encoding="utf-8"))
    assert st["injections"] == []


def test_flat_rate_ignores_the_daily_wave(small, tmp_path):
    """--flat-rate N: 夜中でも山の時間でも、毎秒 N 件(負荷試験で、山の速さを何時間も保つ)。"""
    out = {}
    for name, hour in (("night", "2026-12-14T21:00:00Z"), ("noon", "2026-12-15T06:00:00Z")):  # インド時間の 2:30 と 11:30
        d = tmp_path / name
        r = subprocess.run([str(engine_path()), "live", "--world", str(small.out / "world.json"), "--state", str(d / "state"),
                            "--inbox", str(d / "inbox"), "--dry-run", str(d / "m.jsonl"), "--flat-rate", "40",
                            "--clock-start", str(to_epoch(hour)), "--speed", "60", "--duration", "10", "--report-every", "100000"],
                           capture_output=True, text=True, timeout=120, check=True)
        out[name] = json.loads(r.stdout.strip().splitlines()[-1])["records"]
    assert 0.8 < out["night"] / out["noon"] < 1.25, out  # 波があれば夜中は山の 2 割ほどになる


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_tariff_release_overcharges_until_rollback(live, small, tmp_path):
    import httpx
    import uvicorn

    from opsim.ocs import create_app

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(tmp_path / "ocs.sqlite", small.out / "ocs_seed.json"), port=port,
                                           log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            httpx.get(f"{url}/health").raise_for_status()
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    try:
        live.start(T0, 60, 14, peak=20, ocs=url)
        time.sleep(1)
        iid = live.inject("tariff", rating_group="default", factor=2.0)
        targets = inject.statuses(live.state)[iid][0]["targets"]
        time.sleep(6)
        httpx.post(f"{url}/tariff-config/{targets['tariff_id']}/rollback",
                   json={"to_version": targets["good_version"]}).raise_for_status()  # 人が巻き戻す
        res = live.wait()
    finally:
        server.should_exit = True
        th.join(5)
    assert res["records"] > 0
    rel = [x for x in live.logs("TARIFF_RELEASE") if x["attrs"]["tariff"] == targets["tariff_id"]]
    assert len(rel) >= 2                                                      # 悪い版と、巻き戻した版
    bad = [r for f in live.files() for r in f["records"] if r["gt_incident_id"] == iid]
    assert bad and all(Decimal(r["rated_amount"]) == 2 * small.expected_amount(r) for r in bad)
    stop = next(x for x in live.labels() if x["injection_id"] == iid and x["event"] == "stop")
    assert stop["rolled_back_by_system"] is True


def test_stop_places_open_files_and_saves_state(live):
    """止める時(SIGTERM)は、開いているファイルも閉じて置き、状態を書いてから止まる。"""
    live.start(T0, 1, 60, peak=50)  # 壁時計の速さ
    time.sleep(3)
    live.proc.send_signal(signal.SIGTERM)
    res = live.wait()
    files = live.files()
    assert res["records"] > 0 and sum(len(f["records"]) for f in files) == res["records"]
    assert (live.state / "state.json").exists() and os.path.getsize(live.state / "state.bin") > 0


def test_rebase_sets_balances_and_keeps_later_usage(live):
    """状態を失ったあとの立て直し: CSV の残高(時刻 T)に、T のあとに使った分を足し引きして入れる。"""
    live.run(T0, 3600, 2)
    base = live.dir / "base.bin"
    base.write_bytes((live.state / "state.bin").read_bytes())   # T の写し
    st = json.loads((live.state / "state.json").read_text(encoding="utf-8"))
    live.run(int(st["time"]), 3600, 2)   # T のあとも使う
    st = json.loads((live.state / "state.json").read_text(encoding="utf-8"))
    subs = sorted({msisdn10(r["msisdn"]) for r in live.recharges()})[:20]
    csv = live.dir / "want.csv"
    csv.write_text("msisdn,balance\n" + "".join(f"{m},5000.00\n" for m in subs) + "0000000000,1.00\n", encoding="utf-8")
    n = len(live.recharges())
    live.run(int(st["time"]), 3600, 2, extra=["--rebase-csv", str(csv), "--rebase-base", str(base)])
    done = [json.loads(x) for x in live.stderr.splitlines() if '"rebase"' in x][0]
    assert done["rows"] == 21 and done["set"] == 20 and done["unknown_msisdn"] == 1
    # 入れた 20 人は、5000 を基に、T のあとに使った分だけ動いている(元の残高は数百ルピーまで)
    import struct
    raw = (live.state / "state.bin").read_bytes()
    bal = struct.unpack(f"<{len(raw) // 16}q", raw[: len(raw) // 2])
    near = [b for b in bal if 4000_00 < b <= 5000_00 + 2000_00]
    assert len(near) >= 20
    assert all(Decimal(4000) < r["balance_before"] for r in live.recharges()[n:] if msisdn10(r["msisdn"]) in subs)
    # 引数を付けたまま起き直しても、同じ直しは重ねない
    st = json.loads((live.state / "state.json").read_text(encoding="utf-8"))
    live.run(int(st["time"]), 3600, 1, extra=["--rebase-csv", str(csv), "--rebase-base", str(base)])
    assert '"skipped"' in live.stderr
