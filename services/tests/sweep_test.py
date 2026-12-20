"""審査前の見回り(racopilot.sweep)の見つけ方。DB は使わない。"""
import json

from racopilot.copilot.guard import OutboundGuard
from racopilot.sweep import Report, Seeded, scan


def seeded(tmp_path):
    path = tmp_path / "seeded.json"
    path.write_text(json.dumps({
        "note": "x", "msisdns": ["9876543210"], "names": ["Aarav Agarwal", "Priya"],
        "addresses": ["152, Ring Road, COK-3, PIN 811449"], "cell_coordinates": ["17.54734,78.62246"],
        "hostnames": ["bill-arch-01.blr.opnet.example"], "copies": {"subscribers": 0}}), encoding="utf-8")
    return Seeded.load(path)


def test_finds_seeded_values_in_their_usual_forms(tmp_path):
    s, report = seeded(tmp_path), Report()
    scan(report, s, OutboundGuard(), "logs", "log: api", [
        "called +919876543210 about the bill",              # 国番号つき
        'subscriber {"msisdn": "9876543210"}',               # JSON の中
        "customer Aarav Agarwal lives at 152, Ring Road, COK-3, PIN 811449",
        "cell at 78.62246",
        "connect bill-arch-01.blr.opnet.example failed",
    ])
    kinds = {k for (_, _, k) in report.leaks}
    assert kinds == {"msisdns", "names", "addresses", "cell_coordinates", "hostnames"}
    assert report.leaks[("logs", "log: api", "msisdns")] == 2
    assert not report.as_dict()["passed"]
    # 見本は伏せる(見回りの結果が平文の出口にならない)
    assert all("9876543210" not in r["sample"] for r in report.as_dict()["leaks"])


def test_leak_sweep_finds_numbers_written_differently_and_inside_json(tmp_path):
    s = seeded(tmp_path)
    for text in ("call +91-98765-43210 now", "call 098765 43210", "call 98765.43210",
                 '{"messages": ["line one\\n9876543210"]}', '{"a": "{\\"b\\": \\"9876543210\\"}"}'):
        report = Report()
        scan(report, s, OutboundGuard(), "llm", "copilot_message", [text])
        assert not report.as_dict()["passed"], text
        assert report.leaks[("llm", "copilot_message", "msisdns")] == 1, text


def test_masked_tokens_and_common_words_are_not_leaks(tmp_path):
    s, report = seeded(tmp_path), Report()
    scan(report, s, OutboundGuard(), "index", "document", [
        "98XX-CIRCLE07-SUB_ABCDEFGHIJKL was charged Rs 199",  # マスク済みのトークン
        "Priya wrote about her plan",                         # よくある名前の1語は、氏名の漏れとしない
    ])
    assert report.as_dict()["passed"] and report.scanned["index"] == 2


def test_guard_shaped_values_are_listed_for_review_not_failed(tmp_path):
    s, report = seeded(tmp_path), Report()
    scan(report, s, OutboundGuard(), "logs", "log: kafka", ["advertised listener 172.18.0.5:9092"])
    out = report.as_dict()
    assert out["passed"] and out["review"] and out["review"][0]["what"] == "ipv4"
