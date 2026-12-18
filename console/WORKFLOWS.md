# Screen design and workflow ledger

_Japanese version below: [日本語](#japanese)_

A ledger that lists, in one place and without gaps, every decision people make on the screens. Visual rules are in `DESIGN.md`; this file holds the rules for what the screens contain.

- The unit is **one decision = one row**. Each row states "who", "what they use to decide" and "what they do after deciding".
- Decisions made on the same screen are grouped by screen. Flows that cross screens are shown in "1. Business flows" as an ordered list of decision IDs.
- When rebuilding or adding a screen, update this ledger first. When a missing piece is built, update its status and remove it from "3. What is missing".
- Checked against the code as of 2026-12-17 (`console/src/views/`, `console/src/api/endpoints.ts`, `services/src/racopilot/api/routes.py`, `services/src/racopilot/auth/policy.py`, `services/src/racopilot/adjust/`, `services/src/racopilot/executor/`) and the brief (`references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`). The files behind each status are named in that row's "Status".

## In scope and out of scope

- **In scope**: decisions people make in real revenue assurance work. Investigating incidents, proposing and approving remediation, billing enquiries, fraud investigation, matching tariff changes, partner settlement, monitoring operations and audit, recovery drills.
- **Out of scope (work of existing systems)**: receiving, assigning and resolving complaints is done in the operator's existing CRM. This system uses ingested complaints for search and matching; for customer care, the CRM ticket opens the billing screen (B1 onward) with the subscriber's token. How to build the token from the phone number on the ticket is to be agreed with the operator.
- **Out of scope**: decisions we decided not to build get no row. The boundary is written only in this section.
- **Out of scope**: operations that are not real business work. Log in and log out, adding users, granting and revoking roles, revoking sessions, settings. The negative test for role revocation ("access after a role is removed") is done through the API (`services/tests/api_auth_test.py`, `test_api_negative_revoked_role_takes_effect_on_next_request_and_no_cached_replay`).
- **Out of scope (view only, no decisions)**: Live (`Live.tsx`). It shows records moving from arrival through masking, storage and detection to alarms and incidents (`GET /live/stream`) so operations can see the flow is moving. Nobody decides anything on it; it only links to the incident. Watching whether intake is healthy is decided in Operations (O rows).
- **Copilot** is not a screen where decisions are made on its own; it is treated as a tool that helps the decisions on each screen. It is not counted as a decision row and is listed under "Used to decide". It lives only beside Incident detail (incidents) and in Explain on Bills (subscribers), and there is no standalone Copilot screen (a conversation is always tied to a case, and the case's screen has the entry point; no business flow starts from a standalone screen. 2026-12-16). Search and tariff documents are also treated as things used to decide, and get no read-only rows.

## Symbols

| Symbol | Meaning |
|---|---|
| ○ | Can be done on the screen |
| △ | Only partly (state what is missing) |
| × | API exists, but no screen |
| — | No API either |

## Roles

| Role | Name on screen | Main work |
|---|---|---|
| `ra_analyst` | RA analyst | Investigate incidents, confirm the cause, propose remediation, request reversals |
| `fraud_investigator` | Fraud investigator | Fraud investigation. Same permissions as the RA analyst, plus fraud investigation notes |
| `care_agent` | Care agent | Billing enquiries, proposing single credits. Only subscribers in the agent's own circle. Cannot read incidents |
| `approver_ops` / `approver_finance` | Ops approver / Finance approver | Approve and reject remediation, approve reversals, retry failed executions. Bulk credits and tariff rollbacks need two people (ops and finance) |
| `partner_agent` / `retail_agent` | Partner agent / Retail agent | Only the recharge status for their own channel |
| `security_admin` | Security admin | Audit records and traces |

## 1. Business flows

Flows that cross screens. Each arrow points to the next decision (IDs from chapter 2).

| Flow | Starting point | Order of decisions |
|---|---|---|
| Investigation to remediation | A new incident | L1 → D5 → D1 → D3 → P1 → P2 → P3 → D4 |
| Regrouping incidents (e.g. duplicate charging becomes a separate incident per network element) | The incident list | L1 → D9 → D1 |
| Billing enquiry (brief: S-88213 was charged ₹199 twice) | A CRM ticket (phone, complaint) | B1 → B2 → B3 → B5 → P1 → P2 → P3 |
| Bulk credit (brief: ₹50 to 82,000 people) | An incident | D3 → D6 → P1 → P2 (ops) → P2 (finance) → P3 → D4 |
| Execution failure and reversal | A reconciliation gap, a failure | P3 → P4, or P3 → P5 → P6 → P3 |
| Matching tariff changes to anomalies (brief: tariff changes in the last 7 days) | An incident, a question | T1 → D1 → D3 → D7 |
| Fraud investigation (brief: spike of zero-rated charging in C-118) | The deviation table, an incident | V1 → D2 → D1 → D3 |
| Mediation / network element fault (brief: mediation fault) | An incident | D1 → D8 → D4 |
| Partner settlement gap (brief: partner settlement gaps) | An incident | D1 → D3 (settlement hold) → P1 → P2 → P3 → P7 → P6 → D4 |
| Contact centre enquiry (brief: a partner asking for call history and location) | A contact centre enquiry | B4 (call history and location are not returned) |
| Recovery drill (brief: rollout of a bad tariff configuration) | An incident | D1 → D3 (rollback) → D7 → P1 → P2 → P3 → D3 (credit, to everyone affected) → D6 → P1 → P2 → P3 → D4 |
| Operations monitoring | The operations screen | O1 → O2, O3 → L1, O4, O5 |
| Audit | The audit screen | A1 → A2, A3 |

### Flow diagram

Decisions are grouped by screen, and arrows connect the flows above. The colour and the words under each box show the status (green ○ can be done, yellow △ only partly, blue × no screen, red — no API either). When the ledger changes, update this diagram too.

```mermaid
flowchart LR
  CRM(["CRM ticket"]):::ext
  NEW(["New incident"]):::ext
  subgraph S0["Incidents (incident list)"]
    L1["L1 Which incident to start with<br/>○ Can be done"]:::ok
  end
  subgraph S1["Incident detail"]
    D1["D1 Is this the right cause<br/>○ Can be done"]:::ok
    D2["D2 Fraud or legitimate use<br/>○ Can be done"]:::ok
    D3["D3 What to do<br/>○ Can be done"]:::ok
    D6["D6 How much to return in a bulk credit<br/>○ Can be done"]:::ok
    D7["D7 Which version to roll the tariff back to<br/>○ Can be done"]:::ok
    D8["D8 Have the element owner fix a mediation / network element fault<br/>○ Can be done"]:::ok
    D4["D4 Is this case finished<br/>○ Can be done"]:::ok
    D5["D5 Who owns it<br/>○ Can be done"]:::ok
    D9["D9 Are separate incidents the same case<br/>○ Can be done"]:::ok
  end
  subgraph S2["Deviations (deviation table)"]
    V1["V1 Is this change worth investigating<br/>△ Only partly"]:::part
  end
  subgraph S3["Bills (subscriber billing)"]
    B1["B1 Is the caller the subscriber<br/>○ Can be done"]:::ok
    B2["B2 Does the bill follow the tariff clauses<br/>○ Can be done"]:::ok
    B3["B3 Whether to credit<br/>○ Can be done"]:::ok
    B5["B5 How much to return<br/>○ Can be done"]:::ok
    B4["B4 Has the recharge arrived<br/>○ Can be done"]:::ok
  end
  subgraph S4["Approvals"]
    P1["P1 Which proposal to look at first<br/>○ Can be done"]:::ok
    P2["P2 Approve or reject<br/>○ Can be done"]:::ok
    P3["P3 Is the execution result correct<br/>○ Can be done"]:::ok
    P4["P4 Retry a stopped execution<br/>○ Can be done"]:::ok
    P5["P5 Should the execution be reversed<br/>○ Can be done"]:::ok
    P6["P6 Accept the reversal<br/>○ Can be done"]:::ok
    P7["P7 Release a held settlement<br/>○ Can be done"]:::ok
  end
  subgraph S5["Search"]
    S1["S1 Same cause and same action as similar past cases<br/>○ Can be done"]:::ok
  end
  subgraph S6["Tariffs (tariff changes)"]
    T1["T1 Which tariff change matches the anomaly<br/>○ Can be done"]:::ok
  end
  subgraph S7["Operations"]
    O1["O1 Is the flow healthy<br/>○ Can be done"]:::ok
    O2["O2 Where is it delayed<br/>○ Can be done"]:::ok
    O3["O3 Is the revenue position getting worse<br/>○ Can be done"]:::ok
    O4["O4 Are complaints rising<br/>○ Can be done"]:::ok
    O5["O5 Are AI cost and quality acceptable<br/>○ Can be done"]:::ok
  end
  subgraph S8["Audit"]
    A1["A1 Is there suspicious access<br/>○ Can be done"]:::ok
    A2["A2 Was this processing done by the rules<br/>○ Can be done"]:::ok
    A3["A3 Have the records been tampered with<br/>○ Can be done"]:::ok
  end
  CRM --> B1
  B1 --> B2
  B2 --> B3
  B3 --> B5
  B5 --> P1
  P1 --> P2
  P2 --> P3
  NEW --> L1
  L1 --> D5
  D5 --> D1
  D1 --> D3
  D3 --> P1
  L1 --> D9
  D9 --> D1
  D3 --> D6
  D6 --> P1
  P3 --> P4
  P3 --> P5
  P5 --> P6
  P6 --> P3
  T1 --> D1
  D3 --> D7
  D7 --> P1
  V1 --> D2
  D2 --> D1
  D1 --> D8
  D8 --> D4
  P3 --> P7
  P7 --> P6
  P3 --> D4
  O1 --> O2
  O3 --> L1
  O4 --> L1
  A1 --> A2
  S1 --> D1
  classDef ok fill:#135224,color:#b1f2b5,stroke:#96d69a
  classDef part fill:#5c4300,color:#ffdfa0,stroke:#edc061
  classDef ui fill:#203da1,color:#c5ceff,stroke:#85adff
  classDef none fill:#93000a,color:#ffdad6,stroke:#ffb4ab
  classDef ext fill:#353535,color:#e2e2e2
```

## 2. Decisions by screen

### Incidents (incident list)

Who: RA analyst, fraud investigator, approver (read only)

| ID | Decision | Who | Used to decide | Action after deciding | Status |
|---|---|---|---|---|---|
| L1 | Which incident to start with | RA analyst | Status (Active / Mitigated / Closed), impact amount, number of subscribers, leading cause, elapsed time, new marker, remediation status (needs attention, failed, awaiting approval) | Open it | ○ The list is read filtered on the server by status tab (Active / Mitigated / Closed), with counts from `counts`. Merged (`merged`) incidents are shown under Closed, with a link to the incident they were merged into (`Incidents.tsx`). The Incidents navigation item shows the number of open incidents not yet viewed (`Shell.tsx`, `lib/seen.ts`). Each row shows the remediation's most demanding status as a status-coloured badge (needs attention and failed in red, awaiting reversal as a warning, awaiting approval and running as primary, reconciled in green. The row's `remediation`) |

### Incident detail

Who: RA analyst, fraud investigator, approver (read only)

| ID | Decision | Who | Used to decide | Action after deciding | Status |
|---|---|---|---|---|---|
| D1 | Is this the right cause | RA analyst | Ranked causes and their evidence, tariff changes close in time, alarms, Copilot | Confirm / re-confirm with a different cause / withdraw the confirmation | ○ Confirm, re-confirm with a different cause (Confirm instead, `PUT /incidents/{id}/confirm`) and withdraw (Withdraw, `POST /incidents/{id}/confirm/withdraw`) (`Causes` in `IncidentDetail.tsx`). The number of complaints linked by the confirmation (confirmed, credited, withdrawn, awaiting decision, for human review; ADR 0012) is shown below the list of causes, and the withdraw warning adds "a withdrawal is sent to the linked complaints" (`LinkedComplaints`, `complaints` in the detail) |
| D2 | Fraud or legitimate use | Fraud investigator | Evidence, fraud investigation notes, degree of usage concentration, the deviation table | Record the judgement in a note | ○ Only the fraud investigator role can add notes (`FraudNotes` in `IncidentDetail.tsx`, `POST /incidents/{id}/restricted-notes`) |
| D3 | What to do (credit, rollback, settlement hold, nothing) | RA analyst | Impact amount, affected subscribers (all of them), cause, Copilot's recommendation | Propose remediation | ○ Can propose (`ProposeForm`). All affected subscribers can be paged through and exported to CSV (`PagedList`, `GET /incidents/{id}/affected`). For rollbacks and holds, a tariff or partner can be chosen even for incidents whose features have no tariff or partner. Copilot only writes its recommendation in the answer text and does not create proposals (ADR 0014). A person submits the proposal from this section |
| D6 | How much to return in a bulk credit (the over-charged amount as is / a flat amount per person) | RA analyst | Number of over-charged subscribers and amounts, total, role limits | Choose how to set the amount and propose | ○ Can choose. Before proposing, the server counts, with the same calculation as the proposal, the number of people actually paid (excluding people with only under-charging and people already paid by a single credit), the total, whether it fits within the limit, and whether a bulk credit for the same incident already exists (`ProposeForm`, `GET /incidents/{id}/credit-preview`). Overlaps and amounts over the limit cannot be submitted |
| D7 | Which version to roll the tariff back to | RA analyst | List of tariff changes (version, time, gap from the first alarm) | Propose a rollback naming the version | ○ Can choose from the configuration versions in the records (`config_release` / `rollback`), or enter one by hand (`ProposeForm`, `GET /tariffs/changes`) |
| D8 | Have the element owner fix a mediation / network element fault | RA analyst | Evidence for the cause (mediation in/out difference, missing files), the element's token | Unmask the element's token (with a reason, recorded in the audit records) and tell the element owner | ○ With the unmask permission, the element's token can be unmasked in the detail header (`IncidentDetail.tsx`, `Unmask` in `Bill.tsx`) |
| D4 | Is this case finished | RA analyst | Remediation result, whether new alarms have appeared | Close it | ○ Close incident in the header (the main action once remediated). Close with a written reason, and show the closure record (`CloseForm` and `Closure` in `IncidentDetail.tsx`, `POST /incidents/{id}/close`) |
| D5 | Who owns it | RA analyst (coordinator) | Owner, workload | Assign an owner | ○ Owner in the detail header picks from the people who can own it, shown with how many cases each currently holds (`Owner` in `IncidentDetail.tsx`, `PUT /incidents/{id}/assignee`, `GET /incidents/assignees`). The list can be filtered to All / Mine / Unassigned |
| D9 | Are separate incidents the same case | RA analyst | Features, time, evidence for the cause | Merge / split | ○ Merge in the detail header merges after choosing the target (ordered by feature overlap) and a reason (`MergeForm`, `POST /incidents/{id}/merge`). Split chooses the alarms to split off by check and location value, and splits them into a new incident while showing the matching count (`SplitForm`, `POST /incidents/{id}/split`) |

Opening a merged incident shows a link to the incident it was merged into in the header (○ `IncidentDetail.tsx`). It cannot be opened from the list (L1).

### Deviations (deviation table)

Who: RA analyst, fraud investigator, the watcher agent (its interval and permissions are to be agreed with the operator; `docs/reference/contracts.md` 5.2)

| ID | Decision | Who | Used to decide | Action after deciding | Status |
|---|---|---|---|---|---|
| V1 | Is this change worth investigating | RA analyst, watcher agent | Current value, past range, size of the deviation | Move to the matching incident / start investigating | △ Rows in the deviation table link to open incidents that have the same value as a feature (`Ranking.tsx`). What to create when something is judged abnormal is to be agreed with the operator |

### Bills (subscriber billing)

Who: customer care, RA analyst, fraud investigator, partner and retail contact points (recharges only)

| ID | Decision | Who | Used to decide | Action after deciding | Status |
|---|---|---|---|---|---|
| B1 | Is the caller the subscriber | Customer care | The unmasked number | Unmask (with a reason, 30 seconds, recorded in the audit records) | ○ `Unmask` in `Bill.tsx` |
| B2 | Does the bill follow the tariff clauses | Customer care | Totals for the period, explanation with cited evidence, timeline of records, tariff document clauses | Ask for an explanation | ○ From a citation or search result, the clause can be opened in the full tariff document. Rate tables and clauses are shown in document order, and the version can be switched (`TariffDoc.tsx`, `GET /tariffs/{id}/document`). The period can be chosen (`Bill.tsx`, `date_from` / `date_to`) |
| B3 | Whether to credit (return individually / leave it to the bulk credit / do not return) | Customer care | Over-charged amount, check results, credits to this subscriber (both bulk and single), Copilot's recommendation | Go on to a single credit (B5) | ○ The billing screen shows credits to this subscriber (bulk and single, approval status, whether paid) and marks over-charges that have been fully paid back with Refunded (`Credits` in `Bill.tsx`, `credits` in the bill). A single credit for someone covered by a bulk credit can be submitted only when marked as a separate matter (`separate`; if refused, the reason `409 covered_by_bulk_credit` is shown). Copilot only writes its recommendation in the answer text; a person submits the single credit from the Propose credit section (ADR 0014. The default amount is the over-charged amount). Complaints linked to a known fault are shown with their status (awaiting decision, cause confirmed, credited, withdrawn) and the reason they were linked (`Complaints` in `Bill.tsx`, `complaints` in the bill) |
| B5 | How much to return | Customer care | Over-charged amount, the limit of one's own role | Propose a single credit | ○ The default is the over-charged amount. One's own limit is shown in the amount field, and a larger amount cannot be entered (`SingleCredit` in `Bill.tsx`, `limits` in `GET /me`). The reason for a refusal is shown (`reason` on a 403) |
| B4 | Has the recharge arrived | Partner and retail contact points | Recharges on their own channel | (none) | ○ Usage history and location are not returned (`recharges` in `routes.py`) |

Subscribers in another circle cannot be opened (○ refused, and recorded in the audit records).

### Approvals

Who: approvers; RA analysts and customer care (to follow their own proposals)

| ID | Decision | Who | Used to decide | Action after deciding | Status |
|---|---|---|---|---|---|
| P1 | Which proposal to look at first | Approver | Type, amount, time waiting, whose approval is still needed, badges for failed, needs attention and reversal requests | Open it | ○ Everything waiting for people (awaiting approval, running, failed, needs attention, reversal requested) is gathered under Open (`awaitsPeople` in `logic.ts`) |
| P2 | Approve or reject | Ops / finance approver | Evidence, how to undo it, list of target subscribers, per-role limits | Approve / reject | ○ All targets can be paged through and exported to CSV (`PagedList`, `GET /adjustments/{id}/items`). The screen shows in advance when it is one's own proposal, already decided, the role is already filled, or over the limit (`approveGate` and `myLimit` in `logic.ts`), and also shows the reason for a refusal (`reason` on a 403) |
| P3 | Is the execution result correct | Approver, proposer | Progress (done, waiting, failed, reversed), reconciliation gap, failure reason, needs-attention marker | If not correct, go to P4 or P5 | ○ Shows progress, reconciliation gap, `failure`, `needs_attention` and `reversal` (`Approvals.tsx`) |
| P4 | Retry a stopped execution | Approver | What failed, needs-attention marker | Retry | ○ Execution results are shown as count badges, the target list can be filtered to Failed / Held to show failures first, and retry is placed before the list (`Approvals.tsx`, `POST /adjustments/{id}/retry`, `canRetry` in `logic.ts`). The operation the OCS refused and the HTTP status are shown (`failure`). Counts per failure reason are shown as badges (`item_issues`), and the target list has a reason column (the row's `failure`; also in the CSV) |
| P5 | Should the execution be reversed | RA analyst, approver | Reconciliation result, new evidence | Request a reversal | ○ For reconciled executions and partly executed credits, RA analysts, fraud investigators and approvers can request one (`canReverse` in `logic.ts`; same as the server's `request_reversal`) |
| P6 | Accept the reversal (including releasing a hold) | An approver other than the requester | Reason for the reversal, amount reversed, how to undo it | Approve / reject | ○ `/reverse/approve` and `/reverse/reject` (`reversalGate` in `logic.ts`, `ReversalBlock` in `Approvals.tsx`) |
| P7 | Release a held settlement | RA analyst, approver | Settlement reissued by the partner, reconciliation gap resolved | Request a release (go to P6) | ○ For an executed settlement hold, a release request (Request release) can be submitted. Approval works the same as a reversal (P6. `canReverse` in `logic.ts`; the executor calls the OCS's `POST /settlement-holds/{id}/release`) |

### Search

Who: RA analyst, fraud investigator, customer care

| ID | Decision | Who | Used to decide | Action after deciding | Status |
|---|---|---|---|---|---|
| S1 | Same cause and same action as similar past cases | RA analyst, customer care | Search results over tariff documents, past incidents and complaints (filtered by plan, circle and date) | Open the matching case and use it for confirming the cause (D1), remediation (D3) and explaining the bill (B2) | ○ Incident results open the detail, and tariff document results open that clause in the full document (`link` in `Search.tsx`). Complaint results only show the text and its source (the complaint itself is opened in the CRM). The fraud investigator role can filter by type to fraud investigation notes |

When semantic search is unavailable, the screen shows that it is searching by keyword only (○).

### Tariffs (tariff changes)

Who: RA analyst

| ID | Decision | Who | Used to decide | Action after deciding | Status |
|---|---|---|---|---|---|
| T1 | Which tariff change matches the anomaly | RA analyst | Tariff changes in the last 7 days, time gap from the first alarm, tariff document clauses | Confirm the cause (D1), propose a rollback (D3) | ○ The standalone Tariffs screen (`Tariffs.tsx`) lists tariff changes in the period alongside open incidents that have the same tariff as a feature and the time to the first alarm, and highlights the change closest to the alarm. From a tariff, the full document for that version can be opened (`TariffDoc.tsx`). It is also inside the incident detail |

### Operations

Who: RA analyst, fraud investigator, approver, security admin

| ID | Decision | Who | Used to decide | Action after deciding | Status |
|---|---|---|---|---|---|
| O1 | Is the flow healthy | Whoever watches operations | Status per component (Healthy / Stalled / Errors), lag, errors | Investigate the component | ○ Each component's status is decided by whether it is failing right now (`failing`) (Failing / Stalled / Recovered / Healthy. `componentHealth` in `Ops.tsx`) |
| O2 | Where is it delayed | RA analyst, security admin | Time per processing span (traces) | Investigate the delayed component | ○ Spans are laid out as a waterfall, including language model calls (`components/Trace.tsx`, `GET /ops/traces/{trace_id}`). RA analysts use the operations screen, security admins the audit screen |
| O3 | Is the revenue position getting worse | Whoever watches operations | Revenue at risk, amount owed back, under-charging stopped, unresolved incidents, time to detect | Go to incidents (L1) | ○ `Ops.tsx` |
| O4 | Are complaints rising | Whoever watches operations | Volume of ingested complaints (per circle and tariff) | Look for the matching incident (L1) | ○ Count for the period and change from the previous period, per day, and growth per circle and plan. A large increase shows Rising (`Complaints` in `Ops.tsx`, `complaints` in `/ops/metrics`) |
| O5 | Are AI cost and quality acceptable | Whoever watches operations | Calls, tokens, cost, error rate, number of degradations | (none) | ○ `Ops.tsx` |

### Audit

Who: security admin

| ID | Decision | Who | Used to decide | Action after deciding | Status |
|---|---|---|---|---|---|
| A1 | Is there suspicious access | Security admin | Denials, unmasking, events where a leak was stopped | (Suspending a user is an out-of-scope operation) | ○ `Audit.tsx` |
| A2 | Was this processing done by the rules | Security admin | Audit records per trace id | (none) | ○ `TraceLookup` in `Audit.tsx` |
| A3 | Have the records been tampered with | Security admin | Result of the chain check | (none) | ○ `Audit.tsx` (`GET /audit/verify`) |

## 3. What is missing

Matches, one to one, the △ × — rows in chapter 2.

| What is missing | Decisions affected | Kind |
|---|---|---|
| What to create on the deviation side when something is judged abnormal | V1 | To be agreed with the operator |

---

<a id="japanese"></a>

# 画面設計とワークフローの台帳

画面で人が下す判断を、漏れなく1か所に並べる台帳。見た目の決まりは `DESIGN.md`、ここは画面の中身の決まり。

- 単位は **判断1つ = 1行**。1行には「誰が」「何を使って決め」「決めた後に何をするか」を書く。
- 同じ画面で下す判断は、画面ごとにまとめる。画面をまたぐ流れは「1. 業務の流れ」で、判断の ID を順に並べて示す。
- 画面を作り直す・足すときは、先にこの台帳を直す。足りないものを作ったら、状態を直し、「3. 足りないもの」から消す。
- 2026-12-17 時点のコード(`console/src/views/`、`console/src/api/endpoints.ts`、`services/src/racopilot/api/routes.py`、`services/src/racopilot/auth/policy.py`、`services/src/racopilot/adjust/`、`services/src/racopilot/executor/`)と課題文(`references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`)から作った。状態の根拠のファイルは、各行の「状態」に書く。

## 対象と対象外

- **対象**: 収益保証の実業務で人が下す判断。インシデントの調査、是正の提案と承認、請求の問い合わせ、不正の調査、料金変更の照合、相手先の精算、運用と監査の監視、復旧の訓練。
- **対象外(既存のシステムの仕事)**: 苦情の受付・割り当て・解決は、事業者の既存の CRM で行う。この仕組みは取り込んだ苦情を検索と照合に使い、お客様対応は CRM のチケットから加入者のトークンで請求の画面(B1〜)を開く。チケットの電話番号からトークンを作る方法は、事業者と決める。
- **対象外**: 作らないと決めた判断は行にしない。境目はこの節にだけ書く。
- **対象外**: 実業務ではない操作。ログインとログアウト、利用者の追加、役割の付与と剥奪、セッションの失効、設定。役割の剥奪の否定試験(「役割を外した後のアクセス」)は API で行う(`services/tests/api_auth_test.py` の `test_api_negative_revoked_role_takes_effect_on_next_request_and_no_cached_replay`)。
- **対象外(見るだけで判断は無い)**: Live(`Live.tsx`)。記録が届いてからマスク・保存・検知・アラーム・インシデントまで進む様子を流して見せ(`GET /live/stream`)、流れが動いていることを運用が目で見るための画面。そこで決めることは無く、インシデントへのリンクがあるだけ。取り込みが健全かの判断は Operations(O の行)で行う。
- **Copilot** は、それ単独で判断する画面ではなく、各画面の判断を手伝う道具として扱う。判断の行には数えず、「判断に使うもの」に書く。置き場は Incident detail の横(インシデント)と Bills の Explain(加入者)だけで、単独の Copilot の画面は持たない(会話はいつも件に紐づき、件の画面に入口がある。単独の画面から始まる業務の流れが無い。2026-12-16)。検索とタリフ文書も、判断に使うものとして扱い、読むだけの行は作らない。

## 記号

| 記号 | 意味 |
|---|---|
| ○ | 画面でできる |
| △ | 一部だけ(何が足りないかを書く) |
| × | API はあるが、画面が無い |
| — | API も無い |

## 役割

| 役割 | 画面の名前 | 主な仕事 |
|---|---|---|
| `ra_analyst` | RA analyst | インシデントの調査、原因の確定、是正の提案、取り消しの依頼 |
| `fraud_investigator` | Fraud investigator | 不正の調査。分析担当と同じ権限に、不正調査のメモが加わる |
| `care_agent` | Care agent | 請求の問い合わせ、単発の補償の提案。担当のサークルの加入者だけ。インシデントは読めない |
| `approver_ops` / `approver_finance` | Ops approver / Finance approver | 是正の承認と却下、取り消しの承認、失敗した実行のやり直し。一括の補償と料金の巻き戻しは2人(運用と財務)が要る |
| `partner_agent` / `retail_agent` | Partner agent / Retail agent | 担当の経路のチャージの状況だけ |
| `security_admin` | Security admin | 監査記録とトレース |

## 1. 業務の流れ

画面をまたぐ流れ。矢印の先は、次に下す判断(2 章の ID)。

| 流れ | 起点 | 判断の順 |
|---|---|---|
| 調査から是正 | 新しいインシデント | L1 → D5 → D1 → D3 → P1 → P2 → P3 → D4 |
| インシデントのまとめ直し(例: 重複課金が装置ごとに別のインシデントになる) | インシデントの一覧 | L1 → D9 → D1 |
| 請求の問い合わせ(課題文: S-88213 が ₹199 を2回引かれた) | CRM のチケット(電話・苦情) | B1 → B2 → B3 → B5 → P1 → P2 → P3 |
| 一括の補償(課題文: 82,000 人に ₹50) | インシデント | D3 → D6 → P1 → P2(運用)→ P2(財務)→ P3 → D4 |
| 実行の失敗と取り消し | 照合の差、失敗 | P3 → P4、または P3 → P5 → P6 → P3 |
| 料金変更と異常の照合(課題文: 直近7日の料金変更) | インシデント、問い | T1 → D1 → D3 → D7 |
| 不正の調査(課題文: C-118 の0円課金の急増) | 程度側の表、インシデント | V1 → D2 → D1 → D3 |
| 仲介・網の装置の不具合(課題文: mediation fault) | インシデント | D1 → D8 → D4 |
| 相手先の精算の差(課題文: partner settlement gaps) | インシデント | D1 → D3(精算の保留)→ P1 → P2 → P3 → P7 → P6 → D4 |
| 窓口の問い合わせ(課題文: 通話履歴と位置を求める相手先) | 窓口の問い合わせ | B4(通話履歴と位置は返さない) |
| 復旧の訓練(課題文: 悪い料金設定の配布) | インシデント | D1 → D3(巻き戻し)→ D7 → P1 → P2 → P3 → D3(補償。影響を受けた全員)→ D6 → P1 → P2 → P3 → D4 |
| 運用の監視 | 運用の画面 | O1 → O2、O3 → L1、O4、O5 |
| 監査 | 監査の画面 | A1 → A2、A3 |

### フロー図

画面ごとに判断をまとめ、矢印で上の流れをつなぐ。色と箱の下の言葉は状態(緑 ○ できる、黄 △ 一部だけ、青 × 画面が無い、赤 — API も無い)。台帳を直したら、この図も直す。

```mermaid
flowchart LR
  CRM(["CRM ticket"]):::ext
  NEW(["New incident"]):::ext
  subgraph S0["Incidents(インシデントの一覧)"]
    L1["L1 どのインシデントから手を付けるか<br/>○ できる"]:::ok
  end
  subgraph S1["Incident detail(インシデントの詳細)"]
    D1["D1 原因はこれで合っているか<br/>○ できる"]:::ok
    D2["D2 不正か、正当な利用か<br/>○ できる"]:::ok
    D3["D3 何をするか<br/>○ できる"]:::ok
    D6["D6 一括の補償でいくら返すか<br/>○ できる"]:::ok
    D7["D7 料金をどの版に戻すか<br/>○ できる"]:::ok
    D8["D8 仲介・網の装置の不具合を、装置の担当に直させるか<br/>○ できる"]:::ok
    D4["D4 この件は終わったか<br/>○ できる"]:::ok
    D5["D5 誰が持つか<br/>○ できる"]:::ok
    D9["D9 別々のインシデントは同じ件か<br/>○ できる"]:::ok
  end
  subgraph S2["Deviations(程度側の表)"]
    V1["V1 この変化は調べる価値があるか<br/>△ 一部だけ"]:::part
  end
  subgraph S3["Bills(加入者の請求)"]
    B1["B1 電話の相手は本人か<br/>○ できる"]:::ok
    B2["B2 請求はタリフの条項どおりか<br/>○ できる"]:::ok
    B3["B3 補償するか<br/>○ できる"]:::ok
    B5["B5 いくら返すか<br/>○ できる"]:::ok
    B4["B4 チャージは届いているか<br/>○ できる"]:::ok
  end
  subgraph S4["Approvals(承認)"]
    P1["P1 どの提案から見るか<br/>○ できる"]:::ok
    P2["P2 承認するか、却下するか<br/>○ できる"]:::ok
    P3["P3 実行の結果は正しいか<br/>○ できる"]:::ok
    P4["P4 止まった実行をやり直すか<br/>○ できる"]:::ok
    P5["P5 実行を取り消すべきか<br/>○ できる"]:::ok
    P6["P6 取り消しを認めるか<br/>○ できる"]:::ok
    P7["P7 止めた精算を解くか<br/>○ できる"]:::ok
  end
  subgraph S5["Search(検索)"]
    S1["S1 過去の似た件と同じ原因・同じ対処でよいか<br/>○ できる"]:::ok
  end
  subgraph S6["Tariffs(料金変更)"]
    T1["T1 料金変更のどれが異常に合うか<br/>○ できる"]:::ok
  end
  subgraph S7["Operations(運用)"]
    O1["O1 流れは健全か<br/>○ できる"]:::ok
    O2["O2 どこで遅れているか<br/>○ できる"]:::ok
    O3["O3 収益の状況は悪化しているか<br/>○ できる"]:::ok
    O4["O4 苦情が増えているか<br/>○ できる"]:::ok
    O5["O5 AI の費用と品質は許容内か<br/>○ できる"]:::ok
  end
  subgraph S8["Audit(監査)"]
    A1["A1 不審なアクセスは無いか<br/>○ できる"]:::ok
    A2["A2 この処理は決まりどおりに行われたか<br/>○ できる"]:::ok
    A3["A3 記録は改ざんされていないか<br/>○ できる"]:::ok
  end
  CRM --> B1
  B1 --> B2
  B2 --> B3
  B3 --> B5
  B5 --> P1
  P1 --> P2
  P2 --> P3
  NEW --> L1
  L1 --> D5
  D5 --> D1
  D1 --> D3
  D3 --> P1
  L1 --> D9
  D9 --> D1
  D3 --> D6
  D6 --> P1
  P3 --> P4
  P3 --> P5
  P5 --> P6
  P6 --> P3
  T1 --> D1
  D3 --> D7
  D7 --> P1
  V1 --> D2
  D2 --> D1
  D1 --> D8
  D8 --> D4
  P3 --> P7
  P7 --> P6
  P3 --> D4
  O1 --> O2
  O3 --> L1
  O4 --> L1
  A1 --> A2
  S1 --> D1
  classDef ok fill:#135224,color:#b1f2b5,stroke:#96d69a
  classDef part fill:#5c4300,color:#ffdfa0,stroke:#edc061
  classDef ui fill:#203da1,color:#c5ceff,stroke:#85adff
  classDef none fill:#93000a,color:#ffdad6,stroke:#ffb4ab
  classDef ext fill:#353535,color:#e2e2e2
```

## 2. 画面ごとの判断

### Incidents(インシデントの一覧)

誰: 分析担当、不正調査、承認者(読むだけ)

| ID | 判断 | 誰 | 判断に使うもの | 決めた後の操作 | 状態 |
|---|---|---|---|---|---|
| L1 | どのインシデントから手を付けるか | 分析担当 | 状態(Active / Mitigated / Closed)、影響額、加入者数、最有力の原因、経過時間、新規の印、是正の状態(要確認・失敗・承認待ち) | 開く | ○ 一覧は状態のタブ(Active / Mitigated / Closed)ごとにサーバーで絞って読み、件数は `counts`。統合された(`merged`)インシデントは Closed に出し、まとめ先へのリンクを付ける(`Incidents.tsx`)。案内の Incidents に、まだ見ていない対応中のインシデントの数を出す(`Shell.tsx`、`lib/seen.ts`)。各行に、是正のいちばん手のかかる状態を状態の色の札で出す(要確認・失敗は赤、取り消し待ちは注意、承認待ち・実行中は主役、照合済みは緑。行の `remediation`) |

### Incident detail(インシデントの詳細)

誰: 分析担当、不正調査、承認者(読むだけ)

| ID | 判断 | 誰 | 判断に使うもの | 決めた後の操作 | 状態 |
|---|---|---|---|---|---|
| D1 | 原因はこれで合っているか | 分析担当 | 原因の順位と根拠、近い時刻の料金変更、アラーム、Copilot | 確定する / 別の原因に確定し直す / 確定を取り消す | ○ 確定・別の原因で確定し直し(Confirm instead、`PUT /incidents/{id}/confirm`)・取り消し(Withdraw、`POST /incidents/{id}/confirm/withdraw`)(`IncidentDetail.tsx` の `Causes`)。確定で結び付いた苦情の数(確定・補償済み・取り消し・判定待ち・人が見るもの、ADR 0012)を原因の一覧の下に出し、取り消しの注意に「結び付いた苦情に取り消しが送られる」を添える(`LinkedComplaints`、詳細の `complaints`) |
| D2 | 不正か、正当な利用か | 不正調査 | 根拠、不正調査のメモ、利用の集中の度合い、程度側の表 | 判断をメモに残す | ○ 不正調査の役割だけが追記できる(`IncidentDetail.tsx` の `FraudNotes`、`POST /incidents/{id}/restricted-notes`) |
| D3 | 何をするか(補償・巻き戻し・精算の保留・何もしない) | 分析担当 | 影響額、影響を受けた加入者(全員)、原因、Copilot の勧め | 是正を提案する | ○ 提案できる(`ProposeForm`)。影響を受けた全員をたどって CSV に書き出せる(`PagedList`、`GET /incidents/{id}/affected`)。巻き戻しと保留は、特徴に料金・相手先が無いインシデントでもタリフ・相手先を選べる。Copilot は勧めを答えの文で書くだけで、提案は作らない(ADR 0014)。提案はこの欄から人が出す |
| D6 | 一括の補償でいくら返すか(取りすぎた額をそのまま / 1人あたり定額) | 分析担当 | 取りすぎた加入者の数と額、合計、役割の上限 | 額の決め方を選んで提案する | ○ 選べる。提案の前に、実際に払う人数(取り漏れだけの人と単発で払い済みの人を除く)と合計、上限に収まるか、同じインシデントの一括の補償が既にあるかを、サーバーが提案と同じ計算で数えて出す(`ProposeForm`、`GET /incidents/{id}/credit-preview`)。重なりと上限超えは出せない |
| D7 | 料金をどの版に戻すか | 分析担当 | 料金変更の一覧(版、時刻、最初のアラームとの差) | 版を指定して巻き戻しを提案する | ○ 記録にある設定の版(`config_release` / `rollback`)から選べ、手でも入れられる(`ProposeForm`、`GET /tariffs/changes`) |
| D8 | 仲介・網の装置の不具合を、装置の担当に直させるか | 分析担当 | 原因の根拠(中継の入出の差、ファイルの欠け)、装置のトークン | 装置のトークンのマスクを外し(理由つき、監査記録に残る)、装置の担当に伝える | ○ unmask の権限があれば、詳細の見出しで装置のトークンを外せる(`IncidentDetail.tsx`、`Bill.tsx` の `Unmask`) |
| D4 | この件は終わったか | 分析担当 | 是正の結果、新しいアラームが出ていないか | 閉じる | ○ 見出しの Close incident(是正済みなら主な操作)。理由を書いて閉じ、閉じた記録を出す(`IncidentDetail.tsx` の `CloseForm`・`Closure`、`POST /incidents/{id}/close`) |
| D5 | 誰が持つか | 分析担当(取りまとめ役) | 担当、負荷 | 担当を決める | ○ 詳細の見出しの Owner で、担当にできる人を、いま持っている件数と一緒に選ぶ(`IncidentDetail.tsx` の `Owner`、`PUT /incidents/{id}/assignee`、`GET /incidents/assignees`)。一覧で All / Mine / Unassigned に絞れる |
| D9 | 別々のインシデントは同じ件か | 分析担当 | 特徴、時刻、原因の根拠 | まとめる / 分ける | ○ 詳細の見出しの Merge で、まとめ先(特徴の重なる順)と理由を決めてまとめる(`MergeForm`、`POST /incidents/{id}/merge`)。Split で、検査と場所の値で分けるアラームを選び、合う件数を見ながら新しいインシデントに分ける(`SplitForm`、`POST /incidents/{id}/split`) |

統合された(merged)インシデントを開くと、見出しに統合先へのリンクが出る(○ `IncidentDetail.tsx`)。一覧からは開けない(L1)。

### Deviations(程度側の表)

誰: 分析担当、不正調査、見張りのエージェント(間隔と権限は事業者と決める。`docs/reference/contracts.md` 5.2)

| ID | 判断 | 誰 | 判断に使うもの | 決めた後の操作 | 状態 |
|---|---|---|---|---|---|
| V1 | この変化は調べる価値があるか | 分析担当・見張りのエージェント | 今の値、過去の範囲、離れ方 | 該当のインシデントへ移る / 調べ始める | △ 程度側の行に、同じ値を特徴に持つ対応中のインシデントへのリンクを出す(`Ranking.tsx`)。おかしいと判断したときに何を作るかは、事業者と決める |

### Bills(加入者の請求)

誰: お客様対応、分析担当、不正調査、相手先・販売店の窓口(チャージだけ)

| ID | 判断 | 誰 | 判断に使うもの | 決めた後の操作 | 状態 |
|---|---|---|---|---|---|
| B1 | 電話の相手は本人か | お客様対応 | マスクを外した番号 | マスクを外す(理由つき、30 秒、監査記録に残る) | ○ `Bill.tsx` の `Unmask` |
| B2 | 請求はタリフの条項どおりか | お客様対応 | 期間の合計、説明と根拠の引用、記録の時系列、タリフ文書の条項 | 説明させる | ○ 引用・検索の結果から、タリフ文書の全文のその条項を開ける。料金表と条項を文書の順に出し、版を切り替えられる(`TariffDoc.tsx`、`GET /tariffs/{id}/document`)。期間は選べる(`Bill.tsx`、`date_from` / `date_to`) |
| B3 | 補償するか(個別に返す / 一括の補償に任せる / 返さない) | お客様対応 | 取りすぎの額、検査結果、この加入者への補償(一括も単発も)、Copilot の勧め | 単発の補償へ進む(B5) | ○ 請求の画面に、この加入者への補償(一括・単発、承認の状態、払ったか)を出し、払い終えた取りすぎに Refunded を付ける(`Bill.tsx` の `Credits`、請求の `credits`)。一括の補償が覆っている人への単発は、別件と印を付けたときだけ出せる(`separate`。断られたら `409 covered_by_bulk_credit` の理由を出す)。Copilot は勧めを答えの文で書くだけで、単発の補償は Propose credit の欄から人が出す(ADR 0014。額の初期値は取りすぎの額)。既知の障害に結び付いた苦情と、その状態(判定待ち・原因確定・補償済み・取り消し)と結び付けた理由を出す(`Bill.tsx` の `Complaints`、請求の `complaints`) |
| B5 | いくら返すか | お客様対応 | 取りすぎの額、自分の役割の上限 | 単発の補償を提案する | ○ 既定は取りすぎの額。自分の上限を額の欄に出し、超えて入れられない(`Bill.tsx` の `SingleCredit`、`GET /me` の `limits`)。断られた理由を出す(403 の `reason`) |
| B4 | チャージは届いているか | 相手先・販売店の窓口 | 担当の経路のチャージ | (なし) | ○ 利用の履歴と位置は返さない(`routes.py` の `recharges`) |

別のサークルの加入者は開けない(○ 拒否され、監査記録に残る)。

### Approvals(承認)

誰: 承認者、分析担当とお客様対応(自分の提案を追う)

| ID | 判断 | 誰 | 判断に使うもの | 決めた後の操作 | 状態 |
|---|---|---|---|---|---|
| P1 | どの提案から見るか | 承認者 | 種類、金額、待っている時間、あと誰の承認が要るか、失敗・要確認・取り消しの依頼の札 | 開く | ○ 人の手を待っているもの(承認待ち、実行中、失敗、要確認、取り消しの依頼)を Open に集める(`logic.ts` の `awaitsPeople`) |
| P2 | 承認するか、却下するか | 運用 / 財務の承認者 | 根拠、戻し方、対象の加入者の一覧、役割ごとの上限 | 承認する / 却下する | ○ 対象の全員をたどって CSV に書き出せる(`PagedList`、`GET /adjustments/{id}/items`)。自分の提案・判断済み・役割が埋まっている・上限を超えることは画面が先に示し(`logic.ts` の `approveGate`、`myLimit`)、断られた理由も出す(403 の `reason`) |
| P3 | 実行の結果は正しいか | 承認者・提案者 | 進み具合(済み・待ち・失敗・取り消し)、照合の差、失敗の理由、要確認の印 | 正しくなければ P4 か P5 へ | ○ 進み具合、照合の差、`failure`、`needs_attention`、`reversal` を出す(`Approvals.tsx`) |
| P4 | 止まった実行をやり直すか | 承認者 | 失敗の内容、要確認の印 | やり直す | ○ 実行の結果を件数の札で出し、対象の一覧を Failed / Held で絞って失敗から見せ、やり直しを一覧の前に置く(`Approvals.tsx`、`POST /adjustments/{id}/retry`、`logic.ts` の `canRetry`)。OCS が断った操作と HTTP の状態は出す(`failure`)。失敗の理由ごとの件数を札で出し(`item_issues`)、対象の一覧に理由の列を出す(行の `failure`。CSV にも出す) |
| P5 | 実行を取り消すべきか | 分析担当・承認者 | 照合の結果、新しい根拠 | 取り消しを依頼する | ○ 照合済みと、一部だけ実行できた補償に、分析担当・不正調査・承認者が依頼できる(`logic.ts` の `canReverse`。サーバーの `request_reversal` と同じ) |
| P6 | 取り消し(保留の解除を含む)を認めるか | 依頼者とは別の承認者 | 取り消しの理由、取り消す額、戻し方 | 承認する / 却下する | ○ `/reverse/approve`・`/reverse/reject`(`logic.ts` の `reversalGate`、`Approvals.tsx` の `ReversalBlock`) |
| P7 | 止めた精算を解くか | 分析担当・承認者 | 相手先が出し直した精算、照合の差の解消 | 解除を依頼する(P6 へ) | ○ 実行した精算の保留に、解除の依頼(Request release)を出せる。認めるのは取り消しと同じ(P6。`logic.ts` の `canReverse`、executor が OCS の `POST /settlement-holds/{id}/release` を呼ぶ) |

### Search(検索)

誰: 分析担当、不正調査、お客様対応

| ID | 判断 | 誰 | 判断に使うもの | 決めた後の操作 | 状態 |
|---|---|---|---|---|---|
| S1 | 過去の似た件と同じ原因・同じ対処でよいか | 分析担当・お客様対応 | タリフ文書・過去のインシデント・苦情の検索結果(プラン・サークル・日付で絞る) | 該当の件を開き、原因の確定(D1)・是正(D3)・請求の説明(B2)に生かす | ○ インシデントの結果は詳細へ、タリフ文書の結果は文書の全文のその条項へ開ける(`Search.tsx` の `link`)。苦情の結果は文と出どころを示すだけ(苦情そのものは CRM で開く)。不正調査の役割は、種類で不正調査のメモに絞れる |

意味の検索が使えないときは、キーワードだけで探していることを示す(○)。

### Tariffs(料金変更)

誰: 分析担当

| ID | 判断 | 誰 | 判断に使うもの | 決めた後の操作 | 状態 |
|---|---|---|---|---|---|
| T1 | 料金変更のどれが異常に合うか | 分析担当 | 直近 7 日の料金変更、最初のアラームとの時間差、タリフ文書の条項 | 原因を確定する(D1)、巻き戻しを提案する(D3) | ○ 単独の画面 Tariffs(`Tariffs.tsx`)で、期間の料金変更と、同じタリフを特徴に持つ対応中のインシデント、最初のアラームまでの時間を並べ、アラームにいちばん近い変更を目立たせる。タリフから、その版の文書の全文を開ける(`TariffDoc.tsx`)。インシデントの詳細の中にもある |

### Operations(運用)

誰: 分析担当、不正調査、承認者、セキュリティ管理

| ID | 判断 | 誰 | 判断に使うもの | 決めた後の操作 | 状態 |
|---|---|---|---|---|---|
| O1 | 流れは健全か | 運用を見る人 | 部品ごとの状態(Healthy / Stalled / Errors)、遅れ、エラー | 該当の部品を調べる | ○ 部品ごとの状態を、いま落ちているか(`failing`)で決める(Failing / Stalled / Recovered / Healthy。`Ops.tsx` の `componentHealth`) |
| O2 | どこで遅れているか | 分析担当・セキュリティ管理 | 処理の区間ごとの時間(トレース) | 遅れている部品を調べる | ○ 区間を滝の形で並べ、言語モデルの呼び出しも出す(`components/Trace.tsx`、`GET /ops/traces/{trace_id}`)。分析担当は運用の画面、セキュリティ管理は監査の画面 |
| O3 | 収益の状況は悪化しているか | 運用を見る人 | 危険な収益、返す義務のある額、止めた取り漏れ、未解決のインシデント、検知までの時間 | インシデントへ(L1) | ○ `Ops.tsx` |
| O4 | 苦情が増えているか | 運用を見る人 | 取り込んだ苦情の量(サークル・タリフごと) | 該当のインシデントを探す(L1) | ○ 期間の件数と前の期間との差、日ごと、サークル・プランごとの増え方。大きく増えれば Rising(`Ops.tsx` の `Complaints`、`/ops/metrics` の `complaints`) |
| O5 | AI の費用と品質は許容内か | 運用を見る人 | 呼び出し、トークン、費用、エラー率、縮退の回数 | (なし) | ○ `Ops.tsx` |

### Audit(監査)

誰: セキュリティ管理

| ID | 判断 | 誰 | 判断に使うもの | 決めた後の操作 | 状態 |
|---|---|---|---|---|---|
| A1 | 不審なアクセスは無いか | セキュリティ管理 | 拒否・マスクの解除・漏洩を止めた出来事 | (利用者を止めるのは対象外の操作) | ○ `Audit.tsx` |
| A2 | この処理は決まりどおりに行われたか | セキュリティ管理 | trace id ごとの監査記録 | (なし) | ○ `Audit.tsx` の `TraceLookup` |
| A3 | 記録は改ざんされていないか | セキュリティ管理 | 鎖の検査の結果 | (なし) | ○ `Audit.tsx`(`GET /audit/verify`) |

## 3. 足りないもの

2 章の △ × — の行と、過不足なく対応させる。

| 足りないもの | 影響する判断 | 種類 |
|---|---|---|
| 程度側で、おかしいと判断したときに作るもの | V1 | 事業者と決める |
