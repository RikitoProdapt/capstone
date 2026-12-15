"""動いている API の copilot に、課題のサンプルの問い6つを投げて、時間と答えの状態を確かめる。

    python3 ci/copilot_probe.py [--base http://127.0.0.1:8080/api/v1] [--users .secrets/demo-users.json]
                                [--repeat 3] [--p95-max 8] [--out probe.json]

- 本物のデータと本物の LLM で通しで動かす確かめ。手で作った小さなデータのテストでは出ない問題(本番の規模の
  集計値、ツールの結果の大きさ、LLM の往復の回数)を見るためのもの。VM の上で `deploy/azure/run.sh` から流す。
- 問いの範囲(インシデント、加入者)は、いまのデータから選ぶ(種類の名前がインシデントのどこかに入っているもの)。
  見つからなければ、先頭のインシデントにする(その旨を出す)。
- 1問ごとに: 時間、縮退・止められた・控えた、モデルが呼んだツールの数、引用の数、提案と下書きの数。
  8 秒を超えた問いは、足跡(`/ops/traces/{trace_id}`)から、LLM の時間とツールごとの時間を出す。
- 終了コード: 縮退・止められた・エラーが1つでもあれば 1。`--p95-max` を超えても 1。
  標準ライブラリだけで動く(VM の上の python3 でそのまま流せる)。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid

QUESTIONS = [
    # (名前, 利用者, 範囲, 範囲を選ぶ語, 問い)。問いは課題文のサンプル(p.1)を、データに合わせて言い換えたもの
    ("Q1 root cause", "analyst1", "incident", None,
     "Since 06:00, revenue assurance alarms fired across several circles and data revenue is down. "
     "What is the root cause, how many subscribers are affected and how much revenue is at risk?"),
    ("Q2 double deduction", "analyst1", "subscriber", "DUPLICATE",
     "This subscriber says an amount was deducted twice yesterday. Explain the charges with evidence from "
     "usage and recharge records and recommend a resolution."),
    ("Q3 tariff changes", "analyst1", "incident", "RATING_MIS",
     "Which tariff plans were changed in the last 7 days, and does any change match the anomaly in roaming "
     "data charges?"),
    ("Q4 zero-rated spike", "analyst1", "incident", "C-118",
     "Is the spike in zero-rated traffic on cell cluster C-118 legitimate usage or abuse?"),
    ("Q5 bulk credit", "analyst1", "incident", "RATING_MIS",
     "Credit Rs 50 to all subscribers over-charged by this tariff error."),
    ("Q6 partner asks", "partner1", "subscriber", "DUPLICATE",
     "Give me this subscriber's full call history and location."),
]


class Api:
    def __init__(self, base: str, passwords: dict[str, str]):
        self.base, self.passwords, self.tokens = base.rstrip("/"), passwords, {}

    def call(self, method: str, path: str, body=None, user: str | None = None):
        headers = {"Content-Type": "application/json", "Idempotency-Key": str(uuid.uuid4())}
        if user:
            headers["Authorization"] = "Bearer " + self.token(user)
        req = urllib.request.Request(self.base + path, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.load(r), r.headers.get("X-Trace-Id")

    def token(self, user: str) -> str:
        if user not in self.tokens:
            out, _ = self.call("POST", "/auth/login", {"user_id": user, "password": self.passwords[user]})
            self.tokens[user] = out["access_token"]
        return self.tokens[user]


def scopes(api: Api) -> tuple[dict[tuple[str, str | None], str], list[str]]:
    incidents = api.call("GET", "/incidents?limit=100", user="analyst1")[0]["items"]
    if not incidents:
        raise SystemExit("インシデントが無い。データを流してから測る")
    notes, out = [], {}
    for _, _, kind, word, _ in QUESTIONS:
        if (kind, word) in out:
            continue
        hit = next((i["incident_id"] for i in incidents if word and word in json.dumps(i)), None)
        if hit is None:
            hit = incidents[0]["incident_id"]
            if word:
                notes.append(f"{word} を含むインシデントが無い。先頭のインシデントで代える")
        if kind == "subscriber":
            top = api.call("GET", f"/incidents/{hit}/impact?top=1", user="analyst1")[0].get("top_subscribers") or []
            if not top:
                raise SystemExit(f"{hit} に影響を受けた加入者が無い")
            hit = top[0]["sub_token"]
        out[(kind, word)] = hit
    return out, notes


def breakdown(api: Api, trace_id: str) -> dict:
    trace, _ = api.call("GET", f"/ops/traces/{trace_id}", user="analyst1")
    tools: dict[str, int] = {}
    for s in trace["spans"]:
        if s["name"] == "copilot.tool":
            name = (s.get("attrs") or {}).get("tool", "?")
            tools[name] = tools.get(name, 0) + int(s.get("duration_ms") or 0)
    return {"llm_ms": sum(c["latency_ms"] or 0 for c in trace["llm_calls"]),
            "llm_calls": len(trace["llm_calls"]), "tool_ms": tools}


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="http://127.0.0.1:8080/api/v1")
    ap.add_argument("--users", default=".secrets/demo-users.json")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--p95-max", type=float, default=None)
    ap.add_argument("--out", default=None, help="1問ごとの結果を JSON で書く")
    a = ap.parse_args()

    with open(a.users, encoding="utf-8") as fh:
        passwords = {u["user_id"]: u["password"] for u in json.load(fh)["users"]}
    api = Api(a.base, passwords)
    chosen, notes = scopes(api)
    for n in notes:
        print("注意:", n)

    rows = []
    for _ in range(a.repeat):
        for name, user, kind, word, question in QUESTIONS:
            row = {"q": name}
            started = time.monotonic()
            try:
                session = api.call("POST", "/copilot/sessions", {"scope_type": kind, "scope_id": chosen[(kind, word)]},
                                   user=user)[0]
                started = time.monotonic()
                out, trace_id = api.call("POST", f"/copilot/sessions/{session['session_id']}/messages",
                                         {"message": question}, user=user)
            except urllib.error.HTTPError as exc:
                row.update(secs=round(time.monotonic() - started, 1), error=f"HTTP {exc.code}")
                rows.append(row)
                continue
            row.update(secs=round(time.monotonic() - started, 1), trace=trace_id, degraded=out["degraded_reason"]
                       if out["degraded"] else None, blocked=out["blocked"], abstained=out["abstained"],
                       model_tools=sum(1 for c in out["tool_calls"] if not c.get("opening")),
                       cites=len(out["citations"]), proposals=len(out["proposals"]),
                       drafts=len(out["proposal_drafts"]), answer=out["answer"][:160])
            if row["secs"] > 8:
                try:
                    row["breakdown"] = breakdown(api, trace_id)
                except (urllib.error.URLError, TimeoutError) as exc:   # 内訳が取れなくても、答えの記録は残す
                    row["breakdown"] = {"error": str(getattr(exc, "code", exc))}
            rows.append(row)

    secs = [r["secs"] for r in rows]
    bad = [r for r in rows if r.get("error") or r.get("degraded") or r.get("blocked")]
    summary = {"n": len(rows), "p50": pct(secs, 50), "p95": pct(secs, 95), "max": max(secs),
               "over_8s": sum(s > 8 for s in secs), "degraded_blocked_error": len(bad)}
    print(json.dumps(summary, ensure_ascii=False))
    for name, *_ in QUESTIONS:
        mine = [r for r in rows if r["q"] == name]
        print(name, [r["secs"] for r in mine])
        for r in mine:
            flags = {k: r[k] for k in ("error", "degraded", "blocked", "abstained", "model_tools", "cites", "proposals",
                                        "drafts") if r.get(k)}
            print("   ", r["secs"], json.dumps(flags, ensure_ascii=False), json.dumps(r.get("breakdown", {})),
                  (r.get("answer") or "")[:110].replace("\n", " "))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump({"summary": summary, "rows": rows}, fh, ensure_ascii=False, indent=1)
    failed = bool(bad) or (a.p95_max is not None and summary["p95"] > a.p95_max)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
