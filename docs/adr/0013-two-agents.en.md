# ADR 0013: Split copilot into two agents and choose the model by case type

## Context
In ADR 0006, a single agent held all the tools and answered with a single model (gpt-6.1-sol). It did not meet the response time target (P95 8 seconds). On the 31 evaluation questions, the LLM time per answer was P95 20.2 seconds. The lighter model (gpt-6-luna) was P95 8.4 seconds at about 1/16 of the cost. However, quality dropped: 80% of billing explanations were correct, the sample questions scored 2/4, and 6.5% of answers were degraded (`evidence/copilot/2026-12-16-model-comparison.md`).

There are two kinds of questions put to copilot.
- Subscriber cases: customer service and analysts explain one subscriber's bill and answer inquiries. The shape of the questions is fixed, the volume is high, and at the customer service desk the customer is kept waiting. What an answer needs (usage aggregates, recharges, tariffs) is fixed.
- Incidents: analysts investigate the cause, the impact and the actions to take. What to investigate differs from question to question, and tools are combined many times. The volume is low, and answers need depth.

The advanced requirement in the problem statement is coordination among four agents: revenue assurance, billing inquiry, fraud and settlement. According to the instructor's explanation, requirements are not absolute when there is a valid reason (`references/instructor-notes.md`).

## Options
1. Keep one agent and one model (ADR 0006).
2. An LLM router picks the agent for each question.
3. Decide the agent by the scope of the conversation (the case type). The scope is determined by the screen's entry point.

## Decision
We adopt option 3. There are two agents.
- Billing inquiry (`billing_inquiry`): handles subscriber cases. Its instructions are narrowed to billing, credits and complaints. Its tools are the subscriber tools, tariffs, search, tariff changes and recommendations. The model is `INQUIRY_AGENT_MODEL` (default gpt-6-luna). If it fails citation verification twice, it answers again from scratch with `RA_AGENT_MODEL`.
- Revenue assurance (`revenue_assurance`): handles incidents. It has all the tools. The model is `RA_AGENT_MODEL` (default gpt-6.1-sol).
- The two agents communicate through defined events. When a root cause is confirmed on the revenue assurance side, the complaints on the billing inquiry side are updated (ADR 0012). Complaints are judged by `dispute-triage-agent` (a separate process), which uses the same fast model setting (`INQUIRY_AGENT_MODEL`).
- The response time target (P95 8 seconds) applies to billing inquiry. The target for revenue assurance is P95 30 seconds. With investigative questions, the analyst is not keeping a customer waiting as at the customer service desk. Correctness and evidence take priority over speed.
- Fraud and settlement are not split out as agents. Fraud investigation notes are read in the revenue assurance conversation by people with the right permissions, and settlement holds are raised through revenue assurance proposals. This is because there is no conversation entry point (case type) separate from revenue assurance.

## Rationale
- Routing (2) makes one extra LLM call per question. If routing goes wrong, a question that needs a strong model goes to a weak one. The scope is already determined by the screen's entry point, so routing is unnecessary.
- Narrowing the instructions and tools per scope brought quality back even with the light model. On the 31 evaluation questions, billing explanations were correct on all 7 (80% with luna alone), the sample questions scored 4/4, there were 0 degraded answers, and faithfulness to the evidence was 96.2% (92% with sol alone). `evidence/copilot/2026-12-16-two-agents.md`.
- Answering again turns a light-model failure (not following the citation rules) into an answer from the strong model instead of a degraded one. This happened on 1 of 12 questions and took 22.7 seconds.
- The cost is about $0.001 per billing inquiry answer and about $0.026 per revenue assurance answer. The high-volume billing inquiries run on the cheap model.
- Permissions are checked on the tool side, against the caller's role. Splitting the agents does not change what can be seen.

## Trade-offs
- The billing inquiry P95, combining two evaluation runs (24 questions), is 10.2 seconds and does not meet 8 seconds. 4 of the 24 questions took more than 8 seconds. Answers that need 3 round trips (LLM calls) are slow. (Added 2026-12-16) Tariff figures were attached to the usage aggregate, removing the round trip to fetch the tariff. The tariff is fetched only when the clause wording is needed. Copilot also stopped creating proposals (ADR 0014). In the evaluation after that, billing inquiry was P95 6.6 seconds (all 12 questions under 8 seconds; `evidence/copilot/2026-12-16-recommend-only.md`).
- Answers that were answered again are slow (22.7 seconds). If the share of answers given again exceeds 5%, that alone pushes P95 above 8 seconds.
- Two sets of instructions have to be maintained. The common parts (citations, data protection, text from outside, recommendations) were put in one place (`_COMMON` in `copilot/agents.py`).
