"""インシデントの影響。LLM なしで出す。

- 確定側のアラーム: その control・場所・時間帯の finding を、分析用の置き場で数え直す(`AnalyticsStore.impact`)。
  加入者数は実数、金額は finding の delta の合計(正は取りすぎ、負は取り漏れ)。
- 精算の行の差額のうち、記録1件ずつの finding で説明がつかない分(届いていない記録の分)は数えられないので、
  見積もりとして足し、`estimated: true` を付ける(`lines_of`)。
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
    return [scope_of(a) for a in alarms]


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

    上の階層の金額は、数えた分と見積もりの合計。内訳は `measured` と `estimate`。
    - `measured`: 記録1件ずつの finding を数えたもの。
    - `estimate`: 精算の行の差額のうち、記録の finding で説明がつかない分(`lines_of`)。無ければ null。
    """
    lines = lines_of([], [])
    if store is not None:
        scopes = scopes_of(alarms)
        measured = store.impact(scopes, records_only=True)
        lines = lines_of(store.line_findings(scopes), store.record_sums(scopes))
        source = "findings"
    else:   # 分析用の置き場が無いとき: アラームに載っている数を足す(加入者数は概数。重なりも二重も除けない)
        measured = {"subscribers": sum(int(a["subscribers"] or 0) for a in alarms),
                    "amount_over": round(sum(float(a["amount_over"] or 0) for a in alarms), 2),
                    "amount_under": round(sum(float(a["amount_under"] or 0) for a in alarms), 2),
                    "findings": sum(int(a["count"] or 0) for a in alarms), "by_circle": []}
        source = "alarms"
    estimated = bool(lines["amount_under"] or lines["amount_over"])
    return {
        "subscribers": measured["subscribers"],
        "amount_over": round(measured["amount_over"] + (lines["amount_over"] if estimated else 0), 2),
        "amount_under": round(measured["amount_under"] + (lines["amount_under"] if estimated else 0), 2),
        "findings": measured["findings"], "by_circle": measured["by_circle"], "estimated": estimated,
        "measured": {k: measured[k] for k in ("subscribers", "amount_over", "amount_under", "findings")},
        "measured_from": source, "estimate": lines if estimated else None,
    }


EMPTY_IMPACT: dict[str, Any] = {
    "subscribers": 0, "amount_over": 0.0, "amount_under": 0.0, "findings": 0, "by_circle": [], "estimated": False,
    "measured": {"subscribers": 0, "amount_over": 0.0, "amount_under": 0.0, "findings": 0},
    "measured_from": "none", "estimate": None,
}
