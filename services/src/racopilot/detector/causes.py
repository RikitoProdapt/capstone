"""原因の順位づけ。規則で決め、根拠を並べる。LLM は使わない。

原因の種類は4つ: `tariff`(料金設定)、`mediation`(中継・変換)、`partner`(ローミング相手)、`fraud`(不正)。
種類ごとに「この原因ならこう見えるはず」という見え方を4つ決めてあり、それぞれの強さを 0〜1 で測る。
強さはすべて、インシデントのアラームと finding とログから数えた割合で、人が決めた重みや合格点は無い。
点数 = 4つの強さの平均。根拠には、強さが 0 でないものだけを、数えた値と一緒に並べる。

| 種類 | 見え方(強さの測り方) |
|---|---|
| tariff | 料金の検査が占める割合 / 1つの tariff_id が占める割合 / そのタリフのアラームが装置にまたがる度合い(1 − 最大の装置の割合)/ そのタリフの変更が直前にある(7日前までを見て、近いほど強い) |
| mediation | ファイル・中継の検査が占める割合 / 1つの装置が占める割合 / その装置のアラームが1つのタリフに偏らない度合い / その装置で量か遅れのずれが特定されている |
| partner | 精算・ローミング未課金の検査が占める割合 / 1つの partner_id が占める割合 / ローミングが占める割合 / その相手の量のずれ、または同期の失敗のログ |
| fraud | 残高・zero-rating の検査が占める割合 / 少数の加入者への偏り(finding の加入者別の集中度)/ 1つの cell_cluster が占める割合 / zero-rating か cell_cluster での量の増加 |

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
LOOKBACK = timedelta(days=7)
RATING = ("RATING_MISMATCH", "INVALID_ZERO_RATING", "UNRATED_USAGE")
MEDIATION = ("FILE_SEQUENCE_GAP", "FILE_COUNT_MISMATCH", "MEDIATION_IN_OUT_DIFF", "PARSE_REJECT", "DUPLICATE_CHARGE")
FRAUD = ("INVALID_ZERO_RATING", "RECHARGE_ARITHMETIC", "BALANCE_CONTINUITY")


def _dims(alarm: dict[str, Any]) -> dict[str, Any]:
    return alarm.get("dims") or {}


def _is_roaming(alarm: dict[str, Any]) -> bool:
    d = _dims(alarm)
    return d.get("service") == "roaming" or str(d.get("rating_group") or "").startswith("roam-") or bool(d.get("partner_id"))


def _degree(alarm: dict[str, Any]) -> dict[str, Any]:
    return alarm.get("degree") or {}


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


_MEASURE_NAMES = {"count": "件数", "quantity": "利用量", "amount": "金額", "lag": "遅れ"}


def _plain(measure: str | None, value: Any) -> str:
    """測りものの値を、指数表記を使わずに単位つきで書く。利用量の単位は記録の unit(data は KB、voice は秒)。"""
    number = float(value or 0)
    if measure == "count":
        return f"{number:,.0f} 件"
    if measure == "amount":
        return f"{number:,.2f}(金額)"
    if measure == "lag":
        return f"{number:,.1f} 秒"
    return f"{number:,.0f}(利用量)"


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
    return "、".join(f"{c} {n}件" for c, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def tariff_evidence(alarms: Sequence[dict[str, Any]], conn: Any) -> list[dict[str, Any]]:
    out = []
    rating = [a for a in alarms if (a["control"] in RATING and not (a["control"] == "UNRATED_USAGE" and _is_roaming(a)))
              or (a["control"] == "VOLUME_SHIFT" and _degree(a).get("measure") == "amount" and _dims(a).get("tariff_id"))]
    if rating:
        out.append(_item("rating_controls", _share(rating, alarms),
                         f"料金の検査がアラーム {len(alarms)} 件のうち {len(rating)} 件({_controls_text(rating)})", rating))
    tariff, n = _top(alarms, "tariff_id")
    if tariff is None:
        return out
    on_tariff = [a for a in alarms if _dims(a).get("tariff_id") == tariff]
    out.append(_item("one_tariff", n / len(alarms), f"tariff_id={tariff} がアラーム {len(alarms)} 件のうち {n} 件", on_tariff))
    elements = Counter(_dims(a)["ne_token"] for a in on_tariff if _dims(a).get("ne_token"))
    if len(elements) >= 2:
        spread = 1 - max(elements.values()) / sum(elements.values())
        out.append(_item("across_elements", spread,
                         f"tariff_id={tariff} のアラームは {len(elements)} 台の装置にまたがる(最大の1台で "
                         f"{max(elements.values())}/{sum(elements.values())} 件)。装置ではなくタリフの側に偏っている", on_tariff))
    first = _first_event(on_tariff)
    if first is not None and conn is not None:
        change = rows(conn, "SELECT kind, version, changed_at, source FROM tariff_change WHERE tariff_id = %s "
                            "AND changed_at <= %s AND changed_at >= %s ORDER BY changed_at DESC LIMIT 1",
                      (tariff, first, first - LOOKBACK))
        if change:
            gap = first - aware(change[0]["changed_at"])
            out.append(_item("recent_change", 1 - gap / LOOKBACK,
                             f"tariff_id={tariff} の変更({change[0]['kind']}、版 {change[0]['version']}、"
                             f"{aware(change[0]['changed_at']).strftime('%Y-%m-%d %H:%M')}Z)が、最初の事象の "
                             f"{_hours(gap)} 前にある"))
    return out


def _hours(gap: timedelta) -> str:
    hours = gap.total_seconds() / 3600
    return f"{hours:.1f} 時間" if hours < 48 else f"{hours / 24:.1f} 日"


def mediation_evidence(alarms: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    shifts = [a for a in alarms if a["control"] == "VOLUME_SHIFT" and _dims(a).get("ne_token")
              and _degree(a).get("measure") in ("count", "quantity", "lag")]
    mediation = [a for a in alarms if a["control"] in MEDIATION] + shifts
    if mediation:
        out.append(_item("mediation_controls", _share(mediation, alarms),
                         f"ファイル・中継の検査がアラーム {len(alarms)} 件のうち {len(mediation)} 件({_controls_text(mediation)})",
                         mediation))
    element, n = _top(alarms, "ne_token")
    if element is None:
        return out
    on_element = [a for a in alarms if _dims(a).get("ne_token") == element]
    out.append(_item("one_element", n / len(alarms), f"ne_token={element} がアラーム {len(alarms)} 件のうち {n} 件", on_element))
    with_tariff = [a for a in on_element if _dims(a).get("tariff_id")]
    tariffs = Counter(_dims(a)["tariff_id"] for a in with_tariff)
    without = len(on_element) - len(with_tariff)
    spread = (without + (len(with_tariff) - max(tariffs.values()) if len(tariffs) >= 2 else 0)) / len(on_element)
    if spread > 0:
        out.append(_item("across_tariffs", spread,
                         f"ne_token={element} のアラーム {len(on_element)} 件は1つのタリフに偏っていない"
                         f"(タリフを持たないもの {without} 件、タリフは {len(tariffs)} 種類)", on_element))
    here = [a for a in shifts if _dims(a).get("ne_token") == element]
    if here:
        d = _degree(here[0])
        m = d.get("measure")
        out.append(_item("volume_shift_on_element", 1.0,
                         f"ne_token={element} で{_MEASURE_NAMES.get(m, m)}のずれを特定(いま {_plain(m, d.get('now'))}、"
                         f"ふだん {_plain(m, d.get('usual_min'))} 〜 {_plain(m, d.get('usual_max'))}、"
                         f"1時間の区切り {len(here)} 個)", here))
    return out


def partner_evidence(alarms: Sequence[dict[str, Any]], store: AnalyticsStore | None) -> list[dict[str, Any]]:
    out = []
    shifts = [a for a in alarms if a["control"] == "VOLUME_SHIFT" and _dims(a).get("partner_id")]
    partner = [a for a in alarms if a["control"] == "SETTLEMENT_MISMATCH"
               or (a["control"] == "UNRATED_USAGE" and _is_roaming(a))] + shifts
    if partner:
        out.append(_item("partner_controls", _share(partner, alarms),
                         f"精算・ローミング未課金の検査がアラーム {len(alarms)} 件のうち {len(partner)} 件"
                         f"({_controls_text(partner)})", partner))
    roaming = [a for a in alarms if _is_roaming(a)]
    if roaming:
        out.append(_item("roaming", _share(roaming, alarms), f"ローミングのアラームが {len(alarms)} 件のうち {len(roaming)} 件",
                         roaming))
    who, n = _top(alarms, "partner_id")
    if who is None:
        return out
    on_partner = [a for a in alarms if _dims(a).get("partner_id") == who]
    out.append(_item("one_partner", n / len(alarms), f"partner_id={who} がアラーム {len(alarms)} 件のうち {n} 件", on_partner))
    here = [a for a in shifts if _dims(a).get("partner_id") == who]
    failed = []
    first, last = _first_event(alarms), _last_event(alarms)
    if store is not None and first is not None:
        try:
            events = store.log_events("PARTNER_SYNC", first - LOOKBACK, last + timedelta(hours=1))
        except NotImplementedError:
            events = []
        failed = [e for e in events if (e.get("attrs") or {}).get("partner") == who
                  and str((e.get("attrs") or {}).get("status", "")).lower() not in ("ok", "success", "")]
    if here:
        d = _degree(here[0])
        out.append(_item("partner_shift", 1.0, f"partner_id={who} で {d.get('measure')} のずれを特定(観測 "
                                               f"{d.get('observations')} 回)", here))
    elif failed:
        out.append(_item("partner_shift", 1.0, f"partner_id={who} の同期の失敗(PARTNER_SYNC)がログに {len(failed)} 件"))
    return out


def fraud_evidence(alarms: Sequence[dict[str, Any]], store: AnalyticsStore | None) -> list[dict[str, Any]]:
    out = []
    fraud = [a for a in alarms if a["control"] in FRAUD]
    if fraud:
        out.append(_item("fraud_controls", _share(fraud, alarms),
                         f"残高・zero-rating の検査がアラーム {len(alarms)} 件のうち {len(fraud)} 件({_controls_text(fraud)})",
                         fraud))
    definite = [a for a in alarms if a["side"] == "definite"]
    concentration, detail = 0.0, ""
    if store is not None and definite:
        subs = store.affected_subscribers(scopes_of(definite))
        total = sum(s["findings"] for s in subs)
        if total and len(subs) >= 1:
            concentration = sum((s["findings"] / total) ** 2 for s in subs)
            top = max(s["findings"] for s in subs)
            detail = f"finding {total} 件が加入者 {len(subs)} 人に分かれ、最多の1人で {top} 件(集中度 {concentration:.3f})"
    elif definite:
        findings = sum(int(a["count"] or 0) for a in definite)
        subs_n = sum(int(a["subscribers"] or 0) for a in definite)
        if findings and subs_n:
            concentration = max(0.0, 1 - subs_n / findings)
            detail = f"finding {findings} 件に対して加入者は概数で {subs_n} 人"
    if concentration > 0:
        out.append(_item("few_subscribers", concentration, detail, definite))
    cluster, n = _top(alarms, "cell_cluster")
    if cluster is not None:
        on_cluster = [a for a in alarms if _dims(a).get("cell_cluster") == cluster]
        out.append(_item("one_cell_cluster", n / len(alarms),
                         f"cell_cluster={cluster} がアラーム {len(alarms)} 件のうち {n} 件", on_cluster))
    rises = [a for a in alarms if a["control"] == "VOLUME_SHIFT" and _degree(a).get("direction") == "rise"
             and (_dims(a).get("cell_cluster") or str(_dims(a).get("rating_group") or "").startswith("zr-"))]
    if rises:
        d = _degree(rises[0])
        m = d.get("measure")
        where = "、".join(f"{p['column']}={p['value']}" for p in d.get("path") or [])
        out.append(_item("zero_rating_or_cluster_rise", 1.0,
                         f"{where} で{_MEASURE_NAMES.get(m, m)}が増加(いま {_plain(m, d.get('now'))}、"
                         f"ふだんの最大 {_plain(m, d.get('usual_max'))}、1時間の区切り {len(rises)} 個)", rises))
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
    for row in rows(conn, "SELECT signature, confirmed FROM cause_feedback"):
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
        base = sum(i["strength"] for i in items) / 4
        score = base * (1 + prior.get(cause, 0.0)) / (1 + top_prior)
        if prior.get(cause) and base > 0:
            items = [*items, _item("feedback", prior[cause],
                                   f"共通点の似た過去の確認 {info['similar']} 件のうち {info['by_cause'][cause]} 件が "
                                   f"{cause} と確認されている")]
        out.append({"cause": cause, "score": round(score, 4), "evidence_score": round(base, 4), "evidence": items})
    out.sort(key=lambda c: (-c["score"], CAUSES.index(c["cause"])))
    return out
