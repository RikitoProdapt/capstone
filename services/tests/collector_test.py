"""collector: inbox に届いたファイルを、届いた順に拾って取り込みの入口に渡す。"""
from __future__ import annotations

import os

from racopilot.collector.core import collect_once, landed, route


class FakeOut:
    def __init__(self, fail_on: str | None = None):
        self.sent: list[tuple] = []
        self.fail_on = fail_on

    def send_file(self, topic, key, lines, when_ms):
        if self.fail_on and any(self.fail_on in line for line in lines):
            return False
        self.sent.append((topic, key, list(lines), when_ms))
        return True


def put(inbox, rel, lines, when):
    """置く側の作法: 隠した名前で書いてから、本当の名前に付け替える。"""
    p = inbox / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.parent / f".{p.name}.part"
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(tmp, (when, when))
    os.replace(tmp, p)
    return p


T = 1797336000  # 2026-12-15T10:00:00Z


def usage(name, n):
    return [f"#HDR,{name},med-gw-01.blr.opnet.example,{n},2026-12-15T10:00:00Z", "rec", f"#TRL,{name},1"]


def test_picks_completed_files_in_arrival_order(tmp_path):
    inbox, rejected = tmp_path / "in", tmp_path / "rejected"
    put(inbox, "usage/med-gw-01/USG_med-gw-01_20261215_000002.csv", usage("USG_med-gw-01_20261215_000002.csv", 2), T + 20)
    put(inbox, "usage/med-gw-01/USG_med-gw-01_20261215_000001.csv", usage("USG_med-gw-01_20261215_000001.csv", 1), T + 10)
    put(inbox, "usage/med-msc-01/USG_med-msc-01_20261215_000007.dat", ["H...", "T..."], T + 15)
    put(inbox, "settlement/STL_AREX1_20261214.csv", ["#HDR,STL_AREX1_20261214.csv,AREX1,2026-12-14", "#TRL,x,0"], T + 30)
    half = inbox / "usage" / "med-gw-01" / ".USG_med-gw-01_20261215_000003.csv.part"   # 書きかけ
    half.write_text("#HDR", encoding="utf-8")
    out = FakeOut()
    res = collect_once(inbox, rejected, out)
    assert res == {"files": 4, "lines": 10, "rejected": 0, "failed": 0}
    assert [(t, k, w) for t, k, _, w in out.sent] == [
        ("op.usage.csv", "USG_med-gw-01_20261215_000001.csv", (T + 10) * 1000),   # 届いた順。時刻はファイルの時刻
        ("op.usage.fw", "USG_med-msc-01_20261215_000007.dat", (T + 15) * 1000),
        ("op.usage.csv", "USG_med-gw-01_20261215_000002.csv", (T + 20) * 1000),
        ("op.settlement", "AREX1", (T + 30) * 1000),                                 # 精算のキーは相手先
    ]
    assert out.sent[0][2] == usage("USG_med-gw-01_20261215_000001.csv", 1)
    assert [f.name for f in landed(inbox)] == []                 # 拾ったものは inbox に残らない
    assert half.exists()                                         # 書きかけは拾わない
    assert not rejected.exists()                                 # 送ったものは消す(写しを残さない)


def test_failed_send_keeps_the_file_and_stops_in_order(tmp_path):
    inbox, rejected = tmp_path / "in", tmp_path / "rejected"
    put(inbox, "usage/g/USG_g_20261215_000001.csv", usage("USG_g_20261215_000001.csv", 1) + ["BOOM"], T)
    put(inbox, "usage/g/USG_g_20261215_000002.csv", usage("USG_g_20261215_000002.csv", 2), T + 1)
    res = collect_once(inbox, rejected, FakeOut(fail_on="BOOM"))
    assert res["files"] == 0 and res["failed"] == 1
    assert [f.name for f in landed(inbox)] == ["USG_g_20261215_000001.csv", "USG_g_20261215_000002.csv"]
    out = FakeOut()
    collect_once(inbox, rejected, out)                             # 直ったら、同じ順でもう一度
    assert [k for _, k, _, _ in out.sent] == ["USG_g_20261215_000001.csv", "USG_g_20261215_000002.csv"]


def test_unknown_names_are_set_aside_and_resends_kept(tmp_path):
    inbox, rejected = tmp_path / "in", tmp_path / "rejected"
    put(inbox, "usage/g/notes.txt", ["hello"], T)
    put(inbox, "usage/g/USG_g_20261215_000001.csv", usage("USG_g_20261215_000001.csv", 1), T)
    out = FakeOut()
    res = collect_once(inbox, rejected, out)
    assert res["rejected"] == 1 and res["files"] == 1 and len(out.sent) == 1
    assert (rejected / "notes.txt").exists()                     # はじいたものは残す
    put(inbox, "usage/g/USG_g_20261215_000001.csv", usage("USG_g_20261215_000001.csv", 1), T + 5)  # 同じファイルの再送
    put(inbox, "usage/g/notes.txt", ["hello again"], T + 5)                                       # 同じ名前の、はじくファイル
    collect_once(inbox, rejected, out)
    assert len(out.sent) == 2
    assert [f.name for f in landed(inbox)] == []
    assert sorted(p.name for p in rejected.iterdir()) == ["notes.txt", "notes.txt.1"]             # 前のものを上書きしない


def test_route(tmp_path):
    assert route("USG_med-gw-01-w0_20261215_000001.csv", []) == ("op.usage.csv", "USG_med-gw-01-w0_20261215_000001.csv")
    assert route("STL_SGPX2_20261215.csv", ["#HDR,STL_SGPX2_20261215.csv,SGPX2,2026-12-15"]) == ("op.settlement", "SGPX2")
    assert route("USG_x.csv", []) is None


def test_counts_progress_for_metrics(tmp_path):
    """進み具合の数字: 渡した行とファイルを流れごとに数え、拾われていないファイルの数を出す。"""
    from prometheus_client import REGISTRY

    def value(name, **labels):
        return REGISTRY.get_sample_value(name, labels) or 0.0

    inbox, rejected = tmp_path / "in", tmp_path / "rejected"
    put(inbox, "usage/g/USG_g_20261215_000001.csv", usage("USG_g_20261215_000001.csv", 1), T)
    put(inbox, "usage/g/USG_g_20261215_000002.csv", usage("USG_g_20261215_000002.csv", 1), T + 1)
    put(inbox, "junk.txt", ["?"], T + 2)
    lines, files = value("racopilot_collector_lines_total", topic="op.usage.csv"), value("racopilot_collector_files_total", topic="op.usage.csv")
    rej = value("racopilot_collector_rejected_files_total")
    collect_once(inbox, rejected, FakeOut(fail_on="000002"))   # 2つ目で送れず止まる
    assert value("racopilot_collector_lines_total", topic="op.usage.csv") - lines == 3
    assert value("racopilot_collector_files_total", topic="op.usage.csv") - files == 1
    assert value("racopilot_collector_inbox_files") == 2       # 送れなかったものと、その後ろ
    collect_once(inbox, rejected, FakeOut())
    assert value("racopilot_collector_rejected_files_total") - rej == 1
    assert value("racopilot_collector_inbox_files") == 0
