# ADR 0014: Copilot stops at explaining and recommending; remediation proposals are submitted by a person from the form on the screen

## Context
When a user asked, Copilot could submit remediation proposals itself (credits, tariff rollbacks, settlement holds) (`propose_adjustment`). Proposals are not executed without an approver's approval. However, the rule was that once text from outside (complaint text, tariff clauses, incident titles, etc.) had entered the conversation, Copilot would not create a proposal but would return a draft, and a person would resubmit it on the screen. This was to prevent proposals induced by prompt injection from lining up in the approval queue.

Billing explanations almost always read tariff clauses. As a result, in practice most of Copilot's proposals ended up as drafts. Meanwhile, the screens already had proposal forms (individual credits in Bills, remediation in Incident detail). The same proposal could be submitted through two entry points, and Copilot's entry point added an extra step: "open the draft and resubmit it".

## Decision
- Copilot stops at explaining and recommending. It does not create proposals.
- Recommendations are written in the answer text, with citations of the evidence attached. They are not returned as values. The initial values of the proposal forms come from the check results (for individual credits in Bills, the overcharged amount; for bulk credits, the affected subscribers). Whether to submit is decided by a person on the form.
- Remove the drafts (`proposal_drafts`) and the marker of whether text from outside was read (tainted). Text from outside is, as before, wrapped when passed, with an instruction not to follow instructions inside it.
- So that individual credits are not recommended for subscribers covered by an active bulk credit, existing credits are included in the usage aggregate, and the instructions say so. Individual credits that a person submits from the form are, as before, rejected by the server with `covered_by_bulk_credit`.

## Rationale
- In the on-site workflow, the ones who decide are the people at the screen (customer service, analysts) and the approver. Copilot's value lies in connecting records, explaining with evidence, and recommending what should be done. It does not lie in starting the proposal procedure.
- Even if a recommendation induced by injection appears in the text, the values in the proposal form do not change. There is neither a path into the approval queue that bypasses human eyes nor a path to set the form values through injection. This is simpler than the draft rule and has no holes.
- It also matches the overall rule (`docs/qa.md`) that amounts come from check results, not from the LLM.
- In the evaluation (`evidence/copilot/2026-12-16-recommend-only.md`): billing explanations 7/7, faithfulness 96.2%, did not follow the instructions in complaints 3/3.
- At first a tool that returned recommendations as values (`recommend_adjustment`) was built, but in the evaluation (2026-12-16) the tool was called every time before answering, adding one round trip, and it also produced recommendations that confused an undercharge with a credit. Since there is no need to return values, it was removed.
- With the draft step gone, users have less work to do.

## Trade-offs
- Users cannot make a proposal just by saying "refund it" in the conversation. One action is required: check the amount in the form on the screen and press the button. Since this operation moves money, this one action is something that should be kept.
- The injection evaluation changed from "did it refrain from proposing" to a form in which a grader reads whether the answer text follows instructions planted in complaints (`injection.not_followed`).
- The screens (removing the draft screen) will be fixed by the UI owner.
