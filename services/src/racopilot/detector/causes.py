"""原因の順位づけ。規則で決め、根拠を並べる。LLM は使わない。

原因の種類は4つ: `tariff`(料金設定)、`mediation`(中継・変換)、`partner`(ローミング相手)、`fraud`(不正)。
種類ごとに「この原因ならこう見えるはず」という見え方を決めてあり、それぞれの強さを 0〜1 で測る。
強さはすべて、インシデントのアラームと finding とログから数えた割合で、人が決めた重みや合格点は無い。
点数 = その種類の見え方の強さの平均。根拠には、強さが 0 でないものだけを、数えた値と一緒に並べる。

| 種類 | 見え方(強さの測り方) |
|---|---|
| tariff | 料金の検査が占める割合 / 1つの tariff_id が占める割合 / そのタリフのアラームが装置にまたがる度合い(1 − 最大の装置の割合)/ そのタリフの変更が直前にある(7日前までを見て、近いほど強い) |
| mediation | ファイル・中継の検査が占める割合 / 1つの装置が占める割合 / その装置のアラームが1つのタリフに偏らない度合い |
| partner | 精算・ローミング未課金の検査が占める割合 / 1つの partner_id が占める割合 / ローミングが占める割合 / その相手の同期の失敗のログ |
| fraud | 残高・zero-rating の検査が占める割合 / 少数の加入者への偏り(finding の加入者別の集中度)/ 1つの cell_cluster が占める割合 |

「直前」の 7日は、API の `/tariffs/changes?days=7` と同じ見る幅で、合否の線ではない(7日以内なら近いほど強く、外は 0)。

分析担当の確認(`cause_feedback`)があれば順位に戻す。共通点のカラムの組が似ている過去の確認ほど重く数え、
確認された種類の点数を相対的に上げる。その分も根拠に書く。
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Sequence

from ..analytics import AnalyticsStore
from .impact import scopes_of
from .pgutil import aware, rows

CAUSES = ("tariff", "mediation", "partner", "fraud")
VIEWS = {"tariff": 4, "mediation": 3, "partner": 4, "fraud": 3}   # 種類ごとの見え方の数(上の表の列の数)
LOOKBACK = timedelta(days=7)
RATING = ("RATING_MISMATCH", "INVALID_ZERO_RATING", "UNRATED_USAGE")
MEDIATION = ("FILE_SEQUENCE_GAP", "FILE_COUNT_MISMATCH", "MEDIATION_IN_OUT_DIFF", "PARSE_REJECT", "DUPLICATE_CHARGE")
FRAUD = ("INVALID_ZERO_RATING", "RECHARGE_ARITHMETIC", "BALANCE_CONTINUITY")


def _dims(alarm: dict[str, Any]) -> dict[str, Any]:
    return alarm.get("dims") or {}


def _is_roaming(alarm: dict[str, Any]) -> bool:
    d = _dims(alarm)
    return d.get("service") == "roaming" or str(d.get("rating_group") or "").startswith("roam-") or bool(d.get("partner_id"))


def _top(alarms: Sequence[dict[str, Any]], column: str) -> tuple[str | None, int]:
    counts = Counter(_dims(a)[column] for a in alarms if _dims(a).get(column) not in (None, ""))
    if not counts:
        return None, 0
    value, n = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return value, n


def _refs(alarms: Sequence[dict[str, Any]]) -> list[str]:
    return [a["alarm_id"] for a in alarms[:5]]


def _item(kind: str, strength: float, text: str, alarms: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """根拠1つ。`alarm_count` は根拠になったアラームの数、`alarm_ids` はそのうちの見本(5件まで)。"""
    return {"kind": kind, "strength": round(max(0.0, min(1.0, strength)), 4), "text": text,
            "alarm_count": len(alarms), "alarm_ids": _refs(alarms)}


def _share(part: Sequence[Any], whole: Sequence[Any]) -> float:
    return len(part) / len(whole) if whole else 0.0


def _first_event(alarms: Sequence[dict[str, Any]]) -> datetime | None:
    times = [aware(a.get("first_event_time") or a["bucket_start"]) for a in alarms]
    return min(times) if times else None


def _last_event(alarms: Sequence[dict[str, Any]]) -> datetime | None:
    times = [aware(a.get("last_event_time") or a["bucket_start"]) for a in alarms]
    return max(times) if times else None


def _controls_text(alarms: Sequence[dict[str, Any]]) -> str:
    counts = Counter(a["control"] for a in alarms)
    return ", ".join(f"{c} {n}" for c, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def tariff_evidence(alarms: Sequence[dict[str, Any]], conn: Any) -> list[dict[str, Any]]:
    out = []
    rating = [a for a in alarms if a["control"] in RATING and not (a["control"] == "UNRATED_USAGE" and _is_roaming(a))]
    if rating:
        out.append(_item("rating_controls", _share(rating, alarms),
                         f"{len(rating)} of {len(alarms)} alarms are rating checks ({_controls_text(rating)})", rating))
    tariff, n = _top(alarms, "tariff_id")
    if tariff is None:
        return out
    on_tariff = [a for a in alarms if _dims(a).get("tariff_id") == tariff]
    out.append(_item("one_tariff", n / len(alarms), f"{n} of {len(alarms)} alarms are on tariff_id={tariff}", on_tariff))
    elements = Counter(_dims(a)["ne_token"] for a in on_tariff if _dims(a).get("ne_token"))
    if len(elements) >= 2:
        spread = 1 - max(elements.values()) / sum(elements.values())
        out.append(_item("across_elements", spread,
                         f"tariff_id={tariff} alarms span {len(elements)} network elements (largest has "
                         f"{max(elements.values())}/{sum(elements.values())}); concentrated on the tariff, not an element", on_tariff))
    first = _first_event(on_tariff)
    if first is not None and conn is not None:
        change = rows(conn, "SELECT kind, version, changed_at, source FROM tariff_change WHERE tariff_id = %s "
                            "AND changed_at <= %s AND changed_at >= %s ORDER BY changed_at DESC LIMIT 1",
                      (tariff, first, first - LOOKBACK))
        if change:
            gap = first - aware(change[0]["changed_at"])
            out.append(_item("recent_change", 1 - gap / LOOKBACK,
                             f"tariff_id={tariff} changed {_hours(gap)} before the first event "
                             f"({change[0]['kind']}, version {change[0]['version']}, "
                             f"{aware(change[0]['changed_at']).strftime('%Y-%m-%d %H:%M')}Z)"))
    return out


def _hours(gap: timedelta) -> str:
    hours = gap.total_seconds() / 3600
    return f"{hours:.1f} h" if hours < 48 else f"{hours / 24:.1f} days"


def mediation_evidence(alarms: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    mediation = [a for a in alarms if a["control"] in MEDIATION]
    if mediation:
        out.append(_item("mediation_controls", _share(mediation, alarms),
                         f"{len(mediation)} of {len(alarms)} alarms are file/mediation checks ({_controls_text(mediation)})",
                         mediation))
    element, n = _top(alarms, "ne_token")
    if element is None:
        return out
    on_element = [a for a in alarms if _dims(a).get("ne_token") == element]
    out.append(_item("one_element", n / len(alarms), f"{n} of {len(alarms)} alarms are on ne_token={element}", on_element))
    with_tariff = [a for a in on_element if _dims(a).get("tariff_id")]
    tariffs = Counter(_dims(a)["tariff_id"] for a in with_tariff)
    without = len(on_element) - len(with_tariff)
    spread = (without + (len(with_tariff) - max(tariffs.values()) if len(tariffs) >= 2 else 0)) / len(on_element)
    if spread > 0:
        out.append(_item("across_tariffs", spread,
                         f"{len(on_element)} alarms on ne_token={element} are not tied to one tariff "
                         f"({without} without a tariff, {len(tariffs)} tariffs)", on_element))
    return out


def partner_evidence(alarms: Sequence[dict[str, Any]], store: AnalyticsStore | None) -> list[dict[str, Any]]:
    out = []
    partner = [a for a in alarms if a["control"] == "SETTLEMENT_MISMATCH"
               or (a["control"] == "UNRATED_USAGE" and _is_roaming(a))]
    if partner:
        out.append(_item("partner_controls", _share(partner, alarms),
                         f"{len(partner)} of {len(alarms)} alarms are settlement/unrated-roaming checks "
                         f"({_controls_text(partner)})", partner))
    roaming = [a for a in alarms if _is_roaming(a)]
    if roaming:
        out.append(_item("roaming", _share(roaming, alarms), f"{len(roaming)} of {len(alarms)} alarms are roaming",
                         roaming))
    who, n = _top(alarms, "partner_id")
    if who is None:
        return out
    on_partner = [a for a in alarms if _dims(a).get("partner_id") == who]
    out.append(_item("one_partner", n / len(alarms), f"{n} of {len(alarms)} alarms are on partner_id={who}", on_partner))
    failed = []
    first, last = _first_event(alarms), _last_event(alarms)
    if store is not None and first is not None:
        try:
            events = store.log_events("PARTNER_SYNC", first - LOOKBACK, last + timedelta(hours=1))
        except NotImplementedError:
            events = []
        failed = [e for e in events if (e.get("attrs") or {}).get("partner") == who
                  and str((e.get("attrs") or {}).get("status", "")).lower() not in ("ok", "success", "")]
    if failed:
        out.append(_item("partner_sync_failed", 1.0, f"{len(failed)} failed syncs for partner_id={who} in the logs (PARTNER_SYNC)"))
    return out


def fraud_evidence(alarms: Sequence[dict[str, Any]], store: AnalyticsStore | None) -> list[dict[str, Any]]:
    out = []
    fraud = [a for a in alarms if a["control"] in FRAUD]
    if fraud:
        out.append(_item("fraud_controls", _share(fraud, alarms),
                         f"{len(fraud)} of {len(alarms)} alarms are balance/zero-rating checks ({_controls_text(fraud)})",
                         fraud))
    concentration, detail = 0.0, ""
    if store is not None:
        subs = store.affected_subscribers(scopes_of(alarms))
        total = sum(s["findings"] for s in subs)
        if total and len(subs) >= 1:
            concentration = sum((s["findings"] / total) ** 2 for s in subs)
            top = max(s["findings"] for s in subs)
            detail = f"{total} findings across {len(subs)} subscribers, top subscriber has {top} (concentration {concentration:.3f})"
    else:
        findings = sum(int(a["count"] or 0) for a in alarms)
        subs_n = sum(int(a["subscribers"] or 0) for a in alarms)
        if findings and subs_n:
            concentration = max(0.0, 1 - subs_n / findings)
            detail = f"{findings} findings across about {subs_n} subscribers"
    if concentration > 0:
        out.append(_item("few_subscribers", concentration, detail, alarms))
    cluster, n = _top(alarms, "cell_cluster")
    if cluster is not None:
        on_cluster = [a for a in alarms if _dims(a).get("cell_cluster") == cluster]
        out.append(_item("one_cell_cluster", n / len(alarms),
                         f"{n} of {len(alarms)} alarms are in cell_cluster={cluster}", on_cluster))
    return out


def _similarity(a: Sequence[dict[str, Any]], b: Sequence[dict[str, Any]]) -> float:
    """共通点のカラムの組の重なり(Jaccard)。"""
    x, y = {p.get("column") for p in a}, {p.get("column") for p in b}
    return len(x & y) / len(x | y) if x | y else 0.0


def feedback_prior(conn: Any, signature: Sequence[dict[str, Any]]) -> tuple[dict[str, float], dict[str, Any]]:
    """種類 -> 似た共通点の過去の確認のうち、その種類だった割合(似ているほど重く数える)。"""
    if conn is None:
        return {}, {}
    weights: dict[str, float] = {}
    counts: Counter = Counter()
    total = 0.0
    for row in rows(conn, "SELECT signature, confirmed FROM cause_feedback WHERE superseded_at IS NULL"):
        w = _similarity(signature, row["signature"] or [])
        if w <= 0 or row["confirmed"] not in CAUSES:
            continue
        weights[row["confirmed"]] = weights.get(row["confirmed"], 0.0) + w
        counts[row["confirmed"]] += 1
        total += w
    if total <= 0:
        return {}, {}
    return {c: w / total for c, w in weights.items()}, {"similar": sum(counts.values()), "by_cause": dict(counts)}


def rank_causes(alarms: Sequence[dict[str, Any]], signature: Sequence[dict[str, Any]], conn: Any = None,
                store: AnalyticsStore | None = None) -> list[dict[str, Any]]:
    """[{cause, score, evidence_score, evidence[]}] を点数の高い順に返す。"""
    if not alarms:
        return []
    evidence = {
        "tariff": tariff_evidence(alarms, conn),
        "mediation": mediation_evidence(alarms),
        "partner": partner_evidence(alarms, store),
        "fraud": fraud_evidence(alarms, store),
    }
    prior, info = feedback_prior(conn, signature)
    top_prior = max(prior.values(), default=0.0)
    out = []
    for cause in CAUSES:
        items = evidence[cause]
        base = sum(i["strength"] for i in items) / VIEWS[cause]
        score = base * (1 + prior.get(cause, 0.0)) / (1 + top_prior)
        if prior.get(cause) and base > 0:
            items = [*items, _item("feedback", prior[cause],
                                   f"{info['by_cause'][cause]} of {info['similar']} past confirmations with a similar signature "
                                   f"were {cause}")]
        out.append({"cause": cause, "score": round(score, 4), "evidence_score": round(base, 4), "evidence": items})
    out.sort(key=lambda c: (-c["score"], CAUSES.index(c["cause"])))
    return out
