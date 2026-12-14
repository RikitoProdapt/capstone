"""インシデントの影響。LLM なしで出す。

- アラームの control・場所・時間帯の finding を、分析用の置き場で数え直す(`AnalyticsStore.impact`)。
  加入者数は実数、金額は finding の delta の合計(正は取りすぎ、負は取り漏れ)。
- 届いていない記録の分は数えられないので、見積もりとして足し、`estimated: true` を付ける。
  - 相手先の分: 精算の行の差額のうち、記録1件ずつの finding で説明がつかない分(`lines_of`)。
  - 自社の装置の分: 装置やファイルが「消えた」と言っている件数に、その装置の1件あたりの課金額を掛けたもの(`losses_of`)。
"""
from __future__ import annotations

import json
from datetime import timedelta
from typing import Any, Sequence

from ..analytics import AnalyticsStore, Scope
from ..analytics.sql_store import FINDING_DIMS
from .pgutil import aware

BUCKET = timedelta(hours=1)
REFERENCE = timedelta(days=7)   # 1件あたりの課金額とファイル1つあたりの件数を取る、消える前の期間


def scope_of(alarm: dict[str, Any]) -> Scope:
    """アラーム1つが指す finding の範囲(control、場所、1時間の区切り)。"""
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
        detail = _detail(line)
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


def _detail(row: dict[str, Any]) -> dict[str, Any]:
    detail = row.get("detail") or {}
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            detail = {}
    return detail


def _int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _price(rate: dict[str, Any], hour: int) -> float | None:
    """1件あたりの課金額。同じ時間帯(時)の記録から取る(時間帯で使われ方と額が違う)。その時の記録が無ければ全体。"""
    by_hour = rate.get("by_hour") or {}
    for rows in ([by_hour.get(hour) or by_hour.get(str(hour))], list(by_hour.values())):
        n = sum(r["rated_records"] for r in rows if r)
        if n:
            return sum(float(r["rated_amount"]) for r in rows if r) / n
    return None


