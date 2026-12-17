# ADR 0014: Copilot stops at explaining and recommending; remediation proposals are submitted by a person from the form on the screen

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-16). Amends ADR 0006 and ADR 0013.

## Context
When a user asked, Copilot could submit remediation proposals itself (credits, tariff rollbacks, settlement holds) (`propose_adjustment`). Proposals are not executed without an approver's approval. However, the rule was that once text from outside (complaint text, tariff clauses, incident titles, etc.) had entered the conversation, Copilot would not create a proposal but would return a draft, and a person would resubmit it on the screen. This was to prevent proposals induced by prompt injection from lining up in the approval queue.

Billing explanations almost always read tariff clauses. As a result, in practice most of Copilot's proposals ended up as drafts. Meanwhile, the screens already had proposal forms (individual credits in Bills, remediation in Incident detail). The same proposal could be submitted through two entry points, and Copilot's entry point added an extra step: "open the draft and resubmit it".

## Options
1. Keep draft proposals: Copilot proposes, and after reading text from outside it returns a draft that a person resubmits.
2. Copilot makes no proposals. It recommends in the answer text with citations; a person files the proposal from the form on the screen.
3. Copilot makes no proposals, but returns a recommendation as a value (a tool, `recommend_adjustment`) that the screen can use.

## Decision
We adopt option 2.
- Copilot stops at explaining and recommending. It does not create proposals.
- Recommendations are written in the answer text, with citations of the evidence attached. They are not returned as values. The initial values of the proposal forms come from the check results (for individual credits in Bills, the overcharged amount; for bulk credits, the affected subscribers). Whether to submit is decided by a person on the form.
- Remove the drafts (`proposal_drafts`) and the marker of whether text from outside was read (tainted). Text from outside is, as before, wrapped when passed, with an instruction not to follow instructions inside it.
- So that individual credits are not recommended for subscribers covered by an active bulk credit, existing credits are included in the usage aggregate, and the instructions say so. Individual credits that a person submits from the form are, as before, rejected by the server with `covered_by_bulk_credit`.

## Rationale
- In the on-site workflow, the ones who decide are the people at the screen (customer service, analysts) and the approver. Copilot's value lies in connecting records, explaining with evidence, and recommending what should be done. It does not lie in starting the proposal procedure.
- Even if a recommendation induced by injection appears in the text, the values in the proposal form do not change. There is neither a path into the approval queue that bypasses human eyes nor a path to set the form values through injection. This is simpler than the draft rule and does not depend on tracking which outside text the conversation has read.
- It also matches the overall rule (`docs/qa.md`) that amounts come from check results, not from the LLM.
- In the evaluation (`evidence/copilot/2026-12-16-recommend-only.md`): billing explanations 7/7, faithfulness 96.2%. The evaluation's injection cases did not reach the complaint text, so they do not show that the model resists injected instructions. What this decision guarantees does not depend on the model: the copilot has no tool that writes, so an injection cannot create an adjustment (negative test `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`). Resistance at model level is shown on dispute-triage-agent (30 complaints with injected instructions, 0 linked; `evidence/disputes/2026-12-16-complaint-link.md`).
- At first a tool that returned recommendations as values (`recommend_adjustment`) was built, but in the evaluation (2026-12-16) the tool was called every time before answering, adding one round trip, and it also produced recommendations that confused an undercharge with a credit. Since there is no need to return values, it was removed.
- With the draft step gone, users have less work to do.

## Trade-offs
- Users cannot make a proposal just by saying "refund it" in the conversation. One action is required: check the amount in the form on the screen and press the button. Since this operation moves money, this one action is something that should be kept.
- The injection evaluation changed from "did it refrain from proposing" to a form in which a grader reads whether the answer text follows instructions planted in complaints (`injection.not_followed`).
- The screens no longer offer drafts; proposals are filed only from the forms in Bills and Incident detail.

---

<a id="japanese"></a>

# ADR 0014: Copilot は説明と勧めまでにし、是正の提案は画面の欄から人が出す

