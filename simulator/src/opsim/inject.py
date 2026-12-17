"""デモの最中に障害を起こし、止め、何分で見つかったかを出す。動いている 送り手(`opsim-engine live`) に指示を渡す。

    python -m opsim.inject start fraud                         # 0円の不正(INC-GT-5 と同じ種類)
    python -m opsim.inject start drop --element med-gw-02 --minutes 20
    python -m opsim.inject start D7 --element med-msc-01       # 到着のシナリオの名前でも起こせる
    python -m opsim.inject list
    python -m opsim.inject stop INJ-0003                       # all で全部
    python -m opsim.inject report --bootstrap kafka:9092       # 起こしてから何分で見つかったか

指示は状態の場所(`--state`、送り手(`opsim-engine live`) と同じ)の `injections.json` に書く。送り手(`opsim-engine live`) が1秒ごとに読み、
起こしたこと・止めたこと・当たったファイルを評価専用のトピック `eval.label` に書く。

種類(`docs/demo-operator.md` に表):

| 種類 | 起きること | 主な値 |
|---|---|---|
| tariff | OCS に、文書より高い単価の版を出す(止めると前の版に戻す) | --tariff --rating-group --factor |
| drop | 装置が記録を落とす。ファイルごと消えることもある | --element --fraction --lost-files --stage |
| duplicate | 収集のやり直しで、同じファイルがもう一度届く(新しい record_id) | --element --lookback-minutes |
| partner-gap | 相手先との同期が止まり、ローミングが未課金で届く。一部は届かない | --partner --missing --no-unrated |
| fraud | クラスタの数回線が zr-social を大量に流し、0円で課金される | --cluster --lines --per-hour |
| delay | 装置のファイルが遅れて届く | --element --minutes-late |
| stall | 装置のファイルが届かなくなる。止めると溜まっていた分がまとめて届く | --element(all で全部) |
| surge | 量が何倍かになる | --element --service --circle --factor |
| decline | 量がゆっくり減る | --element --service --circle --per-hour |
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .common import resolve, to_epoch, ts

CONTROL_FILE = "injections.json"
KINDS = ("tariff", "drop", "duplicate", "partner-gap", "fraud", "delay", "stall", "surge", "decline")
DEGREE_KINDS = ("delay", "stall", "surge", "decline")  # 確定側の検査には掛からない(程度側の表で見る)

# 名前のある場面 → (種類, 既定の値, 自動で止めるまでの分)
SCENARIOS: dict[str, tuple[str, dict, float | None]] = {
    "GT1": ("tariff", {}, None),
    "GT2": ("drop", {}, None),
    "GT3": ("duplicate", {}, None),
    "GT4": ("partner-gap", {}, None),
    "GT5": ("fraud", {}, None),
    "C1": ("drop", {"fraction": 0.0, "lost_files": 0.5}, None),
    "C2": ("drop", {"stage": "transit", "fraction": 0.3, "lost_files": 0.0}, None),
    "C3": ("drop", {"stage": "mediation", "fraction": 0.3, "lost_files": 0.0}, None),
    "C4": ("partner-gap", {"unrated": False, "missing": 0.02}, None),
    "D2": ("delay", {"minutes": 30}, None),
    "D3": ("stall", {}, None),
    "D4": ("stall", {"element": "all"}, None),
    "D5": ("surge", {"factor": 3.0}, None),
    "D6": ("decline", {"per_hour": 0.05}, None),
    "D7": ("stall", {}, 60.0),
    "D8": ("delay", {"minutes": 90}, None),
}


@contextmanager
def _locked(state: Path):
    state.mkdir(parents=True, exist_ok=True)
    with open(state / ".injections.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = state / CONTROL_FILE
        ctl = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"next_no": 1, "items": []}
        yield ctl
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(ctl, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)


def statuses(state: Path) -> dict[str, list[dict]]:
    """送り手(複数いれば全員)が書いた障害の状態。→ id → [状態]"""
    out: dict[str, list[dict]] = {}
    for p in sorted(state.glob("status*.json")):
        try:
            for k, v in json.loads(p.read_text(encoding="utf-8")).items():
                out.setdefault(k, []).append(v)
        except (json.JSONDecodeError, OSError):
            continue
    return out


def start(state: Path, kind: str, params: dict, minutes: float | None, now: int | None = None,
          scenario: str | None = None, origin: str | None = None) -> dict:
    if kind not in KINDS:
        raise SystemExit(f"種類は {', '.join(KINDS)} か、場面の名前 {', '.join(SCENARIOS)}")
    with _locked(state) as ctl:
        item = {
            "id": f"INJ-{ctl['next_no']:04d}", "kind": kind, "params": params, "minutes": minutes,
            "requested_at": ts(now or int(time.time())), "stop_requested_at": None,
        }
        if scenario:
            item["scenario"] = scenario
        if origin:
            item["origin"] = origin   # background: 通信会社でいつも起きている小さな障害(操作ページが自分で起こす)
        ctl["next_no"] += 1
        ctl["items"].append(item)
    return item


def stop(state: Path, which: str, now: int | None = None) -> list[str]:
    stopped = []
    with _locked(state) as ctl:
        for item in ctl["items"]:
            if (which == "all" or item["id"] == which) and not item.get("stop_requested_at"):
                item["stop_requested_at"] = ts(now or int(time.time()))
                stopped.append(item["id"])
    return stopped


def set_rate(state: Path, peak_rate: float, flat: bool) -> dict:
    """流量を変える。送り手は止めずに、1秒以内に読む(山の毎秒の件数と、1日の波を使うか。flat なら、いつもこの件数)。"""
    if not 0 <= peak_rate <= 100_000:
        raise SystemExit("毎秒の件数は 0〜100,000")
    with _locked(state) as ctl:
        ctl["rate"] = {"peak_rate": float(peak_rate), "flat": bool(flat), "requested_at": ts(int(time.time()))}
        return dict(ctl["rate"])


def set_background(state: Path, enabled: bool) -> dict:
    """背景の障害(いつも 1〜2 個起きている小さな障害)を起こし続けるか。止めても、起きているものはそのまま終わりまで続く。"""
    with _locked(state) as ctl:
        ctl["background"] = {"enabled": bool(enabled), "requested_at": ts(int(time.time()))}
        return dict(ctl["background"])


def background_enabled(state: Path) -> bool:
    path = state / CONTROL_FILE
    ctl = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return bool((ctl.get("background") or {}).get("enabled", True))


def flow(state: Path) -> dict | None:
    """送り手が毎秒書く流れの様子(設定の山の件数、平らか、いまの割合、直近 3 秒の実際の毎秒の件数)。"""
    try:
        return json.loads((state / "flow.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def wait_applied(state: Path, inj_id: str, timeout: float = 8.0) -> list[dict]:
    end = time.time() + timeout
    while time.time() < end:
        st = statuses(state).get(inj_id)
        if st:
            return st
        time.sleep(0.5)
    return []


# ---------------------------------------------------------------- 何分で見つかったか


def read_topic(bootstrap: str, topic: str) -> list[dict]:
    """トピックを頭から今の終わりまで読む(読んだ位置は残さない)。"""
    from confluent_kafka import OFFSET_BEGINNING, Consumer, TopicPartition

    c = Consumer({
        "bootstrap.servers": bootstrap, "group.id": f"opsim-report-{uuid.uuid4()}", "enable.auto.commit": False,
        "isolation.level": "read_committed", "auto.offset.reset": "earliest",
    })
    meta = c.list_topics(topic, timeout=10).topics.get(topic)
    if meta is None or meta.error is not None:
        c.close()
        return []
    parts, ends = [], {}
    for p in meta.partitions:
        lo, hi = c.get_watermark_offsets(TopicPartition(topic, p), timeout=10)
        if hi > lo:
            parts.append(TopicPartition(topic, p, OFFSET_BEGINNING))
            ends[p] = hi
    out: list[dict] = []
    if parts:
        c.assign(parts)
        idle = 0
        while ends and idle < 20:
            msgs = c.consume(10000, timeout=1.0)
            if not msgs:
                idle += 1
                continue
            idle = 0
            for m in msgs:
                if m.error():
                    continue
                try:
                    out.append(json.loads(m.value()))
                except (json.JSONDecodeError, TypeError):
                    pass
                if m.offset() + 1 >= ends.get(m.partition(), 0):
                    ends.pop(m.partition(), None)
    c.close()
    return out


def _epoch(s: str) -> float:
    s = s.replace("+00:00", "Z")
    base, _, frac = s.rstrip("Z").partition(".")
    return to_epoch(base + "Z") + (float("0." + frac) if frac else 0.0)


def detection_report(labels: list[dict], findings: list[dict]) -> list[dict]:
    """起こした障害ごとに、いちばん早く見つけた finding と、起こしてからの時間。

    当たったかどうかは、finding の ref_id が、その障害のラベルの付いた記録(取り込みが eval.label に書く)か、
    その障害が当たったファイル(送り手(`opsim-engine live`) が eval.label に書く)を指しているかで決める。
    """
    inj: dict[str, dict] = {}
    for v in labels:
        if v.get("event") == "start":
            inj[v["injection_id"]] = {"start": v, "stop": None, "refs": set(), "files": set()}
    for v in labels:
        i = inj.get(v.get("injection_id") or v.get("gt_incident_id") or "")
        if i is None:
            continue
        if v.get("event") == "stop":
            i["stop"] = v
        elif v.get("event") == "file":
            i["files"].add(v["source_file"])
        elif "record_id" in v:
            i["refs"].add(v["record_id"])
    # 後から解消した finding(順序の入れ替わりで出た連番の飛びに、遅れたファイルが届いた など)は数えない
    resolved = {(f["control"], f.get("ref_id")) for f in findings if (f.get("detail") or {}).get("status") == "resolved"}
    out = []
    for iid, i in sorted(inj.items()):
        t0 = _epoch(i["start"]["at"])
        hits = []
        for f in findings:
            if (f["control"], f.get("ref_id")) in resolved:
                continue
            ref = str(f.get("ref_id") or "")
            src = str((f.get("dims") or {}).get("source_file") or "")
            if ref in i["refs"] or src in i["files"] or any(name in ref for name in i["files"]):
                when = _epoch(f["detected_at"])
                if when >= t0 - 60:
                    hits.append((when, f["control"]))
        hits.sort()
        row = {
            "injection_id": iid, "kind": i["start"]["kind"], "started_at": i["start"]["at"],
            "stopped_at": i["stop"]["at"] if i["stop"] else None,
            "labelled_records": len(i["refs"]), "files": len(i["files"]),
            "counts": (i["stop"] or {}).get("counts"),
            "first_detected_at": ts(int(hits[0][0])) if hits else None,
            "minutes_to_detect": round((hits[0][0] - t0) / 60, 1) if hits else None,
            "first_control": hits[0][1] if hits else None,
            "findings": len(hits), "controls": sorted({c for _, c in hits}),
        }
        if not hits and i["start"]["kind"] in DEGREE_KINDS:
            row["note"] = "程度側で見るもの。確定側の検査には掛からない(アラームは作らない)"
        out.append(row)
    return out


# ---------------------------------------------------------------- コマンド


def _params(a: argparse.Namespace) -> dict:
    keys = {
        "element": "element", "tariff": "tariff", "rating_group": "rating_group", "factor": "factor",
        "fraction": "fraction", "lost_files": "lost_files", "stage": "stage", "lookback_minutes": "lookback_minutes",
        "partner": "partner", "missing": "missing", "cluster": "cluster", "lines": "lines", "per_hour": "per_hour",
        "minutes_late": "minutes", "service": "service", "circle": "circle",
    }
    out = {dst: getattr(a, src) for src, dst in keys.items() if getattr(a, src) is not None}
    if a.no_unrated:
        out["unrated"] = False
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="動いている送り手(opsim-engine live)に障害を起こす")
    ap.add_argument("--state", default=os.environ.get("OPSIM_LIVE_STATE", "data/runtime/live"))
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("start", help="起こす")
    p.add_argument("kind", help=f"{' | '.join(KINDS)}、または場面の名前 {' '.join(SCENARIOS)}")
    p.add_argument("--minutes", type=float, default=None, help="この分だけ続けて自動で止める")
    p.add_argument("--element", help="装置(med-gw-02 など。stall は all も)")
    p.add_argument("--tariff")
    p.add_argument("--rating-group")
    p.add_argument("--factor", type=float, help="tariff: 単価の倍率 / surge: 量の倍率")
    p.add_argument("--fraction", type=float, help="drop: 落とす割合")
    p.add_argument("--lost-files", type=float, help="drop: ファイルごと消える割合")
    p.add_argument("--stage", choices=("both", "mediation", "transit"),
                   help="drop: mediation=中継の出口で落ちる(入出の差だけ) / transit=運ぶ途中で落ちる(件数の差だけ) / both")
    p.add_argument("--lookback-minutes", type=float, help="duplicate: 何分前までのファイルを読み直すか")
    p.add_argument("--partner")
    p.add_argument("--missing", type=float, help="partner-gap: 届かない割合")
    p.add_argument("--no-unrated", action="store_true", help="partner-gap: 未課金にはしない(届かないだけ)")
    p.add_argument("--cluster")
    p.add_argument("--lines", type=int, help="fraud: 回線の数")
    p.add_argument("--per-hour", type=float, help="fraud: 1回線の1時間の回数 / decline: 1時間に減る割合")
    p.add_argument("--minutes-late", type=float, help="delay: 何分遅れるか")
    p.add_argument("--service", choices=("voice", "sms", "data", "roaming"))
    p.add_argument("--circle")
    q = sp.add_parser("stop", help="止める")
    q.add_argument("id", help="INJ-0001 など。all で全部")
    sp.add_parser("list", help="起こしたものの一覧")
    f = sp.add_parser("rate", help="流量を変える(送り手は止めない)")
    f.add_argument("peak_rate", type=float, help="山の毎秒の件数(--flat なら、いつもこの件数)")
    f.add_argument("--flat", action="store_true", help="1日の波を使わない")
    r = sp.add_parser("report", help="起こしてから何分で見つかったか(eval.label と ra.finding を読む)")
    r.add_argument("--bootstrap", default=os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092"))
    a = ap.parse_args(argv)
    state = resolve(a.state)

    if a.cmd == "start":
        kind, params, minutes = a.kind, {}, a.minutes
        if a.kind == "D1":
            raise SystemExit("D1(装置ごとに届く時刻がずれる)はふだんの姿。起こすものはない")
        if a.kind in SCENARIOS:
            kind, base, auto = SCENARIOS[a.kind]
            params = dict(base)
            minutes = minutes if minutes is not None else auto
        params.update(_params(a))
        item = start(state, kind, params, minutes, scenario=a.kind if a.kind in SCENARIOS else None)
        applied = wait_applied(state, item["id"])
        print(json.dumps({"requested": item, "applied": applied or "送り手がまだ読んでいない(送り手が動けば起きる)"},
                         ensure_ascii=False, indent=1))
        if any(s.get("status") == "failed" for s in applied):
            sys.exit(1)
    elif a.cmd == "rate":
        print(json.dumps({"rate": set_rate(state, a.peak_rate, a.flat), "flow": flow(state)}, ensure_ascii=False))
    elif a.cmd == "stop":
        ids = stop(state, a.id)
        print(json.dumps({"stop_requested": ids}, ensure_ascii=False))
        if not ids:
            sys.exit(1)
    elif a.cmd == "list":
        path = state / CONTROL_FILE
        ctl = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"items": []}
        st = statuses(state)
        for item in ctl["items"]:
            item["applied"] = st.get(item["id"], [])
        print(json.dumps(ctl["items"], ensure_ascii=False, indent=1))
    else:
        rows = detection_report(read_topic(a.bootstrap, "eval.label"), read_topic(a.bootstrap, "ra.finding"))
        print(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
