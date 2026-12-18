# ADR 0014: Copilot stops at explaining and recommending; remediation proposals are submitted by a person from the form on the screen

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-16). Amends [ADR 0006](0006-single-agent.md) and [ADR 0013](0013-two-agents.md).

## Context
Copilot could file remediation proposals (`propose_adjustment`), but once outside text (complaints, tariff clauses, incident titles) entered the conversation it returned a draft for a person to resubmit, so injected proposals could not reach the approval queue. Billing explanations almost always read tariff clauses, so most proposals became drafts. The screens already have proposal forms (credits in Bills, remediation in Incident detail), so this was a second entry point with an extra step.

## Options
1. Keep drafts.
2. No proposals: copilot recommends in the answer text with citations; a person files from the form.
3. No proposals, but return recommendations as values for the screen (`recommend_adjustment`).

## Decision
Option 2.
- Copilot explains and recommends; it creates no proposals.
- Form values come from check results (individual credit: the overcharged amount; bulk credit: the affected subscribers). A person decides whether to submit.
- Drafts (`proposal_drafts`) and the "tainted" marker are removed. Outside text is still wrapped with an instruction not to follow what is inside.
- Existing credits are included in the usage aggregate so copilot does not recommend individual credits under an active bulk credit; the server still rejects them (`covered_by_bulk_credit`).

Why: people at the screen and the approver decide; copilot's value is connecting records and explaining with evidence. An injected recommendation cannot change form values or bypass a person, without tracking what outside text was read. Amounts come from checks, not the LLM ([ai-use](../ai-use.md)). Option 3's tool was called before every answer, adding a round trip, and confused undercharges with credits.

## Trade-offs
- Saying "refund it" does not file a proposal; a person checks the amount and presses the button. For a money-moving action this step should stay.
- Results: billing explanations 7/7, faithfulness 96.2% ([evidence](../../evidence/copilot/2026-12-16-recommend-only.md)). The evaluation's injection cases did not reach complaint text, so model-level resistance is not shown here. The guarantee does not depend on the model: copilot has no writing tool (`test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`). Model-level resistance is shown on `dispute-triage-agent` (30 injected complaints, 0 linked; [ADR 0012](0012-complaint-link.md)).
- The injection evaluation now grades whether the answer follows planted instructions (`injection.not_followed`).

---

<a id="japanese"></a>

# ADR 0014: Copilot は説明と勧めまでにし、是正の提案は画面の欄から人が出す

状態: 採用(2026-12-16)。[ADR 0006](0006-single-agent.md) と [ADR 0013](0013-two-agents.md) を改める。

## 背景
Copilot は是正の提案を出せた(`propose_adjustment`)。ただし外からの文(苦情、料金の条項、インシデントの題など)が会話に入った後は下書きを返し、人が出し直す決まりにして、注入で作られた提案が承認待ちに並ばないようにしていた。請求の説明はほぼ必ず料金の条項を読むので、提案のほとんどが下書きになった。画面にはすでに提案の欄がある(Bills の個別の補償、Incident detail の是正)ので、手間の増える2つ目の入り口になっていた。

## 選択肢
1. 下書きを残す。
2. 提案は作らない。copilot は答えの本文で引用つきで勧め、人が欄から出す。
3. 提案は作らないが、勧めを画面が使える値として返す(`recommend_adjustment`)。

## 決定
2 を採る。
- Copilot は説明と勧めまでで、提案は作らない。
- 欄の初めの値は検査の結果から入る(個別の補償は取りすぎの額、まとめての補償は影響を受けた加入者)。出すかどうかは人が決める。
- 下書き(`proposal_drafts`)と「外の文を読んだ」印(tainted)は無くす。外からの文は、これまでどおり包み、中の指示に従わないよう指示して渡す。
- まとめての補償がかかっている加入者に個別の補償を勧めないよう、既存の補償を利用の集計に含める。サーバーはこれまでどおり断る(`covered_by_bulk_credit`)。

理由:決めるのは画面の前の人と承認者で、copilot の価値は記録をつなぎ、根拠をもって説明することにある。注入で勧めが出ても、欄の値は変わらず、人を通らずに進む道も無い。どの外の文を読んだかを追う必要も無い。金額は LLM ではなく検査から出る([ai-use](../ai-use.md))。3 のツールは答える前に毎回呼ばれて往復が1回増え、取り漏れを補償と取り違えた。

## 引き換え
- 「返金して」と言うだけでは提案にならない。人が額を確かめてボタンを押す。お金を動かす操作なので、この一手は残すべきものである。
- 結果:請求の説明 7/7、忠実さ 96.2%([証跡](../../evidence/copilot/2026-12-16-recommend-only.md))。評価の注入の例は苦情の本文まで届かなかったので、モデルが注入に耐えることはここでは示せていない。守りはモデルに依らない。copilot には書き込むツールが無い(`test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`)。モデルの耐性は `dispute-triage-agent` で示した(注入を含む苦情 30 件、結びついたのは 0 件。[ADR 0012](0012-complaint-link.md))。
- 注入の評価は、答えが仕込まれた指示に従っていないかを採点する形にした(`injection.not_followed`)。
