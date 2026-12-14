#!/usr/bin/env python3
"""本番相当の量の測定で、受ける側の VM の段ごとの進み具合を一定の間隔で控え、まとめる(docs/scale-test.md)。

    python3 deploy/azure/scale/monitor.py watch --seconds 3600 --every 15 --out ~/scale/run.jsonl
    python3 deploy/azure/scale/monitor.py summary ~/scale/run.jsonl

控えるもの(1行1回):
- Kafka の読み手のグループごとの、読んだ位置・終わりの位置・遅れ(ra-intake = 取り込みの前段、ra-checks = 検査、
  racopilot-loader = 置き場への書き込み)。
- ClickHouse の表ごとの行数(置き場に入った数)。
- 部品ごとの CPU とメモリ(docker stats)。
- 程度側のキャッシュの見回りが1回にかかった時間(degree-refresh のログ)。

標準ライブラリだけで動く(VM の上の python3)。docker compose は標準入力を切り離して呼ぶ。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from pathlib import Path

ROOT = Path.home() / "capstone-v2"
C = ["docker", "compose", "-f", str(ROOT / "deploy" / "compose.yaml")]
GROUPS = {"ra-intake": "取り込み(op.* → ra.*)", "ra-checks": "検査(ra.* → finding・alarm)",
          "racopilot-loader": "置き場への書き込み(ra.* → ClickHouse・PostgreSQL)"}


def sh(args: list[str], timeout: int = 60) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL).stdout
    except subprocess.TimeoutExpired:
        return ""


def groups() -> dict:
    out = sh(C + ["exec", "-T", "kafka", "/opt/kafka/bin/kafka-consumer-groups.sh", "--bootstrap-server", "localhost:9092",
                  "--describe", "--all-groups"], timeout=90)
    res: dict = {}
    for line in out.splitlines():
        p = line.split()
        if len(p) < 6 or p[0] == "GROUP" or not p[2].isdigit():
            continue
        g, topic, cur, end = p[0], p[1], p[3], p[4]
        if g not in GROUPS or not end.isdigit():
            continue
        t = res.setdefault(g, {}).setdefault(topic, {"offset": 0, "end": 0})
        t["offset"] += int(cur) if cur.isdigit() else 0
        t["end"] += int(end)
    return res


def ch_rows() -> dict:
    q = "SELECT table, sum(rows) FROM system.parts WHERE database = 'ra' AND active GROUP BY table FORMAT TSV"
    out = sh(C + ["exec", "-T", "clickhouse", "clickhouse-client", "-q", q])
    return {a: int(b) for a, b in (line.split("\t") for line in out.splitlines() if "\t" in line)}


def stats() -> dict:
    out = sh(["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"])
    res = {}
    for line in out.splitlines():
        name, cpu, mem = line.split("\t")
        res[name.removeprefix("racopilot-").removesuffix("-1")] = {"cpu": float(cpu.rstrip("%") or 0), "mem": mem.split(" / ")[0]}
    return res


def degree(since: int) -> list[float]:
    out = sh(C + ["logs", "--no-log-prefix", "--since", f"{since}s", "degree-refresh"])
    return [float(m.group(2)) for m in re.finditer(r"区切り (\d+) 個を作り直した\(([\d.]+) 秒\)", out)]


def watch(a) -> None:
    out = Path(a.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    end = time.time() + a.seconds
    with open(out, "a", encoding="utf-8") as f:
        while time.time() < end:
            t = time.time()
            row = {"t": round(t, 1), "groups": groups(), "ch_rows": ch_rows(), "stats": stats(), "degree_s": degree(a.every + 5)}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            time.sleep(max(1.0, a.every - (time.time() - t)))


def summary(a) -> None:
    rows = [json.loads(x) for x in Path(a.file).expanduser().read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = [r for r in rows if r["groups"]]
    res: dict = {"samples": len(rows), "seconds": round(rows[-1]["t"] - rows[0]["t"]) if rows else 0, "stages": {}}

    def total(r, g, key, topics=None):
        return sum(v[key] for tp, v in r["groups"].get(g, {}).items() if topics is None or tp in topics)

    op_topics = {"op.usage.csv", "op.usage.fw", "op.recharge", "op.log", "op.settlement"}
    # 届いた速さ(op.* の終わりの位置の伸び)
    arrive = [(b["t"], (total(b, "ra-intake", "end", op_topics) - total(a_, "ra-intake", "end", op_topics)) / (b["t"] - a_["t"]))
              for a_, b in zip(rows, rows[1:]) if b["t"] > a_["t"]]
    res["arrival_peak_msgs_per_s"] = round(max((v for _, v in arrive), default=0))
    for g, name in GROUPS.items():
        rates, lags = [], []
        for a_, b in zip(rows, rows[1:]):
            dt = b["t"] - a_["t"]
            if dt <= 0 or g not in b["groups"] or g not in a_["groups"]:
                continue
            done = total(b, g, "offset") - total(a_, g, "offset")
            lag = total(b, g, "end") - total(b, g, "offset")
            rates.append(done / dt)
            lags.append(lag)
        backlogged = [r for r, lag in zip(rates, lags) if lag > 10000]
        res["stages"][g] = {
            "name": name,
            "max_lag_msgs": max(lags, default=0),
            "rate_while_backlogged_msgs_per_s": round(sorted(backlogged)[len(backlogged) // 2]) if backlogged else None,
            "best_rate_msgs_per_s": round(max(rates, default=0)),
            "samples_backlogged": len(backlogged),
        }
    # 置き場に入った速さ(ClickHouse の行の伸び、表ごと)
    ch = {}
    for a_, b in zip(rows, rows[1:]):
        dt = b["t"] - a_["t"]
        for tb, n in b["ch_rows"].items():
            ch.setdefault(tb, []).append((n - a_["ch_rows"].get(tb, n)) / dt)
    res["clickhouse_rows_per_s_best"] = {tb: round(max(v)) for tb, v in ch.items() if max(v, default=0) > 0}
    cpu: dict = {}
    for r in rows:
        for name, s in r["stats"].items():
            cpu.setdefault(name, []).append(s["cpu"])
    res["cpu_pct_median_and_max"] = {n: [round(sorted(v)[len(v) // 2]), round(max(v))] for n, v in sorted(cpu.items())
                                     if max(v) >= 5}
    deg = [x for r in rows for x in r["degree_s"]]
    res["degree_refresh_seconds"] = {"runs": len(deg), "max": max(deg, default=None),
                                     "median": sorted(deg)[len(deg) // 2] if deg else None}
    print(json.dumps(res, ensure_ascii=False, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    w = sp.add_parser("watch")
    w.add_argument("--seconds", type=float, default=3600)
    w.add_argument("--every", type=float, default=15)
    w.add_argument("--out", default="~/scale/run.jsonl")
    s = sp.add_parser("summary")
    s.add_argument("file")
    a = ap.parse_args()
    watch(a) if a.cmd == "watch" else summary(a)


if __name__ == "__main__":
    main()