def losses_of(findings: Sequence[dict[str, Any]], rates: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """自社の装置で届かなかった記録の分(取り漏れ)。

    消えた件数は、finding が言っている数をそのまま使う。
    - `MEDIATION_IN_OUT_DIFF`: 中継の装置に入った件数と出た件数の差(`lost`)。
    - `FILE_COUNT_MISMATCH`: ファイルの締めの行が言う件数と、こちらに届いた件数の差(`missing_count`)。
      同じファイルで中継の差と両方出ることがある(同じ記録を2つの側から見ている)ので、ファイルごとに大きい方を取る。
    - `FILE_SEQUENCE_GAP`: 届かなかったファイルの数(`missing_count`)× その装置のファイル1つあたりの件数。
    1件あたりの課金額は、その装置の、消える前の期間(`REFERENCE`)の、finding と同じ時間帯(時)に課金された記録の平均。
    消えた記録には課金されていないので、取り漏れとして扱う。期間に記録が無い装置は、件数だけ出して金額は 0。
    """
    by_ne = {r["ne_token"]: r for r in rates}
    per_file: dict[tuple[str, str], tuple[int, int]] = {}      # (装置, ファイル) → (件数, 時)
    gaps: list[tuple[str, int, int]] = []                      # (装置, ファイルの数, 時)
    for f in findings:
        d, ne, hour = _detail(f), f["ne_token"], aware(f["event_time"]).hour
        if f["control"] == "FILE_SEQUENCE_GAP":
            gaps.append((ne, max(0, _int(d.get("missing_count"))), hour))
            continue
        lost = max(0, _int(d.get("lost") if f["control"] == "MEDIATION_IN_OUT_DIFF" else d.get("missing_count")))
        key = (ne, f.get("source_file") or f"{f['control']}@{f['event_time']}")
        if lost >= per_file.get(key, (0, hour))[0]:
            per_file[key] = (lost, hour)
    elements: dict[str, dict[str, Any]] = {}

    def add(ne: str, n: int, hour: int, kind: str) -> None:
        r = by_ne.get(ne, {})
        e = elements.setdefault(ne, {"ne_token": ne, "lost_in_files": 0, "files_missing": 0,
                                     "records_per_file": round(r["declared_records"] / r["files"], 1)
                                     if r.get("files") else 0.0,
                                     "lost_records": 0, "amount": 0.0, "priced": True})
        if kind == "gap":
            e["files_missing"] += n
            n = round(n * e["records_per_file"])
        else:
            e["lost_in_files"] += n
        e["lost_records"] += n
        price = _price(r, hour)
        if price is None:
            e["priced"] = False
        else:
            e["amount"] = round(e["amount"] + n * price, 2)

    for (ne, _), (n, hour) in per_file.items():
        add(ne, n, hour, "file")
    for ne, n, hour in gaps:
        add(ne, n, hour, "gap")
    out = [elements[k] for k in sorted(elements)]
    return {"amount_under": round(sum(e["amount"] for e in out), 2),
            "missing_records": sum(e["lost_records"] for e in out),
            "basis": "lost_records × amount_per_record(same hour)", "elements": out}


def incident_impact(store: AnalyticsStore | None, alarms: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """{subscribers, amount_over, amount_under, findings, by_circle, estimated, measured{…}, estimate{…}}

    上の階層の金額は、数えた分と見積もりの合計。内訳は `measured` と `estimate`。
    - `measured`: 記録1件ずつの finding を数えたもの。
    - `estimate`: 届いていない記録の分。相手先は精算の行(`lines`、`lines_of`)、自社の装置は消えた件数
      (`elements`、`losses_of`)。無ければ null。
    加入者数は数えた分だけ(届いていない記録の加入者は分からない)。
    """
    lines = lines_of([], [])
    losses = losses_of([], [])
    if store is not None:
        scopes = scopes_of(alarms)
        measured = store.impact(scopes, records_only=True)
        lines = lines_of(store.line_findings(scopes), store.record_sums(scopes))
        lost = store.loss_findings(scopes)
        if lost:
            before = min(aware(f["event_time"]) for f in lost).replace(minute=0, second=0, microsecond=0)
            losses = losses_of(lost, store.ne_rates([f["ne_token"] for f in lost], before - REFERENCE, before))
        source = "findings"
    else:   # 分析用の置き場が無いとき: アラームに載っている数を足す(加入者数は概数。重なりも二重も除けない)
        measured = {"subscribers": sum(int(a["subscribers"] or 0) for a in alarms),
                    "amount_over": round(sum(float(a["amount_over"] or 0) for a in alarms), 2),
                    "amount_under": round(sum(float(a["amount_under"] or 0) for a in alarms), 2),
                    "findings": sum(int(a["count"] or 0) for a in alarms), "by_circle": []}
        source = "alarms"
    estimate = {
        "amount_under": round(lines["amount_under"] + losses["amount_under"], 2),
        "amount_over": lines["amount_over"],
        "missing_records": lines["missing_records"] + losses["missing_records"],
        "basis": "; ".join(b for b, part in ((lines["basis"], lines["lines"]), (losses["basis"], losses["elements"]))
                           if part),
        "lines": lines["lines"], "elements": losses["elements"],
    }
    estimated = bool(estimate["amount_under"] or estimate["amount_over"])
    return {
        "subscribers": measured["subscribers"],
        "amount_over": round(measured["amount_over"] + estimate["amount_over"], 2),
        "amount_under": round(measured["amount_under"] + estimate["amount_under"], 2),
        "findings": measured["findings"], "by_circle": measured["by_circle"], "estimated": estimated,
        "measured": {k: measured[k] for k in ("subscribers", "amount_over", "amount_under", "findings")},
        "measured_from": source, "estimate": estimate if estimated else None,
    }


EMPTY_IMPACT: dict[str, Any] = {
    "subscribers": 0, "amount_over": 0.0, "amount_under": 0.0, "findings": 0, "by_circle": [], "estimated": False,
    "measured": {"subscribers": 0, "amount_over": 0.0, "amount_under": 0.0, "findings": 0},
    "measured_from": "none", "estimate": None,
}
