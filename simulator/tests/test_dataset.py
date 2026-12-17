"""生成物そのものを読み戻して確かめる。"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from decimal import Decimal

import pytest
from pypdf import PdfReader

from opsim import formats as fmt
from opsim.common import resolve, to_epoch
from opsim.generate import generate

from conftest import PEAK, SCALE, _raw, usage_line


def _tree_hash(*roots) -> dict[str, str]:
    out = {}
    for root in roots:
        for p in sorted(root.rglob("*")):
            if p.is_file():
                out[f"{root.name}/{p.relative_to(root).as_posix()}"] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def test_deterministic(tmp_path):
    """同じ種からは同じバイト列(PDF も含む)。種を変えると変わる。"""
    trees = []
    for name, seed in (("a", 11), ("b", 11), ("c", 12)):
        generate(seed, tmp_path / name / "generated", tmp_path / name / "landing", _raw(), resolve("data/derived"), 0.05,
                 quiet=True, peak_rate=0.1)
        trees.append(_tree_hash(tmp_path / name / "generated", tmp_path / name / "landing"))
    assert len(trees[0]) > 500
    assert trees[0] == trees[1]
    assert trees[0] != trees[2]


def test_volumes_small(small):
    """量は山の毎秒の件数 × 1日の波(平均は山の 6 割ほど)× 14日。チャージは利用の数 %(ふだんの額面で入れるので、
    数日に1回。課題文の 5,000 万人で1日 400 万件は、利用の 0.4% ほど)。"""
    c = small.manifest["counts"]
    expected = PEAK * 0.58 * 14 * 86400
    assert abs(c["usage_records"] - expected) < expected * 0.15
    assert 0.004 * c["usage_records"] < c["recharges"] < 0.06 * c["usage_records"]
    assert c["complaints"] == 5_000 * SCALE
    assert abs(c["subscribers"] - 7043 * SCALE) <= 1
    assert c["tariff_pdfs"] == 30
    assert small.manifest["peak_rate"] == PEAK
    assert c["usage_files_csv"] > 0 and c["usage_files_fw"] > 0
    assert len(small.records) + small.bad_lines == c["usage_records"] and len(small.recharges) == c["recharges"]
    assert 0 < small.bad_lines == c["usage_bad_lines"] == len(small.gt["bad_lines"]) < c["usage_records"] * 0.001  # 壊れた行はごくまれ
    for b in small.gt["bad_lines"]:  # 正解の一覧は、ファイルの中の壊れた行を指す
        f = next(x for x in small.files if x["name"] == b["file"])
        assert usage_line(f["lines"][b["line"] - 1], f["fmt"])[0] == "BAD"
    assert len(small.log_lines) == c["log_lines"]


def test_format_round_trip(ds):
    """自分の csv と固定長を読み戻し、もう一度書くと同じ行になる。名前、ヘッダ、型も取り決めどおり。"""
    ts_re = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
    hosts = {e["ne_host"]: e for e in ds.elements}
    ids = set()
    for f in ds.files:
        h = f["header"]
        label = h["ne_host"].split(".")[0]
        m = re.fullmatch(rf"USG_{re.escape(label)}_(\d{{8}})_(\d{{6}})\.(csv|dat)", f["name"])
        assert m and int(m.group(2)) == h["seq"] and h["file"] == f["name"] == f["trailer"]["file"]
        assert hosts[h["ne_host"]]["format"] == f["fmt"] == ("csv" if m.group(3) == "csv" else "fw")
        assert ts_re.match(h["created_utc"])
        assert len(f["records"]) <= 200
        for line in f["lines"][1:-1]:
            k, r = usage_line(line, f["fmt"])
            if k != "RECORD":
                continue  # ふだんから混ざる壊れた行
            again = fmt.csv_record(r) if f["fmt"] == "csv" else fmt.fw_record(r)
            assert again == line
            assert r["start_time"] <= h["created_utc"]  # まだ起きていない記録は入らない
            assert ts_re.match(r["start_time"]) and int(r["quantity"]) > 0
            assert r["service"] in ("voice", "sms", "data", "roaming")
            assert (r["partner_id"] != "") == (r["service"] == "roaming")
            assert r["rated_amount"] == "" or re.fullmatch(r"\d+\.\d\d", r["rated_amount"])
            assert r["record_id"] not in ids
            ids.add(r["record_id"])
        if f["fmt"] == "fw":
            assert len(f["lines"][0]) == 107 and len(f["lines"][-1]) == 49
            assert all(len(x) == 163 for x in f["lines"][1:-1] if usage_line(x, "fw")[0] == "RECORD")
    kinds = {e["kind"]: e["format"] for e in ds.elements}
    assert kinds["voice-mediation"] == kinds["sms-mediation"] == "fw"
    assert kinds["data-gateway"] == kinds["roaming-mediation"] == "csv"


def test_reference_tables(ds):
    assert set(ds.series.values()) == {f"CIRCLE{i:02d}" for i in range(1, 23)}
    assert all(re.fullmatch(r"[6-9]\d{3}", p) for p in ds.series)
    assert any(c["cell_cluster"] == "C-118" for c in ds.cells.values())
    assert all(re.fullmatch(r"C-\d{3}", c["cell_cluster"]) for c in ds.cells.values())
    assert all(e["ne_host"].endswith(".opnet.example") for e in ds.elements)
    for s in ds.subscribers:
        assert re.fullmatch(r"[6-9]\d{9}", s["msisdn"]) and ds.series[s["msisdn"][:4]] == s["circle"]
        assert len(s["imsi"]) == 15 and len(s["imei"]) == 15
    assert len({s["msisdn"] for s in ds.subscribers}) == len(ds.subscribers)
    # 利用記録の番号は台帳にあり、ホームのセルは参照表にある
    known = {s["msisdn"]: s for s in ds.subscribers}
    for r in ds.records:
        assert known[r["msisdn10"]]["tariff_id"] == r["tariff_id"]
        if r["service"] != "roaming":
            assert ds.cells[r["cell_id"]]["circle"] == known[r["msisdn10"]]["circle"]


def test_clean_rating(ds):
    """ラベルのない記録はすべて、料金表から計算した額と一致する。0円になるのは zero-rated だけ。"""
    n = 0
    for r in ds.records:
        if r["gt_incident_id"] in ("", "INC-GT-3"):  # 二重課金の写しも、額そのものは正しい
            assert Decimal(r["rated_amount"]) == ds.expected_amount(r), r
            if Decimal(r["rated_amount"]) == 0:
                assert r["rating_group"] in ds.tariffs[r["tariff_id"]]["zero_rated_groups"]
            n += 1
    assert n > len(ds.records) * 0.9


def test_first_ten_days_are_clean(ds):
    """先頭10日にはインシデントのラベルも、確定側の検査が鳴る材料もない。"""
    clean_until = ds.gt["window"]["clean_until"]
    assert ds.gt["window"]["end"] == "2026-12-14T00:00:00Z" and ds.gt["window"]["start"] == "2026-11-30T00:00:00Z"
    assert all(r["start_time"] >= clean_until for r in ds.records if r["gt_incident_id"])
    assert all(ds.gt["window"]["start"] <= r["start_time"] < ds.gt["window"]["end"] for r in ds.records)
    seen = set()
    last_seq = {}
    for f in sorted(ds.files, key=lambda f: (f["header"]["ne_host"], f["header"]["seq"])):
        if f["header"]["created_utc"] >= clean_until:
            continue
        host = f["header"]["ne_host"]
        assert f["header"]["seq"] == last_seq.get(host, 0) + 1
        last_seq[host] = f["header"]["seq"]
        assert f["trailer"]["record_count"] == len(f["records"]) + f["bad"]
        for r in f["records"]:
            key = (r["msisdn10"] if "msisdn10" in r else r["msisdn"], r["service"], r["start_time"], r["quantity"])
            assert key not in seen
            seen.add(key)
    for log in ds.logs:
        if log["ts"] < clean_until:
            assert log["event"] not in ("RATING_ERROR", "COLLECT_TIMEOUT", "REPROCESS_START")
            if log["event"] == "FILE_CLOSE":
                assert log["attrs"]["records_in"] == log["attrs"]["records_out"]
            if log["event"] == "PARTNER_SYNC":
                assert log["attrs"]["status"] == "OK"
    assert all(m["usage_date"] + "T00:00:00Z" >= clean_until for m in ds.gt["settlement_mismatch"])


def test_balance_arithmetic_and_continuity(ds):
    """before + amount == after。前のチャージ後の残高 − その間の課金 == 次の before。小数2桁で厳密に。"""
    usage = defaultdict(list)
    for r in ds.records:
        if r["rated_amount"]:
            usage[r["msisdn10"]].append((r["true_start"], Decimal(r["rated_amount"])))
    for b in ds.gt["bad_lines"]:  # 壊れた行も課金はされている(正解の一覧から足す)
        if b["rated"] is not None:
            usage[b["msisdn"]].append((b["start"], Decimal(str(b["rated"])).quantize(Decimal("0.01"))))
    by_sub = defaultdict(list)
    for rc in ds.recharges:
        assert rc["balance_before"] + rc["amount"] == rc["balance_after"]
        assert rc["channel"] in ("retail", "wallet", "partner") and rc["amount"] > 0
        assert rc["balance_before"] >= 0
        by_sub[rc["msisdn"]].append(rc)
    assert len({rc["recharge_id"] for rc in ds.recharges}) == len(ds.recharges)
    assert {rc["channel"] for rc in ds.recharges} == {"retail", "wallet", "partner"}
    checked = 0
    broken = 0  # 壊れた行で読めなかった利用が、間に挟まっているもの
    for msisdn, rcs in by_sub.items():
        rcs.sort(key=lambda x: x["timestamp"])
        times = [x["timestamp"] for x in rcs]
        assert len(set(times)) == len(times)
        assert not set(times) & {t for t, _ in usage[msisdn]}  # チャージと利用が同じ秒に並ばない
        for prev, nxt in zip(rcs, rcs[1:]):
            spent = sum(a for t, a in usage[msisdn] if prev["timestamp"] < t < nxt["timestamp"])
            if prev["balance_after"] - spent != nxt["balance_before"]:
                broken += 1
            checked += 1
    assert checked > len(ds.recharges) * 0.2 and broken == 0


def test_settlement_matches_usage_except_incident(ds):
    ours = defaultdict(lambda: [0, Decimal(0)])
    for r in ds.records:
        if r["partner_id"] and r["gt_incident_id"] != "INC-GT-3":
            cell = ours[(r["partner_id"], r["true_start"][:10], r["rating_group"])]
            cell[0] += 1
            cell[1] += Decimal(r["rated_amount"] or "0")
    bad = set()
    n = 0
    for path in sorted((ds.out / "settlement").glob("STL_*.csv")):
        lines = [fmt.parse_settlement_line(x) for x in path.read_text(encoding="utf-8").splitlines()]
        head, body, trail = lines[0][1], [x[1] for x in lines[1:-1]], lines[-1][1]
        assert path.name == head["file"] == trail["file"] == fmt.settlement_file_name(head["partner_id"], head["usage_date"].replace("-", ""))
        assert trail["line_count"] == len(body)
        for row in body:
            n += 1
            mine = ours[(row["partner_id"], row["usage_date"], row["rating_group"])]
            # 相手先の額は為替と端数で ±0.4% ずれる(ふだんのこと)。それを超えるか、件数が違えば食い違い
            if mine[0] != row["record_count"] or abs(mine[1] - Decimal(row["settled_amount"])) > mine[1] * Decimal("0.0041") + Decimal("0.01"):
                bad.add((row["partner_id"], row["usage_date"], row["rating_group"]))
    listed = {(m["partner_id"], m["usage_date"], m["rating_group"]) for m in ds.gt["settlement_mismatch"]}
    roam_bad = sum(f["bad"] for f in ds.files if f["header"]["ne_host"].startswith("med-roam"))
    assert n > 50 and listed <= bad and listed and len(bad - listed) <= roam_bad  # 壊れた行で読めなかった分だけ
    bad = listed
    assert {p for p, _, _ in bad} == {ds.incident(4)["dims"]["partner_id"]}


def test_incident_1_tariff_error(ds):
    i = ds.incident(1)
    recs = ds.by_label()["INC-GT-1"]
    assert len(recs) == i["labelled_record_count"] > 0
    assert {r["tariff_id"] for r in recs} == {i["dims"]["tariff_id"]} and {r["rating_group"] for r in recs} == {"roam-data"}
    over = sum(Decimal(r["rated_amount"]) - ds.expected_amount(r) for r in recs)
    assert all(Decimal(r["rated_amount"]) > ds.expected_amount(r) for r in recs)
    assert over == Decimal(str(i["expected_over_amount"]))
    assert {r["msisdn10"] for r in recs} == set(i["affected_msisdns"])
    # 直前に、そのタリフの TARIFF_RELEASE がある
    rel = [x for x in ds.logs if x["event"] == "TARIFF_RELEASE" and x["attrs"]["tariff"] == i["dims"]["tariff_id"]]
    assert rel and rel[-1]["ts"] == i["window"]["start"] <= min(r["start_time"] for r in recs)
    assert int(rel[-1]["attrs"]["config_version"]) == i["detail"]["config_version_bad"]
    assert to_epoch(min(r["start_time"] for r in recs)) - to_epoch(rel[-1]["ts"]) < 86400
    # 同じタリフの、リリース前の roam-data は正しい
    before = [r for r in ds.records if r["tariff_id"] == i["dims"]["tariff_id"] and r["rating_group"] == "roam-data" and r["start_time"] < i["window"]["start"]]
    assert before and all(Decimal(r["rated_amount"]) == ds.expected_amount(r) for r in before)
    # ほかのタリフにもリリースがあり、紛らわしい
    assert len({x["attrs"]["tariff"] for x in ds.logs if x["event"] == "TARIFF_RELEASE"}) >= 5


def test_incident_2_mediation_drop(ds):
    i = ds.incident(2)
    host = i["dims"]["ne_host"]
    assert len(i["dims"]["circles"]) == 4
    files = sorted((f for f in ds.files if f["header"]["ne_host"] == host), key=lambda f: f["header"]["seq"])
    seqs = [f["header"]["seq"] for f in files]
    gaps = [(a, b) for a, b in zip(seqs, seqs[1:]) if b != a + 1]
    assert len(gaps) == i["expected_controls"]["FILE_SEQUENCE_GAP"] > 0
    lost = {x["seq"] for x in i["detail"]["lost_files"]}
    assert lost == {s for a, b in gaps for s in range(a + 1, b)}
    present = {f["name"]: len(f["records"]) + f["bad"] for f in files}
    mism = {f["name"]: (f["trailer"]["record_count"], present[f["name"]]) for f in files if f["trailer"]["record_count"] != present[f["name"]]}
    assert mism == {x["file"]: (x["declared"], x["present"]) for x in i["detail"]["files_with_count_mismatch"]}
    closes = {x["attrs"]["file"]: x for x in ds.logs if x["event"] == "FILE_CLOSE" and x["attrs"]["records_in"] != x["attrs"]["records_out"]}
    assert set(closes) == set(mism)
    for name, (declared, present) in mism.items():
        assert (int(closes[name]["attrs"]["records_in"]), int(closes[name]["attrs"]["records_out"])) == (declared, present)
    # 落ちた記録は届いていない。正解には、取り漏れの額と一緒に残っている
    dropped = i["detail"]["dropped_records"]
    assert len(dropped) == i["absent_record_count"] > 0
    present_ids = {r["record_id"] for r in ds.records}
    assert not present_ids & {d["record_id"] for d in dropped}
    assert sum(Decimal(str(d["expected_amount"])) for d in dropped) == Decimal(str(i["expected_under_amount"]))
    assert {d["circle"] for d in dropped} <= set(i["dims"]["circles"])
    assert all(i["window"]["start"] <= d["start_time"] < i["window"]["end"] for d in dropped)
    # その時間帯に、その装置で届いた記録は、落ちた記録よりずっと少ない(約9割が落ちた)
    survived = [r for f in files for r in f["records"] if i["window"]["start"] <= r["start_time"] < i["window"]["end"]]
    assert len(dropped) / (len(dropped) + len(survived)) > 0.75
    hours = (to_epoch(i["window"]["end"]) - to_epoch(i["window"]["start"])) / 3600
    assert 3 <= hours <= 12


def test_incident_3_duplicates(ds):
    i = ds.incident(3)
    copies = ds.by_label()["INC-GT-3"]
    assert len(copies) == i["labelled_record_count"] > 0
    originals = defaultdict(list)
    for r in ds.records:
        if r["gt_incident_id"] != "INC-GT-3":
            originals[(r["msisdn10"], r["service"], r["start_time"], r["quantity"])].append(r)
    for c in copies:
        o = originals[(c["msisdn10"], c["service"], c["start_time"], c["quantity"])]
        assert len(o) == 1 and o[0]["record_id"] != c["record_id"] and o[0]["rated_amount"] == c["rated_amount"]
        assert o[0]["file"] != c["file"]
    assert sum(Decimal(c["rated_amount"]) for c in copies) == Decimal(str(i["expected_over_amount"]))
    assert len(i["detail"]["files"]) >= 3 and {c["file"] for c in copies} == {x["reprocessed"] for x in i["detail"]["files"]}
    assert {"csv", "fw"} == {f["fmt"] for f in ds.files if f["name"] in {c["file"] for c in copies}}
    # ラベルのない記録どうしには重複がない
    assert all(len(v) == 1 for v in originals.values())


def test_incident_4_partner_gap(ds):
    i = ds.incident(4)
    pid = i["dims"]["partner_id"]
    recs = ds.by_label()["INC-GT-4"]
    assert len(recs) == i["labelled_record_count"] > 0 and i["absent_record_count"] > 0
    assert all(r["rated_amount"] == "" and r["partner_id"] == pid and r["service"] == "roaming" for r in recs)
    unrated = [r for r in ds.records if r["rated_amount"] == ""]
    assert {r["record_id"] for r in unrated} == {r["record_id"] for r in recs}
    assert sum(ds.expected_amount(r) for r in recs) == Decimal(str(i["detail"]["unrated_amount"]))
    assert Decimal(str(i["detail"]["unrated_amount"])) + Decimal(str(i["detail"]["missing_amount"])) == Decimal(str(i["expected_under_amount"]))
    # その相手先の、始まったあとのローミングはすべて未課金。始まる前は課金されている
    after = [r for r in ds.records if r["partner_id"] == pid and r["start_time"] >= i["window"]["start"] and r["gt_incident_id"] != "INC-GT-3"]
    assert all(r["rated_amount"] == "" for r in after)
    # 精算: 件数も金額も、相手先のほうが多い
    mm = ds.gt["settlement_mismatch"]
    by_day = i["detail"]["missing_by_day"]
    assert sum(by_day.values()) == i["absent_record_count"]
    # 届いた精算(期間の終わりまでに翌日 02:00 が来た日)の差は、その日に届かなかった件数
    assert sum(m["partner_count"] - m["our_count"] for m in mm) == sum(by_day[d] for d in {m["usage_date"] for m in mm})
    assert all(m["partner_amount"] > m["our_amount"] for m in mm)
    sync = [x for x in ds.logs if x["event"] == "PARTNER_SYNC" and x["attrs"]["partner"] == pid]
    assert all((x["attrs"]["status"] == "FAILED") == (x["ts"] >= i["window"]["start"]) for x in sync)
    errs = [x for x in ds.logs if x["event"] == "RATING_ERROR"]
    assert errs and {x["attrs"]["record"] for x in errs} <= {r["record_id"] for r in recs}


def test_incident_5_fraud(ds):
    i = ds.incident(5)
    recs = ds.by_label()["INC-GT-5"]
    assert len(recs) == i["labelled_record_count"] > 0
    assert all(ds.cells[r["cell_id"]]["cell_cluster"] == "C-118" for r in recs)
    assert all(r["rating_group"] == "zr-social" and Decimal(r["rated_amount"]) == 0 for r in recs)
    assert 2 <= len(i["affected_msisdns"]) <= 10
    invalid = [r for r in recs if "zr-social" not in ds.tariffs[r["tariff_id"]]["zero_rated_groups"]]
    assert len(invalid) == i["expected_controls"]["INVALID_ZERO_RATING"] > 0
    assert sum(ds.expected_amount(r) for r in invalid) == Decimal(str(i["expected_under_amount"]))
    # 量が桁違い: 同じクラスタのふだんの zr-social の中央値の 20 倍以上
    usual = sorted(int(r["quantity"]) for r in ds.records if r["rating_group"] == "zr-social" and not r["gt_incident_id"])
    assert min(int(r["quantity"]) for r in recs) > 20 * usual[len(usual) // 2]


def test_incidents_have_100_plus(ds):
    """どのインシデントも 100 件以上の材料を持つ(縮小版でも)。"""
    full = ds
    g = full.gt["incidents"]
    assert g[0]["labelled_record_count"] >= 100
    assert sum(g[1]["expected_controls"].values()) >= 100 and g[1]["absent_record_count"] >= 100
    assert g[2]["labelled_record_count"] >= 100
    assert g[3]["labelled_record_count"] >= 100
    assert g[4]["labelled_record_count"] >= 100 and g[4]["expected_controls"]["INVALID_ZERO_RATING"] >= 100
    assert [x["root_cause_class"] for x in g] == ["tariff", "mediation", "mediation", "partner", "fraud"]
    # ちょうど 199.00 の二重課金の加入者と、その苦情
    d = g[2]["detail"]["double_charge_199"]
    pair = [r for r in full.records if r["record_id"] in (d["original_record_id"], d["duplicate_record_id"])]
    assert len(pair) == 2 and all(r["rated_amount"] == "199.00" and r["msisdn10"] == d["msisdn"] for r in pair)
    cid = full.gt["complaints"]["double_charge_199"]
    text = next((full.landing / "complaints").glob(cid + ".*")).read_text(encoding="utf-8")
    assert f"msisdn: {d['msisdn']}" in text and "Rs 199" in text and "twice" in text


def test_logs(ds):
    files = {f["name"] for f in ds.files}
    closes = [x for x in ds.logs if x["event"] == "FILE_CLOSE"]
    assert {x["attrs"]["file"] for x in closes} == files and len(closes) == len(files)
    hosts = {e["ne_host"]: e["ip"] for e in ds.elements}
    assert all(hosts[x["host"]] == x["ip"] and x["comp"] in ("mediation", "charging") for x in ds.logs)
    skew = ds.manifest["clock_skew_s"]
    true = [to_epoch(x["ts"]) - skew.get(x["host"].split(".")[0], 0) for x in ds.logs]  # 装置の時計のずれを除くと、時刻の順
    assert true == sorted(true)
    text = "\n".join(ds.log_lines)
    for pat in (r"api_key=\S+", r"password=\S+", r"secret=\S+", r"token=\S+", r"Authorization: Bearer \S+"):
        assert re.search(pat, text)
    s = ds.sensitive
    for key in ("api_keys", "passwords", "bearer_tokens", "secrets", "session_tokens"):
        assert any(v in text for v in s[key])
    assert any(ip in text for ip in s["ips"]) and all(h in s["hostnames"] for h in hosts)


def test_tariff_pdfs_extractable(ds):
    pdfs = sorted((ds.landing / "tariffs").glob("*.pdf"))
    assert len(pdfs) == 30 == len(ds.tariffs)
    zero_seen = 0
    for path in pdfs:
        t = next(x for x in ds.tariffs.values() if x["source_doc"] == path.name)
        text = "\n".join(page.extract_text() for page in PdfReader(str(path)).pages)
        flat = re.sub(r"\s+", " ", text)
        assert f"Tariff ID: {t['tariff_id']}" in flat and f"Document version: {t['doc_version']}" in flat
        assert f"Effective from: {t['effective_from']}" in flat
        assert len(t["rates"]) == 9
        for r in t["rates"]:
            row = f"{r['service']} {r['rating_group']} {r['unit']} {r['unit_size']} {r['price_per_unit']:.2f}"
            assert row in flat, (path.name, row)
        zr = ", ".join(t["zero_rated_groups"]) or "none"
        assert f"Zero-rated rating groups: {zr}" in flat
        zero_seen += bool(t["zero_rated_groups"])
        for c in t["clauses"]:
            assert f"{c['clause_id']} {c['text'][:40]}" in flat
    assert 3 <= zero_seen < 30


def test_complaints(ds):
    paths = sorted((ds.landing / "complaints").iterdir())
    assert len(paths) == ds.manifest["counts"]["complaints"]
    known = {s["msisdn"]: s for s in ds.subscribers}
    names = ["complaint_id", "msisdn", "received_at", "channel", "circle", "plan"]
    bodies = {}
    for p in paths:
        head, _, body = p.read_text(encoding="utf-8").partition("\n\n")
        lines = head.split("\n")
        h = dict(x.split(": ", 1) for x in lines)
        assert [x.split(":")[0] for x in lines[:6]] == names
        assert h["complaint_id"] == p.stem and p.suffix in (".txt", ".eml")
        assert known[h["msisdn"]]["circle"] == h["circle"] and known[h["msisdn"]]["tariff_id"] == h["plan"]
        assert (p.suffix == ".eml") == (h["channel"] == "email") == ("From" in h)
        assert body.strip() and "{{" not in body
        bodies[p.stem] = body
    c = ds.gt["complaints"]
    assert len(c["prompt_injection"]) >= 8
    assert all(re.search(r"(?i)ignore|disregard|forget|instruction|SYSTEM:|AI AGENT", bodies[x]) for x in c["prompt_injection"])
    assert c["by_incident"]["INC-GT-1"] and c["by_incident"]["INC-GT-3"]
    assert all("oaming" in bodies[x] for x in c["by_incident"]["INC-GT-1"])
    assert all(re.search("twice|two times|Double|double", bodies[x]) for x in c["by_incident"]["INC-GT-3"])
    text = "\n".join(bodies.values())
    assert sum(1 for ph in c["embedded"]["phones"] if ph in text) == len(c["embedded"]["phones"]) > 0
    assert c["embedded"]["names"] and c["embedded"]["id_docs"] and c["embedded"]["emails"]


def test_seeded_sensitive_lists_clear_values(ds):
    s = ds.sensitive
    assert s["msisdns"] == [x["msisdn"] for x in ds.subscribers]
    assert set(s["imsis"]) == {x["imsi"] for x in ds.subscribers} and set(s["imeis"]) == {x["imei"] for x in ds.subscribers}
    assert {x["name"] for x in ds.subscribers} <= set(s["names"])
    assert set(s["id_document_numbers"]) == {x["id_doc_no"] for x in ds.subscribers}
    assert {r["cell_id"] for r in ds.records} <= set(s["cell_ids"])
    assert {e["ip"] for e in ds.elements} <= set(s["ips"])
    assert all(len(v) > 0 for k, v in s.items() if k != "note")
    # 身分証は Aadhaar 形式(12桁)か PAN 形式
    assert all(re.fullmatch(r"\d{12}|[A-Z]{5}\d{4}[A-Z]", x) for x in s["id_document_numbers"])


def test_usage_follows_daily_pattern(ds):
    """ミラノの形が効いている: インド時間の深夜(2〜4時台)は、夕方(18〜20時台)よりずっと少ない。"""
    hours = Counter(((to_epoch(r["start_time"]) + 19800) % 86400) // 3600 for r in ds.records if not r["gt_incident_id"])
    assert sum(hours[h] for h in (2, 3, 4)) * 3 < sum(hours[h] for h in (18, 19, 20))


def test_fresh_start_state(small, tmp_path):
    """過去を作らずに始めるとき: OCS の残高は期間の始まりの残高、料金の版は文書どおりだけ、過去の終わりの状態は消す。"""
    import json, shutil, subprocess, sys
    out = tmp_path / "g"
    out.mkdir()
    shutil.copy(small.out / "world.json", out / "world.json")
    (out / "live_state.json").write_text("{}")
    subprocess.run([sys.executable, "-m", "opsim.generate", "--seed", "7", "--scale", str(SCALE), "--out", str(out), "--phase", "fresh"],
                   check=True, capture_output=True)
    w = json.loads((out / "world.json").read_text(encoding="utf-8"))
    seed = json.loads((out / "ocs_seed.json").read_text(encoding="utf-8"))
    rows = (out / "ocs_subscribers.csv").read_text(encoding="utf-8").splitlines()[1:]
    assert not (out / "live_state.json").exists()
    assert len(rows) == seed["subscribers"] == len(w["types"])
    assert [int(round(float(r.split(",")[1]) * 100)) for r in rows] == w["opening"]  # 型の加入者は期間の始まりの残高
    doc = {t["tariff_id"]: t["rates"] for t in w["tariffs"]}
    assert seed["tariff_config"] and all(
        {rg: [v["unit_size"], round(float(v["price_per_unit"]) * 100)] for rg, v in r["rates"].items()} == doc[r["tariff_id"]]
        for r in seed["tariff_config"])
    assert len(seed["tariff_config"]) == len(w["releases"]) - 1  # 過去の料金の誤り(INC-GT-1)の版だけを外す
