# ADR 0006: The copilot is a single agent equipped with tools

_Japanese version below: [日本語](#japanese)_

Status: Superseded by ADR 0013 (2026-12-16, two agents chosen by case type) and ADR 0014 (2026-12-16, copilot makes no remediation proposals). Accepted 2026-12-15. Kept as a record of the earlier decision.

## Context
Among the operator's requests, as a stretch requirement, is coordination among four agents: revenue assurance, billing inquiry, fraud, and settlement. The required scope is explaining bills and answering questions about incidents with evidence. The response-time target is within 8 seconds (P95).

## Options
1. Split agents by role and have them call one another.
2. Give a single agent tools that match each role.

## Decision
We adopt option 2. The tools were: usage aggregation, recharge history, tariff lookup, incident status, search, tariff change history, and remediation proposals.

## Rationale
- Agents calling one another increases the number of LLM calls. That makes it harder to stay within 8 seconds, and it also raises costs.
- Detection, grouping, root-cause ranking, and impact calculation do not use the LLM, because they must keep running even if the LLM is down. The LLM's job is limited to explaining results that have already been produced to people. Within this scope, there is little benefit in splitting roles.
- Permissions are checked on the tool side. Whatever the model asks for, anything the caller's role does not permit is not executed.

## Trade-offs
- The stretch requirement of "inter-agent coordination" has not been built. Automatically linking confirmed charging errors to the relevant complaints remains in the design as regular processing, not as an agent.

## Later changes
- (2026-12-16) ADR 0012: linking to complaints was changed so that candidates are produced by a deterministic process and `dispute-triage-agent` judges whether they match.
- (2026-12-16) ADR 0013: split into two agents by case type (billing inquiry and revenue assurance), each with its own model.
- (2026-12-16) ADR 0014: the remediation proposal tool (`propose_adjustment`) was removed. Copilot explains and recommends; a person files proposals from the screen. The current tool lists are `INQUIRY_TOOLS` and `RA_TOOLS` in `services/src/racopilot/copilot/agents.py`.

---

<a id="japanese"></a>

# ADR 0006: copilot は1つのエージェントにツールを持たせる

状態: ADR 0013(2026-12-16、案件の種類で2つのエージェントに分けた)と ADR 0014(2026-12-16、copilot は是正の提案を作らない)で置き換え。採用は 2026-12-15。前の決定の記録として残す。

## 背景
事業者の要望には、発展要件として、収益保証・請求の問い合わせ・不正・精算の4つのエージェントの連携がある。必須の範囲は、請求の説明と、インシデントについての問いに根拠つきで答えることである。応答は 8 秒以内(P95)が目標である。

## 選択肢
1. 役割ごとにエージェントを分け、互いに呼び出す。
2. 1つのエージェントに、役割に応じたツールを持たせる。

## 決定
2 を採る。ツールは、利用の集計、チャージの履歴、料金表の参照、インシデントの状況、検索、料金の変更履歴、是正の提案だった。

## 理由
- エージェント同士の呼び出しは、LLM の呼び出し回数を増やす。8 秒に収めにくくなり、費用も増える。
- 検知、まとめ、原因の順位づけ、影響の算出は LLM を使わない。LLM が止まっても動き続ける必要があるからである。LLM の仕事は、既に出ている結果を人に説明することに限られる。この範囲なら、役割を分ける利点が小さい。
- 権限はツールの側で確かめる。モデルが何を頼んでも、呼び出した人の役割で許されないことは実行されない。

## 引き換え
- 発展要件の「エージェント間の連携」は作っていない。確定した料金の誤りを、該当する苦情に自動で結び付ける処理は、エージェントではなく通常の処理として設計に残す。

## その後の変更
- (2026-12-16)ADR 0012: 苦情への連絡を、候補を決まった処理で出し、合うかを `dispute-triage-agent` が判定する形に変えた。
- (2026-12-16)ADR 0013: 案件の種類ごとに2つのエージェント(請求の問い合わせ・収益保証)に分け、モデルも分けた。
- (2026-12-16)ADR 0014: 是正の提案のツール(`propose_adjustment`)を外した。copilot は説明と勧めまでにし、提案は人が画面から出す。いまのツールの一覧は `services/src/racopilot/copilot/agents.py` の `INQUIRY_TOOLS` と `RA_TOOLS`。
