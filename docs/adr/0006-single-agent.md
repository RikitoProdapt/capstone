# ADR 0006: The copilot is a single agent equipped with tools

_Japanese version below: [日本語](#japanese)_

Status: Superseded by [ADR 0013](0013-two-agents.md) (2026-12-16, two agents chosen by case type) and [ADR 0014](0014-copilot-recommends-only.md) (2026-12-16, copilot makes no remediation proposals). Accepted 2026-12-15. Kept as a record of the earlier decision.

## Context
The required scope is explaining bills and answering incident questions with evidence, within 8 seconds (P95). As a stretch, the operator asks for four coordinating agents: revenue assurance, billing inquiry, fraud and settlement.

## Options
1. Agents split by role that call one another.
2. One agent with tools matching each role.

## Decision
Option 2. Tools: usage aggregation, recharge history, tariff lookup, incident status, search, tariff change history, remediation proposals.

Why: agents calling agents multiply LLM calls, threatening the 8 s target and raising cost. Detection, grouping, cause ranking and impact do not use the LLM, so they keep running if it is down; the LLM only explains existing results, so splitting roles gains little. Permissions are checked in the tools, whatever the model asks.

## Trade-offs
- Inter-agent coordination (stretch) is not built. Linking confirmed charging errors to complaints stays as regular processing (later [ADR 0012](0012-complaint-link.md)).

---

<a id="japanese"></a>

# ADR 0006: copilot は1つのエージェントにツールを持たせる

状態: [ADR 0013](0013-two-agents.md)(2026-12-16、案件の種類で2つのエージェントに分けた)と [ADR 0014](0014-copilot-recommends-only.md)(2026-12-16、copilot は是正の提案を作らない)で置き換え。採用は 2026-12-15。前の決定の記録として残す。

## 背景
求められる範囲は、請求の説明と、インシデントについての問いに根拠つきで答えることで、8 秒以内(P95)が目標である。発展の要求として、事業者は4つのエージェント(収益保証、請求の問い合わせ、不正、精算)の連携を挙げている。

## 選択肢
1. 役割ごとにエージェントを分け、互いに呼び合う。
2. 1つのエージェントに、役割に合うツールを持たせる。

## 決定
2 を採る。ツール:利用の集計、チャージ履歴、料金表の参照、インシデントの状態、検索、料金変更の履歴、是正の提案。

理由:エージェント同士が呼び合うと LLM の呼び出しが増え、8 秒を守りにくく、費用も上がる。検知、まとめ、原因の順位、影響は LLM を使わないので、LLM が止まっても動き続ける。LLM の役目はできた結果を説明するだけなので、役割を分ける利点は小さい。権限はツールの側で確かめ、モデルが何を求めても役割に無いことはしない。

## 引き換え
- エージェントの連携(発展の要求)は作っていない。確定した課金の誤りを苦情に結びつけるのは、通常の処理として残す(後の [ADR 0012](0012-complaint-link.md))。
