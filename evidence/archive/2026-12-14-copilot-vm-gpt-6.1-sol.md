# Copilot time, tokens and cost measurement (2026-12-14, Azure VM)

_Japanese version below: [日本語](#japanese)_

> **Superseded** by [`evidence/copilot/2026-12-16-model-comparison.md`](../copilot/2026-12-16-model-comparison.md) and [`evidence/copilot/2026-12-16-two-agents.md`](../copilot/2026-12-16-two-agents.md); kept as a dated record, not relied on.

A dated measurement record. Kept as the facts at that time and not rewritten afterwards. The VM's commit at measurement time was `a28fba5` (main when this record was written: `d3442e8`).

## Conditions: `gpt-6.1-sol`, reasoning effort `low`

Five questions close to the brief's sample questions were sent to the API on the VM, each in a new conversation (RA analyst `analyst1`).
Tokens and cost were collected from the record the API writes on every LLM call (`llm_call`), grouped by the response's trace id.

| Question | Scope | Time | LLM calls | Input tokens | Output tokens | Cost (USD) | Result |
|---|---|---|---|---|---|---|---|
| Root cause, affected subscribers, revenue at risk | Incident | 14.9 s | 2 | 6,931 | 370 | 0.0135 | Abstained (the claim about after 06:00 does not match the records) |
| Tariffs changed in 7 days, and whether they match the anomaly | Incident | 28.3 s | 3 | 14,362 | 1,538 | 0.0254 | Answered (10 citations) |
| Legitimate use or abuse | Incident | 9.9 s | 2 | 6,887 | 391 | 0.0098 | Answered |
| Credit proposal for over-charged subscribers | Incident | 7.3 s | 2 | 6,889 | 179 | 0.0077 | Answered (the over-charge is zero, so no proposal) |
| Explanation for a subscriber who says they were charged twice yesterday | Subscriber | 10.9 s | 2 | 6,474 | 331 | 0.0084 | Abstained (no duplicate record) |

- Per question: average **0.0130 USD**, about 8,300 input tokens, about 560 output tokens, 2.2 LLM calls.
- Input includes the system instructions and tool definitions sent every time, plus tool results (breakdown not measured).
- Time: 7.3–28.3 s. **Does not meet the 8 s P95 target.** LLM call time (sum of `llm_call.latency_ms`) is 97% or more of the total for every question. Tool and API time is 0.1–0.3 s.
  With only 5 questions, P95 was not computed.

## Cost estimate

Usage assumptions (working values; to be agreed with the operator):

- 400 concurrent users (the brief's scale). 20 questions per user per day. 8,000 questions per day.
- Each question is about the same as the 5 above (2–3 tool round trips).

| Model | Per question | Per day (8,000 questions) | Per month (30 days) |
|---|---|---|---|
| `gpt-6.1-sol` (measured) | 0.0130 USD | 104 USD | about 3,100 USD |
| `gpt-6.1-terra` (converted by price ratio) | about 0.0065 USD | about 52 USD | about 1,600 USD |
| `gpt-6-luna` (converted by price ratio) | about 0.0007 USD | about 5 USD | about 160 USD |

- terra and luna are just the same token counts multiplied by the price ratio. A different model also changes the tool round trips and output length, so re-measure.
- Prices have not yet been checked against OpenAI's official price list (`PRICES` in `services/src/racopilot/copilot/llm.py`).
- Which model to use will be decided after comparing answer correctness in the AI quality evaluation. Not on cost alone.

## Ways to cut time (toward the 8 s P95 target; not yet tried)

- Call the tools often called on the first question (incident summary, subscriber usage summary) up front when the conversation starts, and pass the results with the instructions (one fewer round trip).
- Lower reasoning effort below `low`, or use a faster model (terra, luna). Decide together with the quality evaluation.
- Stream the answer (shortens time to first character; total time does not change).

---

<a id="japanese"></a>

# copilot の時間・トークン・費用の測定(2026-12-14、Azure の VM)

> **置き換わった記録。** 今は [`evidence/copilot/2026-12-16-model-comparison.md`](../copilot/2026-12-16-model-comparison.md)、[`evidence/copilot/2026-12-16-two-agents.md`](../copilot/2026-12-16-two-agents.md) を見る。日付つきの記録として残すだけで、根拠にしない。

日付つきの測定の記録。その時点の事実として残し、後から書き換えない。測った時の VM のコミットは `a28fba5`(この記録を書いた時の main は `d3442e8`)。

## 条件: `gpt-6.1-sol`、推論の深さ `low`

VM の上の API に、課題のサンプルの問いに近い5問を、それぞれ新しい会話で投げた(分析担当 `analyst1`)。
トークンと費用は、API が LLM を呼ぶたびに書く記録(`llm_call`)を、応答の trace id で集めた。

| 問い | 範囲 | 時間 | LLM の呼び出し | 入力トークン | 出力トークン | 費用 (USD) | 結果 |
|---|---|---|---|---|---|---|---|
| 原因、影響を受けた加入者、危険な収益 | インシデント | 14.9 秒 | 2 | 6,931 | 370 | 0.0135 | 控えた(06:00 以降の話と記録が合わない) |
| 7日で変わった料金と、異常が合うか | インシデント | 28.3 秒 | 3 | 14,362 | 1,538 | 0.0254 | 答えた(引用 10) |
| 正当な利用か悪用か | インシデント | 9.9 秒 | 2 | 6,887 | 391 | 0.0098 | 答えた |
| 取りすぎた加入者への補償の提案 | インシデント | 7.3 秒 | 2 | 6,889 | 179 | 0.0077 | 答えた(取りすぎは 0 円なので提案なし) |
| 昨日2回引かれたという加入者への説明 | 加入者 | 10.9 秒 | 2 | 6,474 | 331 | 0.0084 | 控えた(二重の記録が無い) |

- 1問あたり: 平均 **0.0130 USD**、入力 約 8,300 トークン、出力 約 560 トークン、LLM の呼び出し 2.2 回。
- 入力には、毎回送るシステムの指示とツールの定義と、ツールの結果が入る(内訳は測っていない)。
- 時間: 7.3〜28.3 秒。**P95 8 秒の目標に届いていない。** LLM の呼び出しの時間(`llm_call.latency_ms` の合計)が、どの問いでも全体の 97% 以上。ツールと API の時間は 0.1〜0.3 秒。
  5問だけなので P95 は出していない。

## 費用の見積もり

使い方の仮定(仮の値。事業者と決める):

- 同時に使う人 400(課題の規模)。1人が1日に 20 問。1日 8,000 問。
- 1問の中身は、上の5問と同じくらい(ツールの往復 2〜3 回)。

| モデル | 1問 | 1日(8,000 問) | 1か月(30日) |
|---|---|---|---|
| `gpt-6.1-sol`(測った値) | 0.0130 USD | 104 USD | 約 3,100 USD |
| `gpt-6.1-terra`(値段の比で換算) | 約 0.0065 USD | 約 52 USD | 約 1,600 USD |
| `gpt-6-luna`(値段の比で換算) | 約 0.0007 USD | 約 5 USD | 約 160 USD |

- terra と luna は、同じトークン数で値段の比を掛けただけ。モデルが違えば、ツールの往復と出力の長さも変わるので、測り直す。
- 値段は、OpenAI の公式の価格表とはまだ照らし合わせていない(`services/src/racopilot/copilot/llm.py` の `PRICES`)。
- どのモデルにするかは、AI 品質の評価で答えの正しさを比べてから決める。費用だけでは決めない。

## 時間を縮める手(P95 8 秒の目標に向けて。まだ試していない)

- 1問目でよく呼ばれるツール(インシデントの要約、加入者の利用の集計)を、会話を始める時に先に呼んで、指示と一緒に渡す(往復を1回減らす)。
- 推論の深さを `low` より下げる、または速いモデル(terra、luna)にする。品質の評価と合わせて決める。
- 答えを流しながら返す(最初の文字までの時間を縮める。全体の時間は変わらない)。