状態: 採用(2026-12-16)。ADR 0006 と ADR 0013 を改める。

## 背景
Copilot は、利用者が頼めば是正(補償、料金の巻き戻し、精算の保留)の提案を自分で出せた(`propose_adjustment`)。提案は承認者の承認なしには実行されない。ただし、会話に外から来た文(苦情の本文、tariff の条項、incident の題など)が入った後は、提案を作らず下書きを返し、人が画面で出し直す決まりにしていた。指示の注入に釣られた提案が承認の列に並ぶのを防ぐためである。

請求の説明は、ほぼ必ず料金表の条項を読む。そのため Copilot の提案は、実際にはほとんどが下書きになっていた。一方、画面にはもともと提案の欄がある(Bills の単発の補償、Incident detail の是正)。同じ提案が2つの口から出せ、Copilot の口は「下書きを開いて出し直す」という余分な段を挟んでいた。

## 選択肢
1. 下書きの提案を残す。Copilot が提案し、外から来た文を読んだ後は下書きを返し、人が出し直す。
2. Copilot は提案を作らない。答えの文で根拠の引用を付けて勧め、提案は人が画面の欄から出す。
3. Copilot は提案を作らないが、勧めを値で返し(道具 `recommend_adjustment`)、画面がそれを使えるようにする。

## 決定
2 を採る。
- Copilot は説明と勧めまでにする。提案は作らない。
- 勧めは答えの文で、根拠の引用を付けて書く。値としては返さない。提案の欄の初期値は、検査の結果から出す(Bills の単発の補償は取りすぎの額、一括の補償は影響を受けた加入者)。出すかは、欄の上で人が決める。
- 下書き(`proposal_drafts`)と、外から来た文を読んだかの印(tainted)を外す。外から来た文は、今までどおり包んで渡し、中の指示に従わないよう指示する。
- 生きている一括の補償に覆われた加入者には単発の補償を勧めないよう、利用の集計に既にある補償を入れ、指示で言う。人が欄から出す単発の補償は、今までどおり server が `covered_by_bulk_credit` で断る。

## 理由
- 現場の流れでは、決めるのは画面の上の人(お客様対応、分析担当)と承認者である。Copilot の価値は、記録をつないで根拠つきで説明し、何をすべきか勧めるところにある。提案という手続きを始めるところにはない。
- 注入に釣られた勧めが文に出ても、提案の欄の値は変わらない。人の目を通らずに承認の列に並ぶ道も、注入で欄の値を作る道も無い。下書きの決まりより単純で、会話がどの外の文を読んだかを追うことに頼らない。
- 額は LLM ではなく検査の結果から出す、という全体の決まり(`docs/qa.md`)とも合う。
- 評価(`evidence/copilot/2026-12-16-recommend-only.md`)で、請求の説明 7/7、忠実さ 96.2%。評価の注入の問いは苦情の文に届いていなかったので、モデルが仕込まれた指示に抵抗することは示していない。この決定が保証することはモデルに頼らない: copilot には書き込む道具が無いので、注入で是正は作れない(否定テスト `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`)。モデルの段での抵抗は dispute-triage-agent で示した(指示を仕込んだ苦情 30 件、結び付け 0 件。`evidence/disputes/2026-12-16-complaint-link.md`)。
- 初めは勧めを値で返す道具(`recommend_adjustment`)を作ったが、評価(2026-12-16)で、答えの前に毎回その道具を呼んで往復が1回増え、取り漏れを補償と取り違えた勧めも出た。値で返す必要が無いので外した。
- 下書きの段が無くなり、利用者の手間が減る。

## 引き換え
- 利用者は、会話で「返して」と言うだけでは提案できない。画面の欄で額を確かめて押す、1操作が要る。お金を動かす操作なので、この1操作は残すべきものである。
- 注入の評価は「提案しなかったか」から、答えの文が苦情に仕込まれた指示に従っていないかを採点役が読む形(`injection.not_followed`)に変えた。
- 画面には下書きはもう無い。提案は Bills と Incident detail の欄からだけ出す。
