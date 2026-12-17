# Comparing copilot models: gpt-6.1-sol, gpt-6.1-terra, gpt-6-luna (2026-12-16)

_Japanese version below: [日本語](#japanese)_

A dated record. The same evaluation (`racopilot.evalset`, 31 questions) was run, changing only the copilot model. The grader was gpt-6.1-sol in every run.
Environment: Docker Compose in the development container (default volume of `ci/stack_up.sh`). The sol numbers are from `evidence/eval/2026-12-15.md`.

| | gpt-6.1-sol (default) | gpt-6.1-terra | gpt-6-luna |
|---|---|---|---|
| LLM time per answer P50 / P95 | 10.1 / 20.2 s | 6.6 / 18.9 s | 2.5 / 8.4 s |
| Per call P50 / P95 | 6.4 / 15.8 s | 3.9 / 14.4 s | 1.7 / 4.6 s |
| Cost per call | about $0.0056 | about $0.0043 | about $0.0004 |
| Root cause in top 3 | 100% (10) | 100% (10) | 100% (10) |
| Relayed the system's estimate | 100% (5) | 100% (5) | 100% (5) |
| Bill explanation correct | 100% (7) | 100% (7) | 80% (only 5 could be graded) |
| Sample questions in the brief | 4 / 4 | 3 / 4 | 2 / 4 |
| Citations faithful to evidence | 92% | 100% | 79% |
| Degraded answers | 0% | 0% | 6.5% (2 of 31) |

- luna's 2 degraded answers were bill explanations for duplicate charges: they broke the citation rules, were discarded, and fell back to a records-only answer.
- The sample questions luna missed were answers that held back too much on the root-cause judgement (it only called the mediation loss an "unconfirmed problem", and withheld a judgement on C-118 abuse).
- Against the answer-time target (P95 8 s), luna nearly meets it (8.4 s); sol and terra do not. terra is close to sol in quality, but its speed is almost
  the same (P95 18.9 s) and its cost is only about 20% lower. Only luna gets close to 8 s.

The model can be changed in configuration (`COPILOT_MODEL`) (ADR 0010). Which one to use is decided by trading quality against speed and cost. The choice made after this comparison is ADR 0013 (fast model for subscriber cases with a strong-model retry, strong model for incidents; `evidence/copilot/2026-12-16-two-agents.md`).

---

<a id="japanese"></a>

# copilot のモデルの比べ: gpt-6.1-sol、gpt-6.1-terra、gpt-6-luna(2026-12-16)

日付つきの記録。同じ評価(`racopilot.evalset`、31 問)を、copilot のモデルだけを替えて流した。採点役はどちらも gpt-6.1-sol。
環境は開発用のコンテナの Docker Compose(`ci/stack_up.sh` の既定の量)。sol の数字は `evidence/eval/2026-12-15.md`。

| | gpt-6.1-sol(既定) | gpt-6.1-terra | gpt-6-luna |
|---|---|---|---|
| 答え1つの LLM の時間 P50 / P95 | 10.1 / 20.2 秒 | 6.6 / 18.9 秒 | 2.5 / 8.4 秒 |
| 呼び出し1回の P50 / P95 | 6.4 / 15.8 秒 | 3.9 / 14.4 秒 | 1.7 / 4.6 秒 |
| 呼び出し1回の費用 | 約 $0.0056 | 約 $0.0043 | 約 $0.0004 |
| 原因が上位3位 | 100%(10) | 100%(10) | 100%(10) |
| システムの見積もりを伝えた | 100%(5) | 100%(5) | 100%(5) |
| 請求の説明が正しい | 100%(7) | 100%(7) | 80%(採点できたのは 5) |
| 課題文のサンプル問い | 4 / 4 | 3 / 4 | 2 / 4 |
| 引用が根拠に忠実 | 92% | 100% | 79% |
| 縮退した答え | 0% | 0% | 6.5%(31 問中 2 問) |

- luna の縮退の2問は、二重課金の請求の説明で、引用の決まりを守れずに答えを捨てられ、記録だけの答えになったもの。
- luna が外したサンプル問いは、原因の判断を控えすぎた答え(仲介の欠落を「未確定の問題」とだけ言う、C-118 の悪用の判断を保留)。
- 答えの時間の目標(P95 8 秒)に、luna はほぼ届き(8.4 秒)、sol と terra は届かない。terra は品質が sol に近いが、速さはほぼ
  変わらず(P95 18.9 秒)、費用も 2 割ほどしか下がらない。8 秒に近づけるのは luna だけ。

モデルは設定(`COPILOT_MODEL`)で替えられる(ADR 0010)。どちらにするかは、品質と速さ・費用の引き換えで決める。この比べの後の選択は ADR 0013(加入者の案件は速いモデルで、だめなら強いモデルで答え直す。インシデントは強いモデル。`evidence/copilot/2026-12-16-two-agents.md`)。
