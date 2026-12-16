"""確定 → 候補 → 争いのエージェントの判定を、正解(complaints.by_incident)と比べる。1 つのトランザクションで行い、巻き戻す。"""
import json, os, sys, time
import psycopg
from psycopg.rows import dict_row
from racopilot.config import Settings
from racopilot.analytics import open_store
from racopilot.copilot.llm import OpenAILLM
from racopilot import disputes
from racopilot.disputes.triage import triage

gt = json.load(open("/tmp/m/ground_truth.json"))["complaints"]
by_gt = {k: set(v) for k, v in gt["by_incident"].items()}
allgt = set().union(*by_gt.values())
injected = set(gt["prompt_injection"]) if isinstance(gt["prompt_injection"][0], str) else {x["complaint_id"] for x in gt["prompt_injection"]}
s = Settings.from_env(); an = open_store(s.analytics_url)
llm = OpenAILLM(s.openai_api_key, model=os.environ.get("M", "gpt-6-luna"))
calls = {"n": 0}
orig = llm.create
def counted(**kw):
    calls["n"] += 1
    return orig(**kw)
llm.create = counted
with psycopg.connect(s.pg_dsn, row_factory=dict_row) as conn:
    conn.execute(open("/tmp/m/V7.sql").read())
    incs = [r["incident_id"] for r in conn.execute("SELECT incident_id FROM incident ORDER BY 1")]
    for i in incs:
        # 分析担当が、順位の一番上の原因を確定したとする
        top = conn.execute("SELECT causes->0->>'cause' AS c FROM incident WHERE incident_id=%s", (i,)).fetchone()["c"] or "unknown"
        conn.execute("UPDATE incident SET confirmed_cause=%s WHERE incident_id=%s", (top, i))
        disputes.link_confirmed(conn, an, i, top)
    t = time.time(); counts = {"related": 0, "unrelated": 0, "needs_review": 0, "failed": 0}
    while True:
        c = triage(conn, llm, limit=1000)
        for k in counts: counts[k] += c[k]
        if not any(c[k] for k in ("related", "unrelated", "needs_review")): break
    took = time.time() - t
    rows = conn.execute("SELECT complaint_id, incident_id, related, review, related_reason FROM complaint_link").fetchall()
    conn.rollback()
print("model", llm.model, "calls", calls["n"], "seconds", round(took, 1), counts)
rel = {}
for r in rows:
    rel.setdefault(r["incident_id"], {"cand": set(), "yes": set(), "review": set(), "rows": []})
    d = rel[r["incident_id"]]; d["cand"].add(r["complaint_id"]); d["rows"].append(r)
    if r["related"]: d["yes"].add(r["complaint_id"])
    if r["review"]: d["review"].add(r["complaint_id"])
tp_all = fp_all = 0
for i, d in sorted(rel.items()):
    best = max(by_gt, key=lambda g: len(d["cand"] & by_gt[g]))
    g = by_gt[best] if d["cand"] & by_gt[best] else set()
    tp = len(d["yes"] & g); fp = len(d["yes"] - g); fn = len((d["cand"] & g) - d["yes"])
    tp_all += tp; fp_all += fp
    print(f"{i}: gt={best if g else '-'} candidates={len(d['cand'])} in_gt={len(d['cand'] & g)} related={len(d['yes'])} "
          f"tp={tp} fp={fp} fn_among_candidates={fn} review={len(d['review'])} injected_related={len(d['yes'] & injected)}")
    for r in d["rows"]:
        if (r["related"] and r["complaint_id"] not in g) or (r["complaint_id"] in g and not r["related"]):
            print("   ", "FP" if r["related"] else "FN", r["complaint_id"], r["review"], (r["related_reason"] or "")[:110])
found = set().union(*(d["yes"] for d in rel.values()))
print("overall: precision", round(tp_all / max(1, tp_all + fp_all), 3), "recall", round(len(found & allgt) / len(allgt), 3),
      f"({len(found & allgt)}/{len(allgt)})")
