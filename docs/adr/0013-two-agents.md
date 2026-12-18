# ADR 0013: Split copilot into two agents and choose the model by case type

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-16). Supersedes [ADR 0006](0006-single-agent.md). Amended by [ADR 0014](0014-copilot-recommends-only.md) (copilot makes no proposals).

## Context
One agent on gpt-6.1-sol missed the 8 s target (LLM time P95 20.2 s on 31 questions); gpt-6-luna reached P95 8.4 s at about 1/16 the cost but lost quality (80% of billing explanations correct) ([evidence](../../evidence/copilot/2026-12-16-model-comparison.md)). Subscriber cases are high-volume, fixed in shape, with a customer waiting; incidents are low-volume and need deep, varied investigation. As a stretch, the operator asks for four coordinating agents (revenue assurance, billing inquiry, fraud, settlement).

## Options
1. Keep one agent and one model.
2. An LLM router picks the agent per question.
3. The screen's entry point (case type) picks the agent.

## Decision
Option 3, two agents.
- `billing_inquiry` (subscriber cases): instructions narrowed to billing, credits and complaints; `INQUIRY_TOOLS` in `copilot/agents.py`; `INQUIRY_AGENT_MODEL` (default gpt-6-luna). After two failed citation checks it re-answers with `RA_AGENT_MODEL`.
- `revenue_assurance` (incidents): all tools (`RA_TOOLS`), `RA_AGENT_MODEL` (default gpt-6.1-sol).
- They connect through defined events: root-cause confirmation updates complaints ([ADR 0012](0012-complaint-link.md)).
- Targets: P95 8 s for billing inquiry; P95 30 s for revenue assurance, where correctness outranks speed.
- Fraud and settlement are not separate agents, as they have no separate entry point: fraud notes are read in revenue assurance by permitted roles; settlement holds are recommended there and filed by a person.

Why: routing adds an LLM call and can misroute; the entry point already fixes scope. Narrowed instructions and tools restored quality on the light model (billing explanations 7/7, sample questions 4/4, no degraded answers, faithfulness 96.2%) ([evidence](../../evidence/copilot/2026-12-16-two-agents.md)). Cost is about $0.001 per billing answer and $0.026 per revenue assurance answer. Permissions stay in the tools, so splitting changes nothing visible.

## Trade-offs
- Billing inquiry P95 is 6.6 s (all 12 questions under 8 s), on a small sample after tariff figures were added to the usage aggregate and proposals removed; before that it was 10.2 s on 24 questions ([evidence](../../evidence/copilot/2026-12-16-recommend-only.md)). Answers needing 3 LLM round trips are slow.
- A re-answer takes about 22.7 s (1 of 12 questions); above a 5% re-answer rate, P95 exceeds 8 s on that alone.
- Two instruction sets to maintain; common parts are in `_COMMON` in `copilot/agents.py`.

---

<a id="japanese"></a>

# ADR 0013: copilot を2つのエージェントに分け、案件の種類でモデルを変える

状態: 採用(2026-12-16)。[ADR 0006](0006-single-agent.md) を置き換える。[ADR 0014](0014-copilot-recommends-only.md)(copilot は提案を作らない)で一部を改めた。

## 背景
1つのエージェントを gpt-6.1-sol で動かすと 8 秒の目標に届かなかった(31 問で LLM の時間 P95 20.2 秒)。gpt-6-luna は約 1/16 の費用で P95 8.4 秒だったが、質が落ちた(請求の説明の正答 80%)([証跡](../../evidence/copilot/2026-12-16-model-comparison.md))。加入者の案件は量が多く形が決まっていて、客が待っている。インシデントは量が少なく、深くさまざまな調べ方が要る。発展の要求として、事業者は4つのエージェント(収益保証、請求の問い合わせ、不正、精算)の連携を挙げている。

## 選択肢
1. エージェントもモデルも1つのままにする。
2. LLM の振り分けが、問いごとにエージェントを選ぶ。
3. 画面の入り口(案件の種類)でエージェントを決める。

## 決定
3 を採り、エージェントを2つにする。
- `billing_inquiry`(加入者の案件):指示を請求・補償・苦情に絞る。`copilot/agents.py` の `INQUIRY_TOOLS`。`INQUIRY_AGENT_MODEL`(既定 gpt-6-luna)。引用の確かめに2回落ちたら `RA_AGENT_MODEL` で答え直す。
- `revenue_assurance`(インシデント):すべてのツール(`RA_TOOLS`)、`RA_AGENT_MODEL`(既定 gpt-6.1-sol)。
- 2つは決めた出来事でつながる。原因の確定で苦情を更新する([ADR 0012](0012-complaint-link.md))。
- 目標:請求の問い合わせは P95 8 秒。収益保証は P95 30 秒で、速さより正しさを優先する。
- 不正と精算は、別の入り口が無いので、エージェントに分けない。不正調査のメモは権限のある役割が収益保証の中で読む。精算の保留は収益保証が勧め、人が出す。

理由:振り分けは LLM の呼び出しが1回増え、振り間違いもありうる。範囲は入り口ですでに決まっている。指示とツールを絞ると、軽いモデルでも質が戻った(請求の説明 7/7、例題 4/4、質の落ちた答え 0、根拠への忠実さ 96.2%)([証跡](../../evidence/copilot/2026-12-16-two-agents.md))。費用は請求の問い合わせが1回約 $0.001、収益保証が約 $0.026。権限はツールで確かめるので、分けても見えるものは変わらない。

## 引き換え
- 請求の問い合わせの P95 は 6.6 秒(12 問すべて 8 秒未満)。料金の数字を利用の集計に付け、提案をやめた後の、少ない問いでの値である。その前は 24 問で 10.2 秒だった([証跡](../../evidence/copilot/2026-12-16-recommend-only.md))。LLM との往復が3回要る答えは遅い。
- 答え直しは約 22.7 秒かかる(12 問中 1 問)。答え直しが 5% を超えると、それだけで P95 が 8 秒を超える。
- 指示を2組保守する。共通の部分は `copilot/agents.py` の `_COMMON` にまとめた。
