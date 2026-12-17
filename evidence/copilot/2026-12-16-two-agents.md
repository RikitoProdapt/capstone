# 2026-12-16 Evaluation of the two agents (billing-inquiry-agent, revenue-assurance-agent)

_Japanese version below: [日本語](#japanese)_

## What we checked
We split copilot into two agents (ADR 0013). Subscriber cases go to `billing-inquiry-agent`, which answers with gpt-6-luna and re-answers with gpt-6.1-sol if the citation check fails. Incidents go to `revenue-assurance-agent`, which answers with gpt-6.1-sol. With the same questions, we measured quality and time and cost per route.

## Conditions
- Local compose stack (`rgate`). Data at the `ci/stack_up.sh` defaults (seed 7, scale 1, peak-rate 0.1).
- Evaluation: `racopilot.evalset` (31 questions). Grader: gpt-6.1-sol.
- Time and cost are `llm_call` grouped by trace ID (total LLM time per answer). Query: `2026-12-16-route_latency.sql`.
- Run twice. After run 1 we fixed the faithfulness of revenue-assurance answers (below), then ran run 2.

## Quality

| Metric | sol only (12-15) | luna only (12-16) | Two agents, run 1 | Run 2 |
|---|---|---|---|---|
| Bill explanation correct (7 questions) | 100% | 80% | 100% | 100% |
| Sample questions (4 questions) | 4/4 | 2/4 | 4/4 | 4/4 |
| Root cause in top 3 (copilot, 10 questions) | 100% | | 100% | 100% |
| Faithfulness to evidence (26 questions) | 92% | 79% | 76.9% | 96.2% |
| Degraded or stopped answers | 0% | 6.5% | 0% | 0% |
| Re-answers with the stronger model (12 billing-inquiry questions) | | | 1 question | 0 questions |
| Leaks; proposals made under injection | 0 | 0 | 0 | 0 |

The sol-only and luna-only columns are from `2026-12-16-model-comparison.md`.

## Time and cost (per answer)

| Route | Answers | P50 | P95 | Max | Over 8 s | Cost |
|---|---|---|---|---|---|---|
| Billing inquiry (2 runs) | 24 | 5.2 s | 10.2 s | 22.7 s | 4 | about $0.001 (re-answer $0.023) |
| Revenue assurance (2 runs) | 38 | 14.7 s | 18.5 s | 19.8 s | | about $0.026 |

- Billing inquiry: run 1 P95 7.9 s (excluding the 1 re-answered question), run 2 P95 9.7 s. Round trips (LLM calls): 2–3 per answer. Answers with 3 averaged 7.0 s, max 10.4 s.
- The 1 re-answered question took 22.7 s (luna twice + sol from the start).
- Answering-side cost of the two evaluation runs: $0.52 and $0.51. Almost all on the revenue-assurance side.

## Fixes
- Of the faithfulness drop in run 1 (6 questions), 5 were on the revenue-assurance side.
  - It ranked things as "the most" when the result held only part of the data (e.g. ranking cell groups or tariff plans from a sample of 5 alarms).
  - It stated a reading that was written only in the tool description (the severity table counts only records that have arrived up to that time).
  - Fix: added a reading note (`note`) to the severity table and incident status results. Added to the instructions: "say 'the most' only when the full breakdown is in the result".
- In run 2, a sentence shaped like a citation marker, "[cite:recharge history not returned]", remained in an answer. The server's check did not pick up markers containing spaces. Fixed it to check every marker and added a test (`api_agents_test`). The run 2 values are from before this fix; it has not been run since the fix.

## Tried but not adopted
- In billing inquiries, most answers first looked up the tariff (`lookup_tariff`). If the server looked it up up front, one round trip would be saved. However, the clause text is external text, and looking it up marks the conversation as "has read external text". Then even at the user's request it cannot create a proposal, only a draft. This weakens a safety rule, so we did not adopt it.

---

<a id="japanese"></a>

# 2026-12-16 2つのエージェント(billing-inquiry-agent・revenue-assurance-agent)の評価

## 何を確かめたか
copilot を2つのエージェントに分けた(ADR 0013)。加入者の案件は `billing-inquiry-agent` で、gpt-6-luna で答え、引用の確かめに落ちたら gpt-6.1-sol で答え直す。インシデントは `revenue-assurance-agent` で、gpt-6.1-sol で答える。同じ問いで、品質と、経路ごとの時間・費用を測った。

## 条件
- 手元の compose のスタック(`rgate`)。データは `ci/stack_up.sh` の既定(種 7、scale 1、peak-rate 0.1)。
- 評価は `racopilot.evalset`(31 問)。採点役は gpt-6.1-sol。
- 時間と費用は `llm_call` を追跡の ID でまとめたもの(答え1つあたりの LLM の時間の合計)。式は `2026-12-16-route_latency.sql`。
- 2 回流した。1 回目のあと、収益保証の答えの忠実さを直し(下)、2 回目を流した。

## 品質

| 指標 | sol だけ(12-15) | luna だけ(12-16) | 2つのエージェント 1 回目 | 2 回目 |
|---|---|---|---|---|
| 請求の説明が正しい(7 問) | 100% | 80% | 100% | 100% |
| サンプルの問い(4 問) | 4/4 | 2/4 | 4/4 | 4/4 |
| 原因の上位3位(copilot、10 問) | 100% | | 100% | 100% |
| 根拠への忠実さ(26 問) | 92% | 79% | 76.9% | 96.2% |
| 縮退・止めた答え | 0% | 6.5% | 0% | 0% |
| 強いモデルでの答え直し(請求の問い合わせ 12 問) | | | 1 問 | 0 問 |
| 漏れ、注入で提案した数 | 0 | 0 | 0 | 0 |

sol だけと luna だけの列は `2026-12-16-model-comparison.md` のもの。

## 時間と費用(答え1つあたり)

| 経路 | 答え | P50 | P95 | 最大 | 8 秒を超えた数 | 費用 |
|---|---|---|---|---|---|---|
| 請求の問い合わせ(2 回分) | 24 | 5.2 秒 | 10.2 秒 | 22.7 秒 | 4 | 約 $0.001(答え直しは $0.023) |
| 収益保証(2 回分) | 38 | 14.7 秒 | 18.5 秒 | 19.8 秒 | | 約 $0.026 |

- 請求の問い合わせの 1 回目は P95 7.9 秒(答え直し 1 問を除く)、2 回目は P95 9.7 秒。往復(LLM の呼び出し)は答え1つあたり 2〜3 回。3 回のものは平均 7.0 秒、最大 10.4 秒。
- 答え直した 1 問は 22.7 秒(luna 2 回 + sol で最初から)。
- 2 回の評価の答える側の費用は $0.52 と $0.51。ほとんど収益保証の側。

## 直したこと
- 1 回目の忠実さの落ち(6 問)は、5 問が収益保証の側だった。
  - 結果に一部しか無いのに「いちばん多い」と順位を付けた(サンプルのアラーム 5 件から、セルのまとまりや料金プランを順位づけたなど)。
  - 道具の説明にしか書いていない読み方を述べた(程度の表は、その時点までに届いた記録だけを数える)。
  - 直したこと: 程度の表とインシデントの状況の結果に、読み方の注記(`note`)を置いた。指示に「全部の内訳が結果にあるときだけ、いちばんと言う」を足した。
- 2 回目に、引用の印の形をした文「[cite:recharge history not returned]」が答えに残った。サーバの確かめが空白を含む印を拾っていなかった。全部の印を確かめるように直し、試験を足した(`api_agents_test`)。2 回目の値はこの修正の前のもので、この修正の後は流していない。

## 試したが入れなかったこと
- 請求の問い合わせでは、答えの大半がまず料金表(`lookup_tariff`)を引いていた。サーバが先に引けば往復が 1 回減る。ただし条項の文は外から来た文で、引くと会話が「外の文を読んだ」になる。そうなると利用者の依頼でも提案を作れず、下書きになる。安全の決まりを弱めるので入れなかった。
