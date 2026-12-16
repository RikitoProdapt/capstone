"""運用の指標。GET /ops/metrics の中身。すべて業務のストアの表から、その場で数える。

- 遅れ: pipeline_progress(loader と detector が書く)
- エラー率: API は trace_span の入口の足跡、LLM は llm_call、取り込みは pipeline_progress
- トークン数と費用: llm_call
- 金額の指標: incident と adjustment
- 苦情の量: document(kind = complaint)。苦情の受付と管理は既存の CRM の仕事で、ここは取り込んだ分を数えるだけ
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any


def _f(v: Any) -> float | None:
    return float(v) if v is not None else None


def complaints(conn, days: int, as_of: date) -> dict[str, Any]:
    """取り込んだ苦情の量。`as_of` までの `days` 日(受付日)と、その前の同じ長さの期間。

    受付日の無い苦情は期間に入らない。サークルかプランの分からない苦情は `null` の行に数える。
    """
    start, prev_start = as_of - timedelta(days=days - 1), as_of - timedelta(days=2 * days - 1)
    base = "FROM document WHERE kind = 'complaint' AND doc_date BETWEEN %s AND %s"
    window = (start, as_of)

    def by(column: str) -> list[dict[str, Any]]:
        return [{column: r["k"], "count": r["n"], "previous": r["p"]} for r in conn.execute(
            f"""SELECT {column} AS k, count(*) FILTER (WHERE doc_date >= %s) AS n,
                       count(*) FILTER (WHERE doc_date < %s) AS p
                {base} GROUP BY 1 ORDER BY 2 DESC, 1 NULLS LAST""",          # noqa: S608 列名は固定の語
            (start, start, prev_start, as_of)).fetchall()]

    total = conn.execute(f"SELECT count(*) AS n {base}", window).fetchone()["n"]           # noqa: S608
    previous = conn.execute(f"SELECT count(*) AS n {base}", (prev_start, start - timedelta(days=1))).fetchone()["n"]  # noqa: S608
    per_day = {r["d"]: r["n"] for r in conn.execute(
        f"SELECT doc_date AS d, count(*) AS n {base} GROUP BY 1", window)}                 # noqa: S608
    return {"days": days, "from": start, "to": as_of, "total": total, "previous_total": previous,
            "by_day": [{"day": d, "count": per_day.get(d, 0)} for d in (start + timedelta(days=i) for i in range(days))],
            "by_circle": [x for x in by("circle") if x["count"] or x["previous"]],
            "by_plan": [x for x in by("plan") if x["count"] or x["previous"]]}


def collect(conn, *, complaint_days: int = 7, as_of: datetime | None = None) -> dict[str, Any]:
    now = datetime.now(timezone.utc)

    pipeline = []
    for r in conn.execute("SELECT * FROM pipeline_progress ORDER BY component"):
        lag = None
        if r["last_event_time"] and r["last_arrived_at"]:
            lag = (r["last_arrived_at"] - r["last_event_time"]).total_seconds()
        total = (r["records"] or 0) + (r["errors"] or 0)
        pipeline.append({
            "component": r["component"], "last_event_time": r["last_event_time"],
            "last_arrived_at": r["last_arrived_at"], "records": r["records"], "errors": r["errors"],
            "updated_at": r["updated_at"],
            "lag_seconds": lag,                                             # 出来事の時刻から、届くまで
            "idle_seconds": (now - r["updated_at"]).total_seconds(),        # 最後に進んでから、いままで
            "error_rate": (r["errors"] / total) if total else 0.0,
            "last_error_at": r["last_error_at"],
            # 最後の更新でエラーを数えた(検知なら、最後の「まとめる」が落ちたまま、まだ成功していない)
            "failing": r["last_error_at"] is not None and r["last_error_at"] >= r["updated_at"]})

    api = conn.execute(
        """SELECT count(*) AS requests,
                  count(*) FILTER (WHERE (attrs->>'status')::int >= 500) AS errors_5xx,
                  count(*) FILTER (WHERE (attrs->>'status')::int IN (401, 403)) AS denied,
                  percentile_cont(0.5) WITHIN GROUP (ORDER BY (attrs->>'duration_ms')::float) AS p50_ms,
                  percentile_cont(0.95) WITHIN GROUP (ORDER BY (attrs->>'duration_ms')::float) AS p95_ms
           FROM trace_span WHERE name = 'http.request' AND started_at > now() - interval '60 minutes'""").fetchone()

    def llm_window(where: str) -> dict[str, Any]:
        r = conn.execute(
            f"""SELECT count(*) AS calls, count(*) FILTER (WHERE outcome LIKE 'error:%%') AS errors,
                       COALESCE(sum(input_tokens),0) AS input_tokens, COALESCE(sum(output_tokens),0) AS output_tokens,
                       COALESCE(sum(cost_usd),0) AS cost_usd,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50_latency_ms,
                       percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_latency_ms
                FROM llm_call WHERE {where}""").fetchone()       # noqa: S608 条件の語は固定
        return {"calls": r["calls"], "errors": r["errors"],
                "error_rate": (r["errors"] / r["calls"]) if r["calls"] else 0.0,
                "input_tokens": int(r["input_tokens"]), "output_tokens": int(r["output_tokens"]),
                "cost_usd": float(r["cost_usd"]), "p50_latency_ms": _f(r["p50_latency_ms"]),
                "p95_latency_ms": _f(r["p95_latency_ms"])}

    by_model = [{"model": r["model"], "calls": r["calls"], "input_tokens": int(r["input_tokens"]),
                 "output_tokens": int(r["output_tokens"]), "cost_usd": float(r["cost_usd"])}
                for r in conn.execute(
                    """SELECT model, count(*) AS calls, sum(input_tokens) AS input_tokens,
                              sum(output_tokens) AS output_tokens, sum(cost_usd) AS cost_usd
                       FROM llm_call GROUP BY model ORDER BY model""")]
    degraded = conn.execute(
        """SELECT count(*) FILTER (WHERE (attrs->>'degraded')::boolean) AS degraded, count(*) AS turns
           FROM trace_span WHERE name = 'copilot.turn' AND started_at > now() - interval '24 hours'""").fetchone()

    risk = conn.execute(
        """SELECT COALESCE(sum((impact->>'amount_under')::numeric),0) AS under,
                  COALESCE(sum((impact->>'amount_over')::numeric),0) AS over, count(*) AS n
           FROM incident WHERE status IN ('open','confirmed')""").fetchone()
    stopped = conn.execute(
        """SELECT COALESCE(sum((impact->>'amount_under')::numeric),0) AS under, count(*) AS n
           FROM incident WHERE status IN ('mitigated','closed')""").fetchone()
    refunded = conn.execute(
        """SELECT COALESCE(sum(i.amount),0) AS amount, count(*) AS items
           FROM adjustment_item i JOIN adjustment a USING (adjustment_id)
           WHERE a.kind = 'credit' AND a.status = 'reconciled' AND i.state = 'done'""").fetchone()
    # 補償の額のうち、実際に払った分(実行の済んだ対象。突き合わせ前でも、止まった実行の済んだ分も入る)
    paid = conn.execute(
        """SELECT COALESCE(sum(i.amount),0) AS amount, count(*) AS items
           FROM adjustment_item i JOIN adjustment a USING (adjustment_id)
           WHERE a.kind = 'credit' AND i.state = 'done'""").fetchone()
    # 開いているインシデントの取りすぎのうち、まだ返していない額(インシデントごとに、払った補償を差し引いて 0 で止める)
    outstanding = conn.execute(
        """SELECT COALESCE(sum(GREATEST((n.impact->>'amount_over')::numeric - COALESCE(p.paid, 0), 0)),0) AS over
           FROM incident n LEFT JOIN (
               SELECT a.incident_id, sum(i.amount) AS paid
               FROM adjustment_item i JOIN adjustment a USING (adjustment_id)
               WHERE a.kind = 'credit' AND i.state = 'done' AND a.incident_id IS NOT NULL
               GROUP BY a.incident_id) p ON p.incident_id = n.incident_id
           WHERE n.status IN ('open','confirmed')""").fetchone()
    by_status = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, count(*) AS n FROM incident GROUP BY status")}
    detect = conn.execute(
        """WITH d AS (
               SELECT EXTRACT(EPOCH FROM (i.opened_at - min(a.first_event_time))) AS s
               FROM incident i JOIN alarm a ON a.incident_id = i.incident_id
               WHERE a.first_event_time IS NOT NULL AND i.status NOT IN ('merged','cleared') GROUP BY i.incident_id, i.opened_at)
           SELECT count(*) AS n, percentile_cont(0.5) WITHIN GROUP (ORDER BY s) AS median,
                  percentile_cont(0.95) WITHIN GROUP (ORDER BY s) AS p95 FROM d""").fetchone()
    # 最初のアラームを検知してから、インシデントの行ができるまで(要件: 5 分以内)。どちらも壁の時計
    to_incident = conn.execute(
        """WITH d AS (
               SELECT EXTRACT(EPOCH FROM (i.created_at - min(a.first_detected_at))) AS s
               FROM incident i JOIN alarm a ON a.incident_id = i.incident_id
               WHERE i.status NOT IN ('merged','cleared') GROUP BY i.incident_id, i.created_at)
           SELECT count(*) AS n, percentile_cont(0.5) WITHIN GROUP (ORDER BY s) AS median,
                  percentile_cont(0.95) WITHIN GROUP (ORDER BY s) AS p95, max(s) AS max FROM d""").fetchone()
    adj = {r["status"]: r["n"] for r in conn.execute("SELECT status, count(*) AS n FROM adjustment GROUP BY status")}
    security = {r["event"]: r["n"] for r in conn.execute(
        """SELECT event || CASE WHEN outcome = 'allowed' THEN '' ELSE ':' || outcome END AS event, count(*) AS n
           FROM audit_log WHERE at > now() - interval '24 hours'
             AND event IN ('access_denied','unmask','leakage_blocked','injection_blocked','approval_granted',
                           'approval_rejected','role_revoked','login')
           GROUP BY 1 ORDER BY 1""")}

    return {
        "generated_at": now,
        "pipeline": pipeline,
        "api": {"window_minutes": 60, "requests": api["requests"], "errors_5xx": api["errors_5xx"],
                "denied": api["denied"],
                "error_rate": (api["errors_5xx"] / api["requests"]) if api["requests"] else 0.0,
                "p50_ms": _f(api["p50_ms"]), "p95_ms": _f(api["p95_ms"])},
        "llm": {"last_24h": llm_window("at > now() - interval '24 hours'"), "all_time": llm_window("true"),
                "by_model": by_model,
                "copilot_turns_24h": degraded["turns"], "degraded_turns_24h": degraded["degraded"] or 0},
        "revenue": {
            # 開いているインシデントの、取り漏れ(入ってこなかった売上)と取りすぎ(返す義務のある額)
            "revenue_at_risk": {"undercharged": float(risk["under"]), "overcharged": float(risk["over"]),
                                "total": float(risk["under"] + risk["over"]), "incidents": risk["n"],
                                # 取りすぎのうち、補償でまだ返していない額
                                "overcharged_outstanding": float(outstanding["over"])},
            # 取り戻した分: 手当ての済んだインシデントの取り漏れと、突き合わせまで済んだ補償の額
            "leakage_recovered": {"undercharge_stopped": float(stopped["under"]), "incidents": stopped["n"],
                                  "credits_refunded": float(refunded["amount"]),
                                  "credited_subscribers": refunded["items"],
                                  # 実行の済んだ補償の額(突き合わせの前でも、払った分)
                                  "credits_paid": float(paid["amount"]), "paid_items": paid["items"]},
            "incidents_open": by_status.get("open", 0) + by_status.get("confirmed", 0),
            "incidents_by_status": by_status,
            # 最初の出来事の時刻から、インシデントを開くまで
            "time_to_detect_seconds": {"incidents": detect["n"], "median": _f(detect["median"]),
                                       "p95": _f(detect["p95"])},
            # 最初のアラームを検知してから、インシデントの行ができるまで
            "alarm_to_incident_seconds": {"incidents": to_incident["n"], "median": _f(to_incident["median"]),
                                          "p95": _f(to_incident["p95"]), "max": _f(to_incident["max"])},
        },
        "adjustments": {"by_status": adj},
        "security_24h": security,
        "complaints": complaints(conn, complaint_days, (as_of or now).date()),
    }
