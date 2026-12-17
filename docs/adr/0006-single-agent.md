# ADR 0006: The copilot is a single agent equipped with tools

_Japanese version below: [日本語](#japanese)_

## Context
As a stretch requirement, the problem statement lists coordination among four agents: revenue assurance, billing inquiry, fraud, and settlement. The required scope is explaining bills and answering questions about incidents with evidence. The response-time target is within 8 seconds (P95).

## Options
1. Split agents by role and have them call one another.
2. Give a single agent tools that match each role.

## Decision
We adopt option 2. The tools are: usage aggregation, recharge history, tariff lookup, incident status, search, tariff change history, and remediation proposals.

## Rationale
- Agents calling one another increases the number of LLM calls. That makes it harder to stay within 8 seconds, and it also raises costs.
- Detection, grouping, root-cause ranking, and impact calculation do not use the LLM, because they must keep running even if the LLM is down. The LLM's job is limited to explaining results that have already been produced to people. Within this scope, there is little benefit in splitting roles.
- Permissions are checked on the tool side. Whatever the model asks for, anything the caller's role does not permit is not executed.

## Trade-offs
- The stretch requirement of "inter-agent coordination" has not been built. Automatically linking confirmed charging errors to the relevant complaints remains in the design as regular processing, not as an agent.

(2026-12-16) In ADR 0012, linking to complaints was changed so that candidates are produced by a deterministic process and dispute-triage-agent judges whether they match.
(2026-12-16) In ADR 0013, we split this into two agents by case type (billing inquiry and revenue assurance) and also gave them separate models.

---

<a id="japanese"></a>

# ADR 0006: copilot は1つのエージェントにツールを持たせる

## 背景
課題文は発展要件として、収益保証・請求の問い合わせ・不正・精算の4つのエージェントの連携を挙げている。必須の範囲は、請求の説明と、インシデントについての問いに根拠つきで答えることである。応答は 8 秒以内(P95)が目標である。

## 選択肢
1. 役割ごとにエージェントを分け、互いに呼び出す。
2. 1つのエージェントに、役割に応じたツールを持たせる。

## 決定
2 を採る。ツールは、利用の集計、チャージの履歴、料金表の参照、インシデントの状況、検索、料金の変更履歴、是正の提案である。

## 理由
- エージェント同士の呼び出しは、LLM の呼び出し回数を増やす。8 秒に収めにくくなり、費用も増える。
- 検知、まとめ、原因の順位づけ、影響の算出は LLM を使わない。LLM が止まっても動き続ける必要があるからである。LLM の仕事は、既に出ている結果を人に説明することに限られる。この範囲なら、役割を分ける利点が小さい。
- 権限はツールの側で確かめる。モデルが何を頼んでも、呼び出した人の役割で許されないことは実行されない。

## 引き換え
- 発展要件の「エージェント間の連携」は作っていない。確定した料金の誤りを、該当する苦情に自動で結び付ける処理は、エージェントではなく通常の処理として設計に残す。

(2026-12-16)苦情への連絡は ADR 0012 で、候補を決まった処理で出し、合うかをdispute-triage-agentが判定する形に変えた。
(2026-12-16)ADR 0013 で、案件の種類ごとに2つのエージェント(請求の問い合わせ・収益保証)に分け、モデルも分けた。
