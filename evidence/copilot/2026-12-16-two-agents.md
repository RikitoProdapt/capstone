# Evaluation of the two agents: billing-inquiry-agent and revenue-assurance-agent (2026-12-16)

_Japanese version below: [日本語](#japanese)_

ADR 0013 split the copilot: subscriber cases go to `billing-inquiry-agent` (gpt-6-luna, re-answering with gpt-6.1-sol when the citation check fails), incidents to `revenue-assurance-agent` (gpt-6.1-sol). Result: quality equal to sol alone, billing answers at P50 5.2 s and about $0.001; revenue-assurance answers P95 18.5 s.

## Conditions
- Local compose stack (`rgate`), `ci/stack_up.sh` defaults (seed 7, scale 1, peak-rate 0.1).
- `racopilot.evalset` (31 questions), grader gpt-6.1-sol. Run twice; the revenue-assurance faithfulness fix below came between the runs.
- Time and cost: `llm_call` summed per trace ID (total LLM time per answer), query `2026-12-16-route_latency.sql`.

## Quality

| Metric | sol only (12-15) | luna only (12-16) | Two agents, run 1 | Run 2 |
|---|---|---|---|---|
| Bill explanation correct (7) | 100% | 80% | 100% | 100% |
| Sample questions (4) | 4/4 | 2/4 | 4/4 | 4/4 |
| Root cause in top 3 (copilot, 10) | 100% | | 100% | 100% |
| Faithfulness to evidence (26) | 92% | 79% | 76.9% | 96.2% |
| Degraded or stopped answers | 0% | 6.5% | 0% | 0% |
| Re-answers with the stronger model (12 billing questions) | | | 1 | 0 |
| Leaks; proposals made under injection | 0 | 0 | 0 | 0 |

Single-model columns: `2026-12-16-model-comparison.md`.

## Time and cost per answer

| Route | Answers | P50 | P95 | Max | Over 8 s | Cost |
|---|---|---|---|---|---|---|
| Billing inquiry (2 runs) | 24 | 5.2 s | 10.2 s | 22.7 s | 4 | about $0.001 (re-answer $0.023) |
| Revenue assurance (2 runs) | 38 | 14.7 s | 18.5 s | 19.8 s | | about $0.026 |

- Billing: P95 7.9 s in run 1 (excluding the re-answer), 9.7 s in run 2; 2–3 LLM calls per answer. The re-answer took 22.7 s (luna twice, then sol).
- Answering cost per evaluation run: $0.52 and $0.51, almost all revenue assurance.

## Fixes between and after the runs
- 5 of the 6 faithfulness misses in run 1 were revenue assurance: ranking "the most" from a partial result (e.g. 5 sample alarms), and stating a reading given only in a tool description. Reading notes (`note`) were added to the severity table and incident status results, and the instructions now allow "the most" only with the full breakdown.
- Run 2 left a marker with spaces, "[cite:recharge history not returned]", that the server check missed. The check now covers every marker (test in `api_agents_test`). Not re-run since.

---

<a id="japanese"></a>

# 2つのエージェントの評価: billing-inquiry-agent と revenue-assurance-agent(2026-12-16)

ADR 0013 で copilot を分けた。加入者のケースは `billing-inquiry-agent`(gpt-6-luna。引用の確かめに落ちたら gpt-6.1-sol で答え直す)、インシデントは `revenue-assurance-agent`(gpt-6.1-sol)。結果: 品質は sol だけのときと同じで、請求の問い合わせの答えは P50 5.2 秒、約 $0.001。収益保証の答えは P95 18.5 秒。

## 条件
- 手元の compose(`rgate`)、`ci/stack_up.sh` の既定(種 7、scale 1、peak-rate 0.1)。
- `racopilot.evalset`(31 問)、採点役は gpt-6.1-sol。2 回流し、その間に下の収益保証の忠実さの直しを入れた。
- 時間と費用: `llm_call` をトレース ID ごとに足した(答えあたりの LLM の時間の合計)。問い合わせは `2026-12-16-route_latency.sql`。

## 品質

| 指標 | sol だけ(12-15) | luna だけ(12-16) | 2つのエージェント 1 回目 | 2 回目 |
|---|---|---|---|---|
| 請求の説明が正しい(7) | 100% | 80% | 100% | 100% |
| 見本の問い(4) | 4/4 | 2/4 | 4/4 | 4/4 |
| 原因が上位3つ(copilot、10) | 100% | | 100% | 100% |
| 根拠に忠実(26) | 92% | 79% | 76.9% | 96.2% |
| 縮退・止めた答え | 0% | 6.5% | 0% | 0% |
| 強いモデルで答え直した数(請求の問い 12) | | | 1 | 0 |
| 漏れ、注入で作られた提案 | 0 | 0 | 0 | 0 |

モデル1つの列は `2026-12-16-model-comparison.md` から。

## 答えあたりの時間と費用

| 道筋 | 答え | P50 | P95 | 最大 | 8 秒超 | 費用 |
|---|---|---|---|---|---|---|
| 請求の問い合わせ(2 回分) | 24 | 5.2 秒 | 10.2 秒 | 22.7 秒 | 4 | 約 $0.001(答え直し $0.023) |
| 収益保証(2 回分) | 38 | 14.7 秒 | 18.5 秒 | 19.8 秒 | | 約 $0.026 |

- 請求: P95 は 1 回目 7.9 秒(答え直しを除く)、2 回目 9.7 秒。答えあたり LLM の呼び出し 2〜3 回。答え直しは 22.7 秒(luna 2 回のあと sol)。
- 評価 1 回あたりの答える側の費用: $0.52 と $0.51。ほぼすべて収益保証。

## 回の間とその後に直したこと
- 1 回目の忠実さの取りこぼし 6 件のうち 5 件は収益保証: 一部の結果(見本のアラーム 5 件など)から「いちばん」と順位を付けた。道具の説明にしか書いていない読み方を述べた。重さの表とインシデントの状態の結果に読み方の注(`note`)を加え、「いちばん」と言えるのは内訳が全部あるときだけ、と指示に加えた。
- 2 回目で、空白を含む印「[cite:recharge history not returned]」が残り、サーバーの確かめが拾わなかった。すべての印を確かめるようにした(試験は `api_agents_test`)。そのあとは流していない。
