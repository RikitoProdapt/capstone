"""縮退モードの回答。LLM を使わずに、同じツールの結果から決まった形の文を組み立てる。

質問の中身は読まない(読めるのは LLM だけ)。そのことを回答の先頭に書く。
ツールは利用者の権限で動かす。権限の無いツールは呼ばない(partner / retail にはチャージの状況だけを返す)。
"""
from __future__ import annotations

from typing import Any

from racopilot.auth.policy import Denied
from racopilot.copilot import tools as T

LABEL = "[Fallback] The language model is unavailable. Summary built from records; the question was not interpreted."
ABSTAIN = "No supporting records were found, so no answer is given."


def _money(v: Any) -> str:
    return "-" if v is None else f"Rs {float(v):,.2f}"


def compose(ctx: T.ToolContext) -> tuple[str, list[str]]:
    """(回答の文, 使った引用の ID)。引用は文の中に [cite:ID] の形でも入れる。"""
    try:
        if ctx.scope_type == "subscriber":
            lines, cites = _subscriber(ctx)
        else:
            lines, cites = _incident(ctx)
    except Denied:
        lines, cites = [], []
    if not cites:
        return f"{LABEL}\n{ABSTAIN}", []
    return "\n".join([LABEL, *lines]), cites


def _subscriber(ctx: T.ToolContext) -> tuple[list[str], list[str]]:
    p, token = ctx.principal, ctx.scope_id
    lines: list[str] = [f"Subscriber {token}"]
    cites: list[str] = []
    args = T.SubscriberPeriodIn(sub_token=token)
    tariffs: list[str] = []
    if p.has("subscriber.usage"):
        u = T.get_usage_summary(ctx, args)
        cites.append(u["cite"])
        lines.append(f"Period {u['period']['from'][:10]} to {u['period']['to'][:10]} [cite:{u['cite']}]")
        lines.append(f"- Usage: {u['totals']['usage_records']} records, total charged {_money(u['totals']['charged_amount'])}")
        for g in u["usage_summary"][:8]:
            lines.append(f"  - {g['service']}/{g['rating_group']} (tariff {g['tariff_id']}): {g['count']} records, "
                         f"quantity {g['quantity']} {g['unit'] or ''}, {_money(g['amount'])}"
                         + (f", unrated {g['unrated']}" if g["unrated"] else ""))
            if g["tariff_id"] and g["tariff_id"] not in tariffs:
                tariffs.append(g["tariff_id"])
        if u["findings"]:
            lines.append(f"- Findings: {len(u['findings'])}"
                         f" (overcharge {_money(u['totals']['overcharged'])}, leakage {_money(u['totals']['undercharged'])})")
            for f in u["findings"][:8]:
                lines.append(f"  - {f['control']}: record {f['ref_id']}, expected {_money(f['expected'])}, "
                             f"actual {_money(f['actual'])}, difference {_money(f['delta'])} [cite:{f['cite']}]")
                cites.append(f["cite"])
        else:
            lines.append("- Findings: none")
    if p.has("subscriber.recharge"):
        r = T.get_recharge_history(ctx, args)
        scope = f" (channel {r['channel']} only)" if r.get("channel") else ""
        lines.append(f"- Recharges{scope}: {len(r['recharges'])}, total {_money(r['total_amount'])}")
        for x in r["recharges"][:6]:
            lines.append(f"  - {x['ts']} {x['channel']} {_money(x['amount'])}"
                         f" (balance {_money(x['balance_before'])} -> {_money(x['balance_after'])}) [cite:{x['cite']}]")
            cites.append(x["cite"])
        for f in r.get("findings", [])[:5]:
            lines.append(f"  - {f['control']}: recharge {f['ref_id']}, difference {_money(f['delta'])} [cite:{f['cite']}]")
            cites.append(f["cite"])
    if p.has("tariff.read") and p.has("subscriber.usage"):
        for tariff_id in tariffs[:2]:
            t = T.lookup_tariff(ctx, T.TariffIn(tariff_id=tariff_id))
            if not t.get("found"):
                lines.append(f"- Tariff {tariff_id}: not in the tariff catalogue")
                continue
            lines.append(f"- Tariff {tariff_id} ({t['name']}, version {t['doc_version']}, effective {t['effective_from'][:10]})")
            for c in t["clauses"][:3]:
                lines.append(f"  - {c['source_ref']}: {c['text'][:160]} [cite:{c['cite']}]")
                cites.append(c["cite"])
    if not p.has("subscriber.usage"):
        lines.append("This role cannot see call or data usage history or location.")
    return lines, cites


def _incident(ctx: T.ToolContext) -> tuple[list[str], list[str]]:
    inc = T.get_incident_status(ctx, T.IncidentIn(incident_id=ctx.scope_id))
    if not inc.get("found"):
        return [], []
    cites = [inc["cite"]]
    lines = [f"Incident {inc['incident_id']}: {inc['title']} (status {inc['status']}) [cite:{inc['cite']}]",
             f"First alarm {inc['first_alarm_at']}, {inc['alarm_count']} alarms"]
    if inc["confirmed_cause"]:
        lines.append(f"- Confirmed cause: {inc['confirmed_cause']}")
    lines.append("- Ranked causes")
    for i, c in enumerate(inc["ranked_causes"], 1):
        evidence = c.get("evidence") or []
        first = evidence[0] if evidence else ""
        if isinstance(first, dict):      # detector の根拠は {kind, strength, text, alarm_ids}
            first = first.get("text") or ""
        lines.append(f"  {i}. {c.get('cause')} (score {c.get('score')})"
                     + (f" evidence: {str(first)[:200]}" if first else ""))
    if not inc["ranked_causes"]:
        lines.append("  (none yet)")
    imp = inc["impact"] or {}
    lines.append(f"- Impact: {imp.get('subscribers', '-')} subscribers, overcharge {_money(imp.get('amount_over'))}, "
                 f"leakage {_money(imp.get('amount_under'))}" + (" (estimated)" if imp.get("estimated") else ""))
    for g in inc["alarms_by_control"][:6]:
        lines.append(f"  - {g['control']}: {g['alarms']} alarms, {g['count']} records, "
                     f"overcharge {_money(g['amount_over'])}, leakage {_money(g['amount_under'])}")
    for s in inc["sample_alarms"][:3]:
        cites.append(s["cite"])
        lines.append(f"  e.g. {s['control']} {s['bucket_start']} [cite:{s['cite']}]")
    for a in inc["adjustments"][:5]:
        lines.append(f"- Adjustment {a['adjustment_id']}: {a['kind']}/{a['scope']}, status {a['status']}")
    return lines, cites
