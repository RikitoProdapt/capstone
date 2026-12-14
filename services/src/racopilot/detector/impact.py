"""インシデントの影響。LLM なしで出す。

- 確定側のアラーム: その control・場所・時間帯の finding を、分析用の置き場で数え直す(`AnalyticsStore.impact`)。
  加入者数は実数、金額は finding の delta の合計(正は取りすぎ、負は取り漏れ)。
- 程度側のアラーム(記録が減っている場所): 記録そのものが無いので数えられない。
  「ふだん − いま」を特定した場所について積んだ見積もりを使い、`estimated: true` を付ける。
  同じ場所や重なる場所を複数のアラームが指しているときは、二重に数えない(`estimate_of`)。
"""
from __future__ import annotations

import json
from datetime import timedelta
from typing import Any, Sequence

from ..analytics import AnalyticsStore, Scope
from ..analytics.sql_store import FINDING_DIMS
from .pgutil import aware

BUCKET = timedelta(hours=1)


def scope_of(alarm: dict[str, Any]) -> Scope:
    """確定側のアラーム1つが指す finding の範囲(control、場所、1時間の区切り)。"""
    start = aware(alarm["bucket_start"])
    dims = {k: v for k, v in (alarm.get("dims") or {}).items() if k in FINDING_DIMS and v not in (None, "")}
    return Scope((alarm["control"],), dims, start, start + BUCKET - timedelta(milliseconds=1))


def scopes_of(alarms: Sequence[dict[str, Any]]) -> list[Scope]:
    return [scope_of(a) for a in alarms if a["side"] == "definite"]


def _linked_max(by_path: dict[tuple, dict[str, float]]) -> dict[str, float]:
    """1つの区切りの中で、場所ごとの見積もりを重ならないように足す。"""
    groups: list[list[tuple]] = []
    for path in sorted(by_path):
        linked = [g for g in groups if any(not path or not other or set(path) & set(other) for other in g)]
        merged = [path] + [p for g in linked for p in g]
        groups = [g for g in groups if g not in linked] + [merged]
    totals = {"missing_records": 0.0, "amount_under": 0.0, "subscribers": 0.0}
    for group in groups:
        for key in totals:
            totals[key] += max(by_path[p][key] for p in group)
    return totals


