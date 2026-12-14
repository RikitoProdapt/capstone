"""縮退モードの回答。LLM を使わずに、同じツールの結果から決まった形の文を組み立てる。

質問の中身は読まない(読めるのは LLM だけ)。そのことを回答の先頭に書く。
ツールは利用者の権限で動かす。権限の無いツールは呼ばない(partner / retail にはチャージの状況だけを返す)。
"""
from __future__ import annotations

from typing import Any

from racopilot.auth.policy import Denied
from racopilot.copilot import tools as T

LABEL = "【縮退モード】LLM を使えないため、記録から機械的に組み立てた要約を返す。質問の文面は解釈していない。"
ABSTAIN = "根拠になる記録を確認できなかったため、回答を控える。"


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
    lines: list[str] = [f"加入者 {token}"]
    cites: list[str] = []
    args = T.SubscriberPeriodIn(sub_token=token)
    tariffs: list[str] = []
    if p.has("subscriber.usage"):
        u = T.get_usage_summary(ctx, args)
        cites.append(u["cite"])
        lines.append(f"期間 {u['period']['from'][:10]} 〜 {u['period']['to'][:10]} [cite:{u['cite']}]")
        lines.append(f"■ 利用 {u['totals']['usage_records']} 件、課金の合計 {_money(u['totals']['charged_amount'])}")
        for g in u["usage_summary"][:8]:
            lines.append(f"  - {g['service']}/{g['rating_group']}(タリフ {g['tariff_id']}): {g['count']} 件、"
                         f"量 {g['quantity']} {g['unit'] or ''}、{_money(g['amount'])}"
                         + (f"、未課金 {g['unrated']} 件" if g["unrated"] else ""))
            if g["tariff_id"] and g["tariff_id"] not in tariffs:
                tariffs.append(g["tariff_id"])
        if u["findings"]:
            lines.append(f"■ 検査で見つかった食い違い {len(u['findings'])} 件"
                         f"(取りすぎ {_money(u['totals']['overcharged'])}、取り漏れ {_money(u['totals']['undercharged'])})")
            for f in u["findings"][:8]:
                lines.append(f"  - {f['control']}: 記録 {f['ref_id']}、あるべき額 {_money(f['expected'])}、"
                             f"実際 {_money(f['actual'])}、差 {_money(f['delta'])} [cite:{f['cite']}]")
                cites.append(f["cite"])
        else:
            lines.append("■ 検査で見つかった食い違いは無い")
    if p.has("subscriber.recharge"):
        r = T.get_recharge_history(ctx, args)
        scope = f"(経路 {r['channel']} の分だけ)" if r.get("channel") else ""
        lines.append(f"■ チャージ{scope} {len(r['recharges'])} 件、合計 {_money(r['total_amount'])}")
        for x in r["recharges"][:6]:
            lines.append(f"  - {x['ts']} {x['channel']} {_money(x['amount'])}"
                         f"(残高 {_money(x['balance_before'])} → {_money(x['balance_after'])}) [cite:{x['cite']}]")
            cites.append(x["cite"])
        for f in r.get("findings", [])[:5]:
            lines.append(f"  - {f['control']}: チャージ {f['ref_id']}、差 {_money(f['delta'])} [cite:{f['cite']}]")
            cites.append(f["cite"])
    if p.has("tariff.read") and p.has("subscriber.usage"):
        for tariff_id in tariffs[:2]:
            t = T.lookup_tariff(ctx, T.TariffIn(tariff_id=tariff_id))
            if not t.get("found"):
                lines.append(f"■ タリフ {tariff_id}: 料金表に無い")
                continue
            lines.append(f"■ タリフ {tariff_id}({t['name']}、版 {t['doc_version']}、{t['effective_from'][:10]} から)")
            for c in t["clauses"][:3]:
                lines.append(f"  - {c['source_ref']}: {c['text'][:160]} [cite:{c['cite']}]")
                cites.append(c["cite"])
    if not p.has("subscriber.usage"):
        lines.append("この役割では、通話や通信の履歴と位置は返せない。")
    return lines, cites


def _incident(ctx: T.ToolContext) -> tuple[list[str], list[str]]:
    inc = T.get_incident_status(ctx, T.IncidentIn(incident_id=ctx.scope_id))
    if not inc.get("found"):
        return [], []
    cites = [inc["cite"]]
    lines = [f"インシデント {inc['incident_id']}: {inc['title']}(状態 {inc['status']}) [cite:{inc['cite']}]",
             f"最初のアラーム {inc['first_alarm_at']}、アラーム {inc['alarm_count']} 件"]
    if inc["confirmed_cause"]:
        lines.append(f"■ 確認済みの原因: {inc['confirmed_cause']}")
    lines.append("■ 原因の順位")
    for i, c in enumerate(inc["ranked_causes"], 1):
        evidence = c.get("evidence") or []
        first = evidence[0] if evidence else ""
        if isinstance(first, dict):      # detector の根拠は {kind, strength, text, alarm_ids}
            first = first.get("text") or ""
        lines.append(f"  {i}. {c.get('cause')}(点数 {c.get('score')})"
                     + (f" 根拠: {str(first)[:200]}" if first else ""))
    if not inc["ranked_causes"]:
        lines.append("  (まだ無い)")
    imp = inc["impact"] or {}
    lines.append(f"■ 影響: 加入者 {imp.get('subscribers', '-')} 人、取りすぎ {_money(imp.get('amount_over'))}、"
                 f"取り漏れ {_money(imp.get('amount_under'))}" + ("(推定)" if imp.get("estimated") else ""))
    for g in inc["alarms_by_control"][:6]:
        lines.append(f"  - {g['control']}: アラーム {g['alarms']} 件、記録 {g['count']} 件、"
                     f"取りすぎ {_money(g['amount_over'])}、取り漏れ {_money(g['amount_under'])}")
    for s in inc["sample_alarms"][:3]:
        cites.append(s["cite"])
        lines.append(f"  例: {s['control']} {s['bucket_start']} [cite:{s['cite']}]")
    for a in inc["adjustments"][:5]:
        lines.append(f"■ 是正 {a['adjustment_id']}: {a['kind']}/{a['scope']} 状態 {a['status']}")
    return lines, cites
