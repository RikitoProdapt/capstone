"""インシデントの影響。LLM なしで出す。

- 確定側のアラーム: その control・場所・時間帯の finding を、分析用の置き場で数え直す(`AnalyticsStore.impact`)。
  加入者数は実数、金額は finding の delta の合計(正は取りすぎ、負は取り漏れ)。
- 程度側のアラーム(記録が減っている場所): 記録そのものが無いので数えられない。
  「ふだん − いま」を特定した場所について積んだ見積もりを使い、`estimated: true` を付ける。
  同じ場所や重なる場所を複数のアラームが指しているときは、二重に数えない(`estimate_of`)。
"""
from __future__ import annotations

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


def incident_impact(store: AnalyticsStore | None, alarms: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """{subscribers, amount_over, amount_under, findings, by_circle, estimated, measured{…}, estimate{…}}

    上の階層の `amount_under` と `subscribers` は、数えた分と見積もりの合計。内訳は `measured` と `estimate`。
    """
    definite = [a for a in alarms if a["side"] == "definite"]
    if store is not None:
        measured = store.impact(scopes_of(definite))
        source = "findings"
    else:   # 分析用の置き場が無いとき: アラームに載っている数を足す(加入者数は概数で、重なりを除けない)
        measured = {"subscribers": sum(int(a["subscribers"] or 0) for a in definite),
                    "amount_over": round(sum(float(a["amount_over"] or 0) for a in definite), 2),
                    "amount_under": round(sum(float(a["amount_under"] or 0) for a in definite), 2),
                    "findings": sum(int(a["count"] or 0) for a in definite), "by_circle": []}
        source = "alarms"
    estimate = estimate_of(alarms)
    estimated = estimate["missing_records"] > 0 or estimate["amount_under"] > 0
    return {
        "subscribers": measured["subscribers"] + (estimate["subscribers"] if estimated else 0),
        "amount_over": measured["amount_over"],
        "amount_under": round(measured["amount_under"] + (estimate["amount_under"] if estimated else 0), 2),
        "findings": measured["findings"], "by_circle": measured["by_circle"], "estimated": estimated,
        "measured": {k: measured[k] for k in ("subscribers", "amount_over", "amount_under", "findings")},
        "measured_from": source, "estimate": estimate if estimated else None,
    }