def estimate_of(alarms: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """程度側のアラーム(記録が減っている場所)の見積もりを、重ならないように足す。

    程度側のアラームは「場所 × 1時間の区切り」で1件。区切りどうしは時間が重ならないので、件数と金額は区切りを
    またいで足す(加入者数は同じ人が続けて出るので、区切りの中の最大を取る)。1つの区切りの中では、
    同じ場所を複数の測りものが指していれば1回だけ数える。場所どうしが同じ (カラム, 値) を1つでも共有していれば、
    記録が重なっているかもしれないので、足さずに大きいほうを取る(例: 「装置 X の data」と「装置 X の default」)。
    共有が無い場所どうしは足す。重なりを正確には数えられないので、見積もりは少なめに出る側に倒してある。
    """
    by_bucket: dict[Any, dict[tuple, dict[str, float]]] = {}
    for alarm in alarms:
        degree = alarm.get("degree") or {}
        if alarm["side"] != "degree" or degree.get("direction") != "drop":
            continue
        est = degree.get("estimate") or {}
        path = tuple(sorted((p["column"], p["value"]) for p in degree.get("path") or []))
        slot = by_bucket.setdefault(aware(alarm["bucket_start"]), {}).setdefault(
            path, {"missing_records": 0.0, "amount_under": 0.0, "subscribers": 0.0})
        slot["missing_records"] = max(slot["missing_records"], float(est.get("missing_records") or 0))
        slot["amount_under"] = max(slot["amount_under"], float(est.get("missing_amount") or 0))
        slot["subscribers"] = max(slot["subscribers"], float(est.get("subscribers") or 0))
    totals = {"missing_records": 0.0, "amount_under": 0.0, "subscribers": 0.0}
    by_path: dict[tuple, dict[str, float]] = {}
    for bucket in sorted(by_bucket):
        part = _linked_max(by_bucket[bucket])
        totals["missing_records"] += part["missing_records"]
        totals["amount_under"] += part["amount_under"]
        totals["subscribers"] = max(totals["subscribers"], part["subscribers"])
        for path, s in by_bucket[bucket].items():
            slot = by_path.setdefault(path, {"missing_records": 0.0, "amount_under": 0.0, "subscribers": 0.0,
                                             "hours": 0})
            slot["missing_records"] += s["missing_records"]
            slot["amount_under"] += s["amount_under"]
            slot["subscribers"] = max(slot["subscribers"], s["subscribers"])
            slot["hours"] += 1
    slices = [{"path": [{"column": c, "value": v} for c, v in path], "missing_records": round(s["missing_records"]),
               "amount_under": round(s["amount_under"], 2), "subscribers": round(s["subscribers"]),
               "hours": s["hours"]}
              for path, s in sorted(by_path.items())]
    return {"missing_records": round(totals["missing_records"]), "amount_under": round(totals["amount_under"], 2),
            "subscribers": round(totals["subscribers"]), "basis": "usual_median - now", "slices": slices}


def lines_of(lines: Sequence[dict[str, Any]], sums: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """精算の行の差額のうち、記録1件ずつの finding で説明がつかない分。

    精算の行(相手先 × 日 × サービス × rating_group)の finding と、その行に入る利用記録1件ずつの finding
    (未課金など)は、同じお金を別の側から指している。両方を足すと二重になる。だから、記録1件ずつの finding を
    そのまま数え、行の差額からは、同じ行に入る記録の finding の合計(同じ向き)を引いた残りだけを足す。
    残りは、届いていない記録の分(相手先は数えているが、こちらに記録が無い)。記録が無いので数えられず、
    見積もりとして扱う。件数は、行に書いてある「相手先の件数 − こちらの件数」。
    """
    by_key = {(r["partner_id"], r["service"], r["rating_group"], r["day"]): r for r in sums}
    out = []
    totals = {"amount_under": 0.0, "amount_over": 0.0, "missing_records": 0}
    for line in lines:
        delta = float(line["delta"] or 0)
        if not delta:
            continue
        side = "amount_under" if delta < 0 else "amount_over"
        records = by_key.get((line["partner_id"], line["service"], line["rating_group"], line["day"]), {})
        explained = min(abs(delta), float(records.get(side) or 0))
        rest = round(abs(delta) - explained, 2)
        detail = line.get("detail") or {}
        if isinstance(detail, str):
            try:
                detail = json.loads(detail)
            except ValueError:
                detail = {}
        try:
            missing = max(0, int(float(detail.get("partner_count"))) - int(float(detail.get("our_count"))))
        except (TypeError, ValueError):
            missing = 0
        out.append({"ref_id": line["ref_id"], "side": side, "line_amount": round(abs(delta), 2),
                    "explained_by_records": round(explained, 2), "unexplained": rest,
                    "missing_records": missing if rest > 0 else 0})
        totals[side] += rest
        totals["missing_records"] += missing if rest > 0 else 0
    return {"amount_under": round(totals["amount_under"], 2), "amount_over": round(totals["amount_over"], 2),
            "missing_records": totals["missing_records"], "basis": "line_delta - record_findings", "lines": out}


def incident_impact(store: AnalyticsStore | None, alarms: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """{subscribers, amount_over, amount_under, findings, by_circle, estimated, measured{…}, estimate{…}}

    上の階層の金額と `subscribers` は、数えた分と見積もりの合計。内訳は `measured` と `estimate`。
    - `measured`: 記録1件ずつの finding を数えたもの。
    - `estimate.slices`: 程度側(記録が減っている場所の「ふだん − いま」)。
    - `estimate.lines`: 精算の行の差額のうち、記録の finding で説明がつかない分(`lines_of`)。
    程度側の見積もりと行の残りは、どちらも「届いていない記録」を指すので、足さずに大きいほうを取る。
    """
    definite = [a for a in alarms if a["side"] == "definite"]
    lines = lines_of([], [])
    if store is not None:
        scopes = scopes_of(definite)
        measured = store.impact(scopes, records_only=True)
        lines = lines_of(store.line_findings(scopes), store.record_sums(scopes))
        source = "findings"
    else:   # 分析用の置き場が無いとき: アラームに載っている数を足す(加入者数は概数。重なりも二重も除けない)
        measured = {"subscribers": sum(int(a["subscribers"] or 0) for a in definite),
                    "amount_over": round(sum(float(a["amount_over"] or 0) for a in definite), 2),
                    "amount_under": round(sum(float(a["amount_under"] or 0) for a in definite), 2),
                    "findings": sum(int(a["count"] or 0) for a in definite), "by_circle": []}
        source = "alarms"
    estimate = estimate_of(alarms)
    has_lines = bool(lines["amount_under"] or lines["amount_over"])
    estimated = estimate["missing_records"] > 0 or estimate["amount_under"] > 0 or has_lines
    estimate["slices_amount_under"] = estimate["amount_under"]
    estimate["amount_under"] = max(estimate["amount_under"], lines["amount_under"])
    estimate["amount_over"] = lines["amount_over"]
    estimate["missing_records"] = max(estimate["missing_records"], lines["missing_records"])
    estimate["lines"] = lines if has_lines else None
    if has_lines:
        estimate["basis"] = ("line_delta - record_findings" if estimate["slices_amount_under"] <= lines["amount_under"]
                             else estimate["basis"])
    return {
        "subscribers": measured["subscribers"] + (estimate["subscribers"] if estimated else 0),
        "amount_over": round(measured["amount_over"] + (estimate["amount_over"] if estimated else 0), 2),
        "amount_under": round(measured["amount_under"] + (estimate["amount_under"] if estimated else 0), 2),
        "findings": measured["findings"], "by_circle": measured["by_circle"], "estimated": estimated,
        "measured": {k: measured[k] for k in ("subscribers", "amount_over", "amount_under", "findings")},
        "measured_from": source, "estimate": estimate if estimated else None,
    }


EMPTY_IMPACT: dict[str, Any] = {
    "subscribers": 0, "amount_over": 0.0, "amount_under": 0.0, "findings": 0, "by_circle": [], "estimated": False,
    "measured": {"subscribers": 0, "amount_over": 0.0, "amount_under": 0.0, "findings": 0},
    "measured_from": "none", "estimate": None,
}
