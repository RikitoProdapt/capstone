"""復旧の訓練。動いている Kafka と OCS の代役に対して、悪い料金リリースを生で起こす。

    uv run python -m opsim.drill bad-tariff-release --bootstrap localhost:9092 --ocs http://localhost:8090

流れ:
 1. OCS に、あるタリフの roam-data の単価を何倍かにした新しい版を出す(`POST /tariff-config/{id}/release`)。
 2. `op.log` に TARIFF_RELEASE の行を流す。
 3. そのタリフの加入者のローミング利用を、いまの時刻で `op.usage.csv` に流し続ける。
    料金は毎回 OCS の「いま有効な版」を見て計算する。だから巻き戻されるまでは取りすぎになり、
    巻き戻されたあとは正しい料金に戻る。
 4. 巻き戻しを見つけたら、正しい料金のファイルをあと数個流して終わる。

`--dry-run <jsonl>` を付けると Kafka に送らず、メッセージをファイルに書く(OCS は要る)。
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
import time
from pathlib import Path

import httpx

from . import formats as fmt
from .common import money, resolve, ts
from .emit import JsonlSink, KafkaSink, ensure_topics
from .usage import draw_quantity

DRILL_LABEL = "DRILL-1"  # gt_incident_id。評価用の印
STATE_FILE = "drill_state.json"


def _doc_rates(data_dir: Path, tariff_id: str) -> dict[str, tuple[int, int]]:
    for t in json.loads((data_dir / "tariffs.json").read_text(encoding="utf-8")):
        if t["tariff_id"] == tariff_id:
            return {r["rating_group"]: (r["unit_size"], round(r["price_per_unit"] * 100)) for r in t["rates"]}
    raise SystemExit(f"tariffs.json に {tariff_id} がない")


def _active_rates(cfg: dict) -> dict[str, tuple[int, int]]:
    return {r["rating_group"]: (r["unit_size"], round(r["price_per_unit"] * 100)) for r in cfg["rates"]}


def _charge(rates: dict, rg: str, qty: int) -> int:
    unit_size, price = rates[rg]
    return -(-qty // unit_size) * price


def bad_tariff_release(
    client: httpx.Client,
    sink,
    data_dir: Path,
    landing_dir: Path,
    tariff_id: str | None = None,
    factor: float = 3.0,
    interval: float = 2.0,
    records_per_file: int = 20,
    max_files: int = 300,
    after_rollback_files: int = 3,
    seed: int | None = None,
    on_file=None,
    sleep=time.sleep,
    now=lambda: int(time.time()),
) -> dict:
    rng = random.Random(seed)
    gt = json.loads((data_dir / "ground_truth.json").read_text(encoding="utf-8"))
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    with open(landing_dir / "subscribers.csv", newline="", encoding="utf-8") as f:
        all_subs = [r for r in csv.DictReader(f) if r["status"] == "active"]
    if tariff_id is None:
        # 既定は、データセットのインシデント1とは別の、加入者がいちばん多いタリフ(いま正しく動いているもの)。
        counts: dict[str, int] = {}
        for r in all_subs:
            if r["tariff_id"] != gt["incidents"][0]["dims"]["tariff_id"]:
                counts[r["tariff_id"]] = counts.get(r["tariff_id"], 0) + 1
        tariff_id = max(sorted(counts), key=lambda t: counts[t])
    doc = _doc_rates(data_dir, tariff_id)
    subs = [r for r in all_subs if r["tariff_id"] == tariff_id]
    if not subs:
        raise SystemExit(f"{tariff_id} の加入者がいない")
    with open(landing_dir / "ref" / "network_elements.csv", newline="", encoding="utf-8") as f:
        elements = list(csv.DictReader(f))
    roam = next(e for e in elements if e["kind"] == "roaming-mediation")
    cfg_host = next(e for e in elements if e["kind"] == "config-release")
    label = roam["ne_host"].split(".")[0]
    partners = sorted({p.name.split("_")[1] for p in (data_dir / "settlement").glob("STL_*.csv")})
    partners = [p for p in partners if p != gt["incidents"][3]["dims"]["partner_id"]] or partners

    # 連番と record_id は、作ったデータの続きから。訓練をやり直しても重ならないように状態を残す。
    state_path = data_dir / STATE_FILE
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    seq = state.get("seq", manifest["elements"][label]["last_seq"])
    counter = state.get("counter", manifest["elements"][label]["records"])
    log_no = state.get("log_no", manifest["counts"]["log_lines"])

    def send_log(host: dict, level: str, comp: str, event: str, attrs: dict, msg: str) -> None:
        nonlocal log_no
        log_no += 1
        t = now()
        sink.send(t, "op.log", host["ne_host"], log_no, fmt.log_line(ts(t), host["ne_host"], host["ip"], level, comp, event, attrs, msg))

    # 1. 悪いリリース
    before = client.get(f"/tariff-config/{tariff_id}").raise_for_status().json()
    good_version = before["active_version"]
    if _active_rates(before)["roam-data"] != doc["roam-data"]:
        raise SystemExit(f"{tariff_id} の料金設定はすでにタリフ文書と違う。先に巻き戻すか、--tariff で別のタリフを選ぶ")
    unit_size, price = doc["roam-data"]
    bad_price = round(price * factor)
    released_by = f"u_drill_{rng.randint(10, 99)}"
    rel = client.post(
        f"/tariff-config/{tariff_id}/release",
        json={
            "rates": {"roam-data": {"unit_size": unit_size, "price_per_unit": bad_price / 100}},
            "released_by": released_by, "note": "recovery drill: bad roam-data rate", "change_ref": f"CR-DRILL-{rng.randint(1000, 9999)}",
        },
    ).raise_for_status().json()
    bad_version = rel["active_version"]
    # 2. リリースのログ
    send_log(cfg_host, "INFO", "charging", "TARIFF_RELEASE",
             {"tariff": tariff_id, "config_version": bad_version, "released_by": released_by},
             "charging config release applied: roaming zone table refresh (drill)")

    # 3. 利用を流し続ける
    result = {
        "tariff_id": tariff_id, "good_version": good_version, "bad_version": bad_version,
        "released_at": ts(now()), "files_over_charged": 0, "files_correct_after_rollback": 0,
        "records_over_charged": 0, "over_amount": 0.0, "rollback_seen_at": None, "active_version_at_end": bad_version,
    }
    over = 0
    remaining_after = None
    for _ in range(max_files):
        cfg = client.get(f"/tariff-config/{tariff_id}").raise_for_status().json()
        rates = _active_rates(cfg)
        wrong = rates["roam-data"] != doc["roam-data"]
        result["active_version_at_end"] = cfg["active_version"]
        if not wrong and remaining_after is None:
            remaining_after = after_rollback_files
            result["rollback_seen_at"] = ts(now())
        if remaining_after is not None:
            if remaining_after <= 0:
                break
            remaining_after -= 1

        t = now()
        seq += 1
        day = time.strftime("%Y%m%d", time.gmtime(t))
        name = fmt.usage_file_name(label, day, seq, "csv")
        lines = [fmt.csv_header(name, roam["ne_host"], seq, ts(t))]
        starts = sorted(t - rng.randint(1, max(2, int(interval * 30))) for _ in range(records_per_file))
        for start in starts:
            s = rng.choice(subs)
            rg = rng.choices(("roam-data", "roam-voice", "roam-sms"), (0.7, 0.2, 0.1))[0]
            qty = draw_quantity(rng, rg)
            charged = _charge(rates, rg, qty)
            is_over = wrong and rg == "roam-data"
            if is_over:
                over += charged - _charge(doc, rg, qty)
                result["records_over_charged"] += 1
            counter += 1
            lines.append(
                fmt.csv_record(
                    {
                        "record_id": f"R1{day[2:]}{counter:09d}", "msisdn": "+91" + s["msisdn"], "imsi": s["imsi"],
                        "imei": s["imei"], "service": "roaming", "start_time": ts(start), "quantity": qty,
                        "cell_id": f"X{rng.choice(partners)[:2]}-DRL-{rng.randint(100, 999):05d}", "tariff_id": tariff_id,
                        "rated_amount": money(charged), "rating_group": rg, "partner_id": rng.choice(partners),
                        "gt_incident_id": DRILL_LABEL if is_over else "",
                    }
                )
            )
        lines.append(fmt.csv_trailer(name, records_per_file))
        for n, line in enumerate(lines, 1):
            sink.send(t, "op.usage.csv", name, n, line)
        send_log(roam, "INFO", "mediation", "FILE_CLOSE",
                 {"file": name, "seq": seq, "records_in": records_per_file, "records_out": records_per_file}, "file closed")
        result["files_over_charged" if wrong else "files_correct_after_rollback"] += 1
        state_path.write_text(json.dumps({"seq": seq, "counter": counter, "log_no": log_no}), encoding="utf-8")
        if hasattr(sink, "producer"):
            sink.producer.flush(10)
        if on_file is not None:
            on_file(result)
        sleep(interval)
    result["over_amount"] = over / 100
    sink.close()
    return result


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="復旧の訓練")
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("bad-tariff-release", help="悪い料金リリースを起こし、巻き戻されるまで取りすぎの利用を流す")
    p.add_argument("--bootstrap", default="localhost:9092")
    p.add_argument("--ocs", default="http://localhost:8090")
    p.add_argument("--data", default="data/generated")
    p.add_argument("--landing", default=None)
    p.add_argument("--tariff", default=None, help="既定はインシデント1とは別の、加入者がいちばん多いタリフ")
    p.add_argument("--factor", type=float, default=3.0, help="roam-data の単価を何倍にするか")
    p.add_argument("--interval", type=float, default=2.0, help="ファイルを出す間隔(秒)")
    p.add_argument("--records-per-file", type=int, default=20)
    p.add_argument("--max-files", type=int, default=300, help="巻き戻されなくても、この数で止める")
    p.add_argument("--after-rollback-files", type=int, default=3)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--dry-run", default=None, metavar="JSONL")
    a = ap.parse_args(argv)

    data_dir = resolve(a.data)
    landing = resolve(a.landing) if a.landing else data_dir.parent / "landing"
    if a.dry_run:
        sink = JsonlSink(resolve(a.dry_run))
    else:
        ensure_topics(a.bootstrap, 3, ("op.usage.csv", "op.log"))
        sink = KafkaSink(a.bootstrap)
    with httpx.Client(base_url=a.ocs, timeout=10) as client:
        result = bad_tariff_release(
            client, sink, data_dir, landing, a.tariff, a.factor, a.interval, a.records_per_file,
            a.max_files, a.after_rollback_files, a.seed,
        )
    print(json.dumps(result, indent=1))
    if result["rollback_seen_at"] is None:
        print("巻き戻しを見ないまま止めた", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
