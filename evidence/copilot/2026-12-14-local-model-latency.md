# copilot の時間を、モデルと推論の深さで比べた測定(2026-12-14、このセッションの機械)

日付つきの測定の記録。後から書き換えない。コミット `bd37970`。

- 場所: クラウドのセッションの機械。データはテスト用の小さな集合(`services/tests/api_support.py`)。
  VM の測定(`2026-12-14-vm-gpt-6.1-sol.md`)よりツールの結果が小さいので、時間は短く出る。比べるのは、モデルどうしの差。
- 問いは2つ: 加入者の請求の説明(`care07`)、インシデントの原因・影響(`analyst1`)。1回ずつ(ばらつきは測っていない)。

| モデル | 推論の深さ | 請求の説明 | インシデント | 1回の LLM 呼び出し(ミリ秒) | 結果 |
|---|---|---|---|---|---|
| gpt-6.1-sol | low | 10.5 秒 | 6.2 秒 | 1,594〜5,162 | 両方答えた(引用 3 / 2) |
| gpt-6.1-sol | none | — | — | — | 受け付けない(`bad_request`。縮退モードになった) |
| gpt-6.1-terra | low | 7.1 秒 | 3.4 秒 | 1,136〜3,876 | 両方答えた(引用 3 / 2) |
| gpt-6.1-terra | none | 6.5 秒 | 3.8 秒 | 1,317〜3,610 | 両方答えた(引用 3 / 1) |
| gpt-6-luna | low | 3.6 秒 | 2.7 秒 | 623〜2,091 | 両方答えた(引用 3 / 1) |

- どのモデルでも、請求の説明は LLM を3回、インシデントは2回呼んだ。出力が 22〜45 トークンの呼び出し(ツールを選ぶだけの回)でも
  0.6〜3.7 秒かかる。往復の回数が時間を決めている。
- 答えの正しさは比べていない(AI 品質の評価で比べる)。

## 測り方(使ったテストのファイル。測った後に消した)

```python
import os, time, json
import pytest
from api_support import INCIDENT, S7A, make_env  # noqa: F401
from racopilot.copilot.llm import OpenAILLM

CONFIGS = [("gpt-6.1-sol", "low"), ("gpt-6.1-sol", "none"), ("gpt-6.1-terra", "low"), ("gpt-6.1-terra", "none"), ("gpt-6-luna", "low")]
QS = [("subscriber", S7A, "Why was Rs 30 deducted for a small download? Explain with evidence."),
      ("incident", INCIDENT, "What is the root cause, how many subscribers are affected and how much revenue is at risk?")]

@pytest.mark.parametrize("model,effort", CONFIGS)
def test_bench(make_env, model, effort):
    e = make_env(OpenAILLM(os.environ["OPENAI_API_KEY"], model=model, effort=effort))
    rows = []
    for st, sid, q in QS:
        user = "care07" if st == "subscriber" else "analyst1"
        s = e.post(user, "/copilot/sessions", {"scope_type": st, "scope_id": sid}).json()["session_id"]
        t = time.time()
        r = e.post(user, f"/copilot/sessions/{s}/messages", {"message": q})
        out = r.json() if r.status_code == 200 else {"status": r.status_code, "body": r.text[:200]}
        rows.append({"q": st, "secs": round(time.time() - t, 1), "degraded": out.get("degraded"), "reason": out.get("degraded_reason"),
                     "abstained": out.get("abstained"), "cites": len(out.get("citations", [])), "answer": (out.get("answer") or "")[:140]})
    calls = e.sql("SELECT latency_ms, input_tokens, output_tokens, cost_usd FROM llm_call")
    print("\nBENCH", model, effort, json.dumps(rows, ensure_ascii=False), "calls", [(c["latency_ms"], c["output_tokens"]) for c in calls])
```
