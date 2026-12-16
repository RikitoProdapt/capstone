WITH t AS (
  SELECT trace_id, bool_or(model='gpt-6-luna') AS dispute, sum(latency_ms) AS ms
  FROM llm_call WHERE at >= '2026-12-16T05:45:29Z' AND purpose IN ('copilot_chat','bill_explain') GROUP BY trace_id)
SELECT CASE WHEN dispute THEN 'billing_dispute' ELSE 'revenue_assurance' END AS agent, count(*),
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY ms)::numeric/1000,1) p50,
       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY ms)::numeric/1000,1) p95,
       round(max(ms)::numeric/1000,1) mx, sum(CASE WHEN ms > 8000 THEN 1 ELSE 0 END) over8s
FROM t GROUP BY 1;
