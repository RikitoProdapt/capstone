# ADR 0006: The copilot is a single agent equipped with tools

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
