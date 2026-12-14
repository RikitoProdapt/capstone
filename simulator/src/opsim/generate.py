"""データセットを作る。

    uv run python -m opsim.generate --seed 7 --out data/generated

同じ種からは、いつも同じバイト列ができる。相対パスはリポジトリの根から解釈する。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import shutil
import time
from email.utils import formatdate
from pathlib import Path

from . import complaints as cmp
from . import formats as fmt
from . import incidents as inc
from .balance import build_recharges
from .common import CLEAN_DAYS, DAY, DAYS, END_DATE, SETTLEMENT_DELAY_S, money, resolve, sub_rng, ts, window, ymd
from .logs import build_logs, build_releases, build_secrets
from .pattern import load_pattern
from .tariffdoc import clauses, write_tariff_pdf
from .usage import Rec, TimeSampler, UFile, baseline, build_files, msisdn_as_written, number_files, rate_all, route, space_out
from .world import World, build_world

TARGETS = {"usage": 50_000, "recharges": 10_000, "complaints": 5_000, "logs": 10_000}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _json(path: Path, obj) -> None:
    _write(path, json.dumps(obj, ensure_ascii=False, indent=1) + "\n")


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


def build_settlement(world: World, recs: list[Rec]) -> dict[tuple[str, int], list[tuple[str, int, int]]]:
    """相手先から届く精算。相手先が見た件数と金額(こちらに届かなかった分も含む)。"""
    agg: dict[tuple[str, int], dict[str, list[int]]] = {}
    for r in recs:
        if not r.partner:
            continue
        day = r.start // DAY * DAY
        cell = agg.setdefault((r.partner, day), {}).setdefault(r.rg, [0, 0])
        cell[0] += 1
        cell[1] += r.rated if (r.rated is not None and r.state == "ok") else r.expected
    return {k: [(rg, v[rg][0], v[rg][1]) for rg in sorted(v)] for k, v in sorted(agg.items())}


def generate(seed: int, out: Path, landing: Path, raw: Path, derived: Path, scale: float = 1.0, quiet: bool = False) -> dict:
    t0 = time.time()
    win_start, win_end = window(END_DATE, DAYS)
    pattern = load_pattern(raw, derived)
    world = build_world(seed, scale, raw, pattern, win_start, win_end)
    sampler = TimeSampler(world, pattern, win_start, win_end)
    ctx = inc.Ctx(win_start, win_end)

    # 1. ふだんの利用と、不正の利用
    recs = baseline(world, sampler, sub_rng(seed, "usage"), round((TARGETS["usage"] - 250) * scale))
    inc.add_fraud(world, recs, sub_rng(seed, "inc5"), ctx)
    recs = space_out(recs, sub_rng(seed, "space"), win_end)
    ctx.fraud_recs = [r for r in ctx.fraud_recs if r.start < win_end]
    rate_all(world, recs)
    route(world, recs)
    inc.apply_fraud_rating(ctx)

    # 2. 課金の段階で起きるインシデント
    all_partner_side = recs
    recs = inc.apply_partner_gap(world, recs, sub_rng(seed, "inc4"), ctx)
    inc.apply_tariff_error(world, recs, sub_rng(seed, "inc1"), ctx)

    # 3. ファイルにして、ファイルの段階で起きるインシデント
    files = build_files(recs, sub_rng(seed, "files"))
    inc.apply_mediation_drop(world, files, sub_rng(seed, "inc2"), ctx)
    files += inc.apply_duplicates(world, files, sub_rng(seed, "inc3"), ctx)
    number_files(files)

    # 4. 残高とチャージ。届かなかった記録は課金されていない。未課金は 0。
    charges: dict[int, list[tuple[int, int]]] = {}
    for f in files:
        for r in f.present:
            if r.rated:
                charges.setdefault(r.sub.idx, []).append((r.start, r.rated))
    recharges, final_balance, opening = build_recharges(
        world, charges, sampler, sub_rng(seed, "recharge"), round(TARGETS["recharges"] * scale)
    )

    # 5. 精算、ログ、苦情
    settlement = build_settlement(world, all_partner_side)
    secrets = build_secrets(sub_rng(seed, "secrets"))
    releases = build_releases(world, ctx, sub_rng(seed, "releases"))
    logs = build_logs(world, files, ctx, releases, secrets, sub_rng(seed, "logs"), round(TARGETS["logs"] * scale))
    bitext = cmp.load_bitext(raw / "bitext" / "Bitext_Sample_Customer_Support_Training_Dataset_27K_responses-v11.csv")
    complaint_list, complaint_index = cmp.build_complaints(
        world, ctx, recharges, bitext, sub_rng(seed, "complaints"), round(TARGETS["complaints"] * scale)
    )

    # ---------------------------------------------------------------- 書き出し
    for d in (out / "usage", out / "settlement", landing / "complaints", landing / "tariffs", landing / "ref"):
        if d.exists():
            shutil.rmtree(d)
    (out / "ocs_state.sqlite").unlink(missing_ok=True)

    n_usage = n_csv = n_fw = 0
    for f in files:
        if f.lost:
            continue
        lines = file_lines(f)
        _write(out / "usage" / f.ne.label / f.name, "\n".join(lines) + "\n")
        n_usage += len(lines) - 2
        if f.ne.fmt == "csv":
            n_csv += 1
        else:
            n_fw += 1

    buf = io.StringIO()
    for r in recharges:
        buf.write(
            f'{{"recharge_id":"{r.rid}","msisdn":"{r.sub.msisdn}","channel":"{r.channel}","amount":{money(r.amount)},'
            f'"balance_before":{money(r.before)},"balance_after":{money(r.after)},"timestamp":"{ts(r.time)}"}}\n'
        )
    _write(out / "recharges.jsonl", buf.getvalue())
    _write(out / "logs.txt", "".join(line + "\n" for _, line in logs))

    n_stl_lines = 0
    for (pid, day), rows in settlement.items():
        name = fmt.settlement_file_name(pid, ymd(day))
        date = ymd(day, "-")
        lines = [f"#HDR,{name},{pid},{date}"]
        lines += [f"{pid},{date},roaming,{rg},{count},{money(amount)}" for rg, count, amount in rows]
        lines.append(f"#TRL,{name},{len(rows)}")
        n_stl_lines += len(rows)
        _write(out / "settlement" / name, "\n".join(lines) + "\n")

    # landing/
    sio = io.StringIO()
    w = csv.writer(sio, lineterminator="\n")
    w.writerow(
        ["msisdn", "imsi", "imei", "account_no", "name", "address", "id_doc_no", "circle", "tariff_id",
         "activation_date", "status", "email", "segment", "preferred_channel", "source_ref"]
    )
    for s in world.subscribers:
        w.writerow(
            [s.msisdn, s.imsi, s.imei, s.account_no, s.name, s.address, s.id_doc_no, s.circle, s.tariff_id,
             s.activation_date, s.status, s.email, s.segment, s.preferred_channel, s.src_ref]
        )
    _write(landing / "subscribers.csv", sio.getvalue())

    _write(
        landing / "ref" / "number_series.csv",
        "prefix4,circle\n" + "".join(f"{p},{c.code}\n" for c in world.circles for p in c.prefixes),
    )
    _write(
        landing / "ref" / "cells.csv",
        "cell_id,lat,lon,cell_cluster,circle\n"
        + "".join(f"{c.cell_id},{c.lat:.5f},{c.lon:.5f},{c.cluster},{c.circle}\n" for c in world.cells),
    )
    _write(
        landing / "ref" / "network_elements.csv",
        "ne_host,ip,kind,format,circles\n"
        + "".join(f"{e.host},{e.ip},{e.kind},{e.fmt},{'|'.join(e.circles)}\n" for e in world.elements),
    )

    for c in complaint_list:
        text = cmp.render(c)
        if c["ext"] == "eml":
            when = next(v for k, v in c["headers"] if k == "received_at")
            from .common import to_epoch

            text = text.replace(f"Date: {when}", f"Date: {formatdate(to_epoch(when), usegmt=True)}", 1)
        _write(landing / "complaints" / f"{c['id']}.{c['ext']}", text)

    (landing / "tariffs").mkdir(parents=True, exist_ok=True)
    tariffs_json = []
    for t in world.tariffs:
        pub = t.to_public()
        write_tariff_pdf(t, landing / "tariffs" / pub["source_doc"])
        pub["clauses"] = [{"clause_id": cid, "text": text} for cid, text in clauses(t)]
        tariffs_json.append(pub)
    _json(out / "tariffs.json", tariffs_json)

    # 正解と、漏れてはいけない値
    gt = {
        "seed": seed,
        "scale": scale,
        "window": {"start": ts(win_start), "end": ts(win_end), "clean_until": ts(win_start + CLEAN_DAYS * DAY)},
        "incidents": inc.ground_truth(world, ctx),
        "settlement_mismatch": _settlement_gt(ctx, settlement, files),
        "complaints": complaint_index,
    }
    gt["incidents"][3]["expected_controls"]["SETTLEMENT_MISMATCH"] = len(gt["settlement_mismatch"])
    _json(out / "ground_truth.json", gt)

    subs = world.subscribers
    partner_cells = sorted(c for p in world.partners for c in p.cells)
    hosts = sorted({e.host for e in world.elements} | {m for _, line in logs for m in _hosts_in(line)})
    sensitive = {
        "note": "下流(ra.*、分析用の置き場、検索の索引、LLM への入力、ログ)に現れてはいけない平文の値",
        "msisdns": [s.msisdn for s in subs],
        "imsis": [s.imsi for s in subs],
        "imeis": [s.imei for s in subs],
        "account_numbers": [s.account_no for s in subs],
        "names": sorted({s.name for s in subs} | set(complaint_index["embedded"]["names"])),
        "addresses": [s.address for s in subs],
        "id_document_numbers": [s.id_doc_no for s in subs],
        "emails": [s.email for s in subs],
        "cell_ids": [c.cell_id for c in world.cells] + partner_cells,
        "cell_coordinates": [f"{c.lat:.5f},{c.lon:.5f}" for c in world.cells],
        "ips": sorted({e.ip for e in world.elements} | set(world.peer_ips)),
        "hostnames": hosts,
        "api_keys": secrets["api_keys"],
        "passwords": secrets["passwords"],
        "bearer_tokens": secrets["bearer_tokens"],
        "secrets": secrets["secrets"],
        "session_tokens": secrets["tokens"],
        "complaint_embedded_phones": complaint_index["embedded"]["phones"],
    }
    _json(out / "seeded_sensitive.json", sensitive)

    # OCS の代役の初期状態
    _json(
        out / "ocs_seed.json",
        {
            "as_of": ts(win_end),
            "subscribers": {s.msisdn: {"balance": money(final_balance[s.idx]), "tariff_id": s.tariff_id} for s in subs},
            "tariff_config": [
                {
                    "tariff_id": r["tariff_id"], "config_version": r["config_version"], "released_at": ts(r["released_at"]),
                    "released_by": r["released_by"], "change_ref": r["change_ref"], "note": r["note"],
                    "rates": {rg: {"unit_size": us, "price_per_unit": money(p)} for rg, (us, p) in r["rates"].items()},
                    "zero_rated_groups": r["zero_rated"],
                }
                for r in releases
            ],
        },
    )

    counts = {
        "subscribers": len(subs),
        "usage_records": n_usage,
        "usage_files": n_csv + n_fw,
        "usage_files_csv": n_csv,
        "usage_files_fw": n_fw,
        "recharges": len(recharges),
        "complaints": len(complaint_list),
        "complaints_eml": sum(1 for c in complaint_list if c["ext"] == "eml"),
        "tariff_pdfs": len(world.tariffs),
        "log_lines": len(logs),
        "settlement_files": len(settlement),
        "settlement_lines": n_stl_lines,
    }
    counts["total_records"] = (
        counts["subscribers"] + n_usage + len(recharges) + len(complaint_list) + len(world.tariffs) + len(logs) + n_stl_lines
    )
    last_seq: dict[str, dict] = {}
    for f in files:
        e = last_seq.setdefault(f.ne.label, {"last_seq": 0, "records": 0, "host": f.ne.host, "ip": f.ne.ip, "format": f.ne.fmt})
        e["last_seq"] = max(e["last_seq"], f.seq)
        e["records"] += len(f.recs)
    manifest = {
        "seed": seed,
        "scale": scale,
        "window": gt["window"],
        "counts": counts,
        "incident_labelled_records": {i["gt_incident_id"]: i["labelled_record_count"] for i in gt["incidents"]},
        "elements": last_seq,
        "sha256": {
            "recharges.jsonl": hashlib.sha256((out / "recharges.jsonl").read_bytes()).hexdigest(),
            "logs.txt": hashlib.sha256((out / "logs.txt").read_bytes()).hexdigest(),
        },
    }
    _json(out / "manifest.json", manifest)
    if not quiet:
        print(json.dumps({"counts": counts, "incidents": _summary(gt), "seconds": round(time.time() - t0, 1)}, indent=1))
    return manifest


def _hosts_in(line: str) -> list[str]:
    import re

    return re.findall(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.opnet\.example", line)


def _settlement_gt(ctx: inc.Ctx, settlement: dict, files: list[UFile]) -> list[dict]:
    """精算の行のうち、こちらの合計と合わないもの。"""
    ours: dict[tuple[str, int, str], list[int]] = {}
    for f in files:
        if f.copy_of is not None:
            continue
        for r in f.present:
            if r.partner:
                cell = ours.setdefault((r.partner, r.start // DAY * DAY, r.rg), [0, 0])
                cell[0] += 1
                cell[1] += r.rated or 0
    out = []
    for (pid, day), rows in settlement.items():
        for rg, count, amount in rows:
            mine = ours.get((pid, day, rg), [0, 0])
            if mine[0] != count or mine[1] != amount:
                out.append(
                    {
                        "file": fmt.settlement_file_name(pid, ymd(day)), "partner_id": pid, "usage_date": ymd(day, "-"),
                        "rating_group": rg, "partner_count": count, "partner_amount": amount / 100,
                        "our_count": mine[0], "our_amount": mine[1] / 100,
                        "arrives_at": ts(day + SETTLEMENT_DELAY_S),
                    }
                )
    return out


def _summary(gt: dict) -> list[dict]:
    return [
        {
            "id": i["gt_incident_id"], "type": i["type"], "labelled": i["labelled_record_count"],
            "absent": i.get("absent_record_count", 0), "over": i["expected_over_amount"],
            "under": i["expected_under_amount"], "controls": i["expected_controls"],
            "subscribers": len(i["affected_msisdns"]), "window": i["window"],
        }
        for i in gt["incidents"]
    ]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="事業者側のデータセットを作る")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="data/generated")
    ap.add_argument("--landing", default=None, help="既定は --out の隣の landing/")
    ap.add_argument("--raw", default="data/raw", help="公開データの場所")
    ap.add_argument("--derived", default="data/derived", help="ミラノの集計の置き場")
    ap.add_argument("--scale", type=float, default=1.0, help="件数の倍率(テスト用に小さくできる)")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    out = resolve(a.out)
    landing = resolve(a.landing) if a.landing else out.parent / "landing"
    generate(a.seed, out, landing, resolve(a.raw), resolve(a.derived), a.scale, a.quiet)


if __name__ == "__main__":
    main()
