# ADR 0012: Propagate a confirmed root cause to the matching complaints (candidates from a deterministic process, judgment by dispute-triage-agent)

## Context
The advanced requirements in the problem statement include "communication between agents (when a billing error is confirmed, automatically update the matching complaints)". The master copy of complaints lives in the customer service desk's CRM; this side holds the ingested complaints (masked). ADR 0006 kept this in the design as an ordinary process rather than an agent.

Once built, a deterministic process alone turned out not to be enough. Picking up the complaints that affected subscribers filed since the fault began also brings in complaints about other matters: refund procedures, payment methods, recharge inquiries and so on. On near-production data (seed 7), 190 of the 403 candidates were complaints about the fault. Telling a complaint about another matter that "the root cause has been confirmed" would give the customer wrong guidance. Complaints have no category field, so whether one matches can be told only from its text.

## Options
1. Link all candidates and send them to the CRM.
2. Separate them by words in the text ("double", "overcharged", etc.).
3. Produce candidates with a deterministic process, and have a judge (an LLM), separate from the billing inquiry agent, decide whether the text is a complaint about that fault.

## Decision
We adopt option 3.
- On root-cause confirmation (`PUT /incidents/{id}/confirm`), candidates are inserted into `complaint_link`. Candidates are limited to complaints from affected subscribers that arrived on or after the day of the fault's first record. If the incident's scope includes a tariff, they are limited to complaints on that tariff plan.
- Complaints that arrive after confirmation are also added as candidates. The streaming sender drops complaints both during and after the fault. `complaint-intake` watches the complaint drop location and ingests them, and the `disputes` process, whenever the number of complaints changes, adds candidates for incidents whose root cause has been confirmed (confirmed or mitigated). If that subscriber has a credit whose reconciliation is complete, the candidate is inserted as "credited".
- The `disputes` process judges the candidates. The model is `INQUIRY_AGENT_MODEL`, the same as the billing inquiry agent (default gpt-6-luna; ADR 0013). What it is given for judgment is the incident summary and the complaint text (masked). The incident summary consists of the location, the confirmed root cause, the period for each check, and the amount, with whether it is an overcharge or an undercharge.
- Only complaints whose text is judged to be about that fault are sent to the CRM. When the credit has gone through reconciliation, "credited" is sent; when the confirmation is withdrawn, "withdrawn" is sent. The executor sends them in order from the outbox (`crm_outbox`), and the CRM drops duplicate deliveries by `update_id`.
- Judgments are recorded: what made the judgment, a one-sentence reason, and the time. The billing inquiry side (copilot's subscriber cases, the billing screen) looks at the link and its status and tells the customer "the root cause has been confirmed, and the credit has been applied".

## Rationale
- 2 depends on how words are arranged. Customers write in many different ways, and it cannot separate complaints that point in opposite directions, such as overcharges and undercharges.
- The judgment in 3 is the same work as a person reading complaints and sorting them. A fast, cheap model is enough. It judged the 403 candidates in 24 calls and 79 seconds. Agreement with the ground truth was 100% for both precision and recall (190/190). The record is `evidence/disputes/2026-12-16-complaint-link.md`.
- The judgment needed the incident's period and direction as input. The date in an incident ID is the date of detection, not the date the fault occurred. At first it was made to judge by the ID date, and it dropped 22 complaints as "before the fault". It had also linked 7 complaints saying that usage was not being charged to an overcharge fault.
- Complaint text is text from outside. It is wrapped when passed, and the only answer accepted is a judgment on the IDs of the complaints passed in. Instructions in the text cannot make it link a different complaint. None of the 30 complaints containing prompt injection were linked. If the text still contains values that must not leave, it is not sent and goes to the queue for human review (`review = guard_blocked`).
- If the LLM goes down, confirmation and credits do not stop. Candidates remain awaiting judgment and are judged in the next run.

## Trade-offs
- The judgment depends on the model's reading. A one-sentence reason is kept so that a person can review it. There is not yet a way to re-judge (a person changing related).
- A single complaint can be a candidate for two incidents (when the same fault is split into two incidents). It is judged for each.
