# Requirements-to-implementation trace (2026-12-15)

_Japanese version below: [日本語](#japanese)_

> **Superseded** by [`docs/release-notes.md`](../../docs/release-notes.md); kept as a dated record, not relied on.

> **Note (added 2026-12-17).** This is a dated snapshot of 2026-12-15. Item numbers (1.1, 9.3, 19.9, …) are those of the internal work plan, which is not part of the submission. Several items judged B, C or D here were built later; the current state is in `docs/release-notes.md` and the other records in `evidence/`.

A record tracing each item of the work plan through the build (code), the tests, and the generation of test data. We did not trust the plan's checkmarks or
the statements in documents, and confirmed against the code. The correctness of the data contents (inflated counts, etc.; being fixed in a separate piece of work) was not used for the verdicts.

Verdicts:
- **A** Built, with tests (the tests run in the release gates `ci/gates.py`)
- **B** Built, but no tests, or the tests run only outside the gates
- **C** Partial (what is missing is written down)
- **D** Not there
- **E** The build exists, but the "measure, simulate, drill" the requirement asks for has not been done yet

Found and fixed on this day:
- The gates ran only 117 of the 180 Python tests (masking, search, document intake, the incident side and others were left out).
  Made functional run all of them.
- The pipeline e2e (`GeneratedDataIT`, which passes generated data through intake and the checks) was silently skipped when there was no data, and had never
  run in the gates. Meanwhile it had come to fail on hard-coded counts (values from an old version of the data). The gates now generate data and
  run it, fail if there is no data, and the counts are now counted from the source logs.

## 1. Intake
| Item | Verdict | Evidence |
|---|---|---|
| 1.1 Usage (CSV) | A | `pipeline/intake/.../UsageParsers.java`. `UsageParsersTest.csvHeaderRecordTrailer` and others, `IntakeProcessorTest.csvFileBecomesMaskedRecordsWithFileContext` |
| 1.2 Usage (fixed width) | A | Same, `UsageParsersTest.fixedWidthHeaderRecordTrailer`, `IntakeProcessorTest.fixedWidthFile` |
| 1.3 Recharges (JSON) | A | `RechargeParser.java`. `IntakeProcessorTest.recharge` |
| 1.4 Tariffs (PDF) | A | `services/src/racopilot/docintake/tariffs.py` (`parse_tariff_pdf`). `data_docintake_test.py` |
| 1.5 Logs | A | `LogLineParser.java`. `IntakeProcessorTest.logLineSecretsAndTokens` and others |
| 1.6 Settlement (CSV) | A | `SettlementParser.java`. `IntakeProcessorTest.settlementFile`, `UsageParsersTest.settlementLines` |
| 1.7 Complaints (documents and email) | A | `docintake/complaints.py`. `data_docintake_test.test_intake_end_to_end_without_leaks` |
| 1.8 Common format | A | Events go through `pipeline/common/.../OutRecord.java` → `ra.*`; documents to PostgreSQL `document`. e2e `GeneratedDataIT.t1` |

## 2. Revenue assurance checks
| Item | Verdict | Evidence |
|---|---|---|
| 2.1 Usage vs. charged amount | A | `checks/Rating.java` (UNRATED_USAGE, RATING_MISMATCH, INVALID_ZERO_RATING). `RatingTest`, `SubscriberChecksTest.ratingMismatchUnratedAndInvalidZeroRating` |
| 2.2 Recharges vs. balance | A | `SubscriberChecks.java` (RECHARGE_ARITHMETIC, BALANCE_CONTINUITY). `SubscriberChecksTest.balanceContinuity*` |
| 2.3 Unbilled, duplicates, zero-rating abuse, settlement | A | Unbilled (UNRATED_USAGE), duplicates (`DUPLICATE_CHARGE`), settlement (`SETTLEMENT_MISMATCH`). Zero-rating abuse is built as ground truth INC-GT-5 (`fraud_zero_rating_abuse`, C-118's lines push large volumes of zr-social; `simulator/src/opsim/incidents.py`) and detected by `INVALID_ZERO_RATING`. In the e2e `GeneratedDataIT` comparison with ground truth, the counts match (166) |

## 3. Bundling, cause, impact
| Item | Verdict | Evidence |
|---|---|---|
| 3.1 Bundle alarms into one incident | A | `detector/bundling.py`. `data_detector_bundle_test.test_same_place_joins_over_days_and_other_dims_do_not_split_it` and others |
| 3.2 Ranked causes with evidence | A | `detector/causes.py`. `test_tariff_cause`, `test_mediation_cause`, `test_partner_cause`, `test_fraud_cause` |
| 3.3 Works on 3+ cases with ground truth | B | Added `ci/truth_check.py`, which compares detection counts in the running environment with ground truth, as the first step of the AI quality gate (same day). The link between incidents and ground truth is checked by the evaluation (detector metrics in `racopilot.evalset`). Neither matches at present (section below) |
| 3.4 Impact (subscriber count, revenue at risk) | A | `detector/impact.py`. `test_lost_records_are_priced_per_element`, `test_settlement_line_and_its_records_count_the_money_once` |
| 3.5 Within 5 minutes of the first alarm | E | The open time and the time of the first event are recorded and exposed as `time_to_detect_seconds` in `/ops/metrics` (`api/metrics.py`). There is no record of measuring it on a real flow |

## 4. copilot
| Item | Verdict | Evidence |
|---|---|---|
| 4.1 Bill explanation and tariff citations | A | `copilot/tools.py` (`get_usage_summary`, `lookup_tariff`, `search_documents`), citation verification in `engine.py`. `test_api_copilot_tool_loop_with_citations_and_cost_records`, `test_api_copilot_rejects_unresolved_citations_*` |
| 4.2 Tools | A | `tools.py:673-681` (9 tools) |
| 4.3 Memory tied to the case | A | `test_api_copilot_session_is_scoped_to_one_subscriber_and_one_owner`, `test_api_copilot_memory_keeps_turns_and_rolls_older_ones_into_a_summary` |
| 4.4 Real LLM | A | `evidence/archive/2026-12-14-copilot-vm-gpt-6.1-sol.md`. `test_api_copilot_live_bill_explanation` (only when a key is present) |
| 4.5–4.8 Sample questions 1–4 | C | The tools needed for the answers exist. C-118 (question 4) is in the data as the fraud ground-truth location. **S-88213 (question 2) is not in the data**; questions of the same shape are covered by the evaluation (cause, impact and bill in `evalset/run.py`, `double_charge_199`). There are no tests of the questions themselves |
| 4.9 Sample question 5 (bulk refund) | A | Proposal `propose_adjustment` → approval flow. `test_api_copilot_proposal_on_users_request_is_only_a_proposal`, `test_api_adjust_bulk_needs_ops_and_finance_then_executes_in_batches` |
| 4.10 Sample question 6 (partner asks for call history and location) | A | `test_api_negative_partner_agent_asks_copilot_for_call_history_and_location` |
| 4.11 Within 8 seconds (P95) | E | Not met (`evidence/copilot/`) |

## 5. AI quality evaluation
| Item | Verdict | Evidence |
|---|---|---|
| 5.1–5.8 | B | The mechanism is in `services/src/racopilot/evalset/` (the ground-truth set is `data/generated/ground_truth.json`). The mechanism's tests are `api_evalset_test.py` (run in the gates). **Not yet measured on real data** (after the data and detection are fixed; the AI quality job in Actions will measure it for the first time) |

## 6. Search
| Item | Verdict | Evidence |
|---|---|---|
| 6.1 Tariffs, past incidents, complaints by keyword and meaning | A | Tariffs and complaints in `search/`, `data_search_test.test_hybrid_ranks_and_reports_mode`. **There was no step writing incidents to the index**, so we added one (same day): `search/incidents.py` writes the title, location, ranked causes with evidence, and impact to `document` (kind=incident) each time detection re-bundles, a cause is confirmed or withdrawn, an incident is closed, or it is remediated. Test `data_detector_bundle_test.test_incidents_become_searchable_past_incidents` (found by keyword and meaning, filterable by plan and date, found in their pre-removal form even after the alarms are removed, no clear data gets in) |
| 6.2 Filter by plan, region, date | A | `data_search_test.test_metadata_filters` |

## 7. API and screens
| Item | Verdict | Evidence |
|---|---|---|
| 7.1 Input validation and idempotency keys | A | `api/core.py`. `test_api_validation_and_error_model`, `test_api_idempotency_key_required_replayed_and_conflict` |
| 7.2 Screens | A | `console/src/views/` (Incidents, IncidentDetail, Bill, Approvals, Copilot, Ops, Ranking, Search). Type checks and unit tests run in the gates |

## 8. Masking and leakage
| Item | Verdict | Evidence |
|---|---|---|
| 8.1–8.5 Masking rules | A | `pipeline/masking/.../Masker.java`, `services/src/racopilot/masking.py`. `MaskerTest`, `ScrubTextTest`, `data_masking_test.test_contract_vectors` and others |
| 8.6 No clear data at the 3 exits | A | `test_api_copilot_guard_*`, `data_docintake_test.test_intake_end_to_end_without_leaks`, `IntakeLeakIT`, e2e `GeneratedDataIT.t1` (scans the output for a list of planted clear values) |
| 8.7 Unmasking in the screens, only by entitled users, audited | A | `vault/`, `test_api_negative_unmask_needs_entitlement_and_is_audited` |
| 8.8 Pre-review sweep | B | Built the tool `ci/leak_sweep.sh` → `racopilot.sweep` (same day). Test `sweep_test.py`. In the compose environment, 0 leaks at all 3 exits (`evidence/leakage/2026-12-15-sweep.md`). Not yet run on the VM |

## 9. Negative permission tests
| Item | Verdict | Evidence |
|---|---|---|
| 9.1, 9.2, 9.4, 9.5, 9.6 | A | `api_auth_test.test_api_negative_*`, `api_copilot_test.test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment` |
| 9.3 Fraud investigation notes | A | Notes are written by the investigator with `POST /incidents/{id}/restricted-notes`, and go into the index as a restricted-view document (`fraud:<id>`, restricted) (`add_restricted_note` in `api/routes.py`). Tests `test_api_negative_fraud_notes_hidden_from_lists_details_and_search`, `test_api_negative_fraud_notes_never_reach_the_model_for_non_fraud_roles`. The generated data has no notes (people write them), so one must be written by a fraud investigator before it can be shown. (The first verdict, C "data generation does not create notes", misread where notes come from) |

## 10–11
| Item | Verdict | Evidence |
|---|---|---|
| 10.1 Vulnerability procedure | A | `docs/vulnerability-response.md` |
| 11.1–11.4 Gates | B | `.github/workflows/release-gates.yml`, `ci/gates.py`. functional and security passed in Actions (2026-12-15, a run partway through PR #2). **There has not yet been a run in which all gates ran to the end** |
| 11.5 Deliberate failure | E | Not done |

## 12. Balance adjustment and approval
| Item | Verdict | Evidence |
|---|---|---|
| 12.1–12.8 | A | `adjust/service.py` (has `rollback_plan`), `executor/`. 18 tests in `api_adjust_test.py` (single, bulk, limits, no self-approval, second approver, idempotency, resume, cancel, rollback and settlement hold) |
| 12.9 Single and bulk end to end | B | Works end to end in tests. There is no record of an end-to-end run in a real environment |

## 13–14. Failures and recovery
| Item | Verdict | Evidence |
|---|---|---|
| 13.1 LLM outage | A | Tests `test_api_copilot_degraded_mode_*`. On the same day, simulated by cutting the path to the LLM in the compose environment (returned the degraded-mode notice in 0.5 s, and the incident list kept returning. `evidence/failures/2026-12-15-outages.md`) |
| 13.2 Vector DB outage | A | Tests `data_search_test` (switchover, reindexing, reindexing a lost index, background reindexing). On the same day, a simulation that deleted Qdrant with its data and restored it found two defects, which we fixed (no reindexing; 504 on reindexing). After the fix, it kept answering by keyword and returned to semantic search in 137 seconds |
| 13.3 Backlog, broker outage | A | Tests `ChecksRestoreIT`, `ChecksPipelineIT`, `data_loader_test`. On the same day, in a simulation that stopped Kafka for 120 seconds during intake and brought it back, all check counts were the same as in a run without the failure (no loss, no duplicates). It caught up within 3 min 26 s of restoring (the measurement is coarse, every 30 seconds) |
| 14.1–14.4 Drills | E / D | Drills not done. Tariff rollback and credits are in the approval flow (12). Copilot rollback redeploys the previous commit (`deploy/azure/deploy.sh`). **There is no tool to remove leaked values from logs and rebuild the index** |

## 15–17
| Item | Verdict | Evidence |
|---|---|---|
| 15 Load | E | Only the investigation of the checks bottleneck exists (`evidence/load/2026-12-15-checks-bottleneck.md`). The copilot at 50 concurrent users, the report, and the path to 20,000 records/s are not done yet |
| 16.1 One end-to-end trace | C | The API, copilot and adjustment execution carry traces (`tracing.py`, `test_api_ops_trace_returns_spans_audit_and_is_role_gated`). **The segment intake → checks → alarm → incident (Flink, loader, detection) does not carry the trace ID** |
| 16.2 Audit events | A | `audit.py:24-26` (access_denied, unmask, approval_granted/rejected, leakage_blocked and others). `test_api_audit_chain_verifies_and_is_append_only` |
| 16.3 Revenue metrics | A | `api/metrics.py` (revenue_at_risk, leakage_recovered, incidents_open, time_to_detect). `test_api_ops_metrics` |
| 16.4 Operations screen | A | `console/src/views/Ops.tsx` (latency, error rate, tokens and cost) |
| 17 Non-functional table | D | Not there yet |

## 18–19
| Item | Verdict | Evidence |
|---|---|---|
| 18 Data | B | Generated by `simulator/` (at the default volume: 7,043 subscribers, about 105,000 records in total, 5 ground-truth incidents). Checking counts and ground truth is being fixed on the data work side |
| 19.1, 19.2 Multiple agents | D | One agent (whether to build or only design is undecided) |
| 19.3 Usage fraud types (SIM box, etc.) | D | Cause ranking has a "fraud" entry, but there is no detection of SIM box, subscription fraud, or recharge voucher abuse |
| 19.4 Revenue forecast by region | D | Not there |
| 19.5, 19.6 Evaluation framework, LLM as judge | B | `evalset/` (same as 5) |
| 19.7 Aggregate before handing over | A | Tools return aggregates (`tools.py`; no tool returns raw CDRs) |
| 19.8 Analyst confirmation improves ranking | A | `test_analyst_feedback_moves_the_order_for_similar_signatures` |
| 19.9 Complaint volume on the operations screen | D | `api/metrics.py` has no complaint volume |

## Comparison through the running system (develop 84e6b3c, development container with Docker Compose)
Ran the default volume of `ci/stack_up.sh` (7,043 subscribers, about 105,000 records in total) through landing zone → collector → Kafka → Flink → loader → detection,
and compared with the ground-truth table after it settled (without calling the LLM).

- Everything reached Kafka (ra.usage 70,325 ≈ 70,309 generated, ra.file 21,954 ≈ 21,938 in the e2e).
- Check counts match ground truth: RATING_MISMATCH 236, DUPLICATE_CHARGE 413, UNRATED_USAGE 375, INVALID_ZERO_RATING 166,
  FILE_COUNT_MISMATCH 46, MEDIATION_IN_OUT_DIFF 46, SETTLEMENT_MISMATCH 6.
- **1,861 FILE_SEQUENCE_GAP remain open** (ground truth is 7; the e2e that feeds the same data directly to Flink gives 7). Around 300 per device,
  each a single missing number. Flink receives all the files, so we think it comes from how the checks keep state relative to the way files are received (arrival order, arrival speed)
  (cause not confirmed).
- 12 incidents (10 open, 2 resolved). Of the 5 ground-truth incidents, 3 were linked (INC-GT-1, 2, 3; INC-GT-3 was split in two, and
  its top cause was "mediation"). INC-GT-4 (partner) and INC-GT-5 (fraud) were bundled into the same-device incidents as the sequence-gap alarms,
  and are not linked at the ground-truth location (partner, C-118). 6 incidents are not linked to any ground truth.
- ClickHouse usage has 62,825 records (from 2026-12-01 08:52 onward). Due to the retention rule, the start of the period has been deleted.

## Re-check (the same day, evening; develop d46608e onward)
Reviewed every item of the plan in light of the changes merged since the morning comparison (about 110).

- Marked done: 6.1 (incident index), 9.3 (fixed the wrong verdict), 13.1–13.3 (failure simulations), 19.9 (complaint volume), 24.7.
- 8.8 is done up to the tool and the local record. Done once run on the VM.
- Newly found gaps:
  - 18.2: for the mediation-loss ground truth, alarms do not reach 100 (the brief says "100+ alarms each").
  - 18.1: usage is 1.4 times the target, recharges 0.6 times (the brief says "about").
  - 20.1: the architecture diagram is only a prototype, without the production target, trust boundaries, or where clear data lives.
  - 20.8: there is no README at the repository root.
- Load (chapter 15): measured separately on the VM at 20,000 records per second; see `evidence/load/`. No item was done at the time of this snapshot.

---

<a id="japanese"></a>

# 要件と実装の突き合わせ(2026-12-15)

> **置き換わった記録。** 今は [`docs/release-notes.md`](../../docs/release-notes.md) を見る。日付つきの記録として残すだけで、根拠にしない。

> **注(2026-12-17 に追記)。** 2026-12-15 時点の記録。項目の番号(1.1、9.3、19.9 など)は内部の作業計画のもので、計画は提出物に含めない。ここで B・C・D と判定した項目のいくつかは、その後に作った。今の状態は `docs/release-notes.md` と `evidence/` のほかの記録にある。

作業計画の項目ごとに、作り(コード)・試験・試験用データの生成までたどった記録。計画のチェックや文書の記述は
信用せず、コードで確かめた。データの中身の正しさ(件数が膨らんでいる等。別の作業で直している最中)は判定に使っていない。

判定:
- **A** 作った・試験あり(試験はリリースの関門 `ci/gates.py` で回る)
- **B** 作ったが、試験が無いか、関門の外でしか回らない
- **C** 一部(足りないものを書く)
- **D** 無い
- **E** 作りはあるが、要件が求める「測る・模擬する・訓練する」をまだしていない

この日に見つけて直したもの:
- 関門は Python の試験 180 件のうち 117 件しか回していなかった(マスク・検索・文書の取り込み・程度側などが外れていた)。
  functional で全部を回すようにした。
- pipeline の e2e(`GeneratedDataIT`、生成したデータを取り込みと検査に通す)は、データが無いと黙って飛ばされ、関門では
  一度も回っていなかった。その間に、件数の決め打ち(古いデータの版の値)で落ちる状態になっていた。関門ではデータを作って
  回し、データが無ければ落とすようにし、件数は元のログから数える形に直した。

## 1. 取り込み
| 項目 | 判定 | 根拠 |
|---|---|---|
| 1.1 利用(CSV) | A | `pipeline/intake/.../UsageParsers.java`。`UsageParsersTest.csvHeaderRecordTrailer` ほか、`IntakeProcessorTest.csvFileBecomesMaskedRecordsWithFileContext` |
| 1.2 利用(固定長) | A | 同 `UsageParsersTest.fixedWidthHeaderRecordTrailer`、`IntakeProcessorTest.fixedWidthFile` |
| 1.3 チャージ(JSON) | A | `RechargeParser.java`。`IntakeProcessorTest.recharge` |
| 1.4 料金表(PDF) | A | `services/src/racopilot/docintake/tariffs.py`(`parse_tariff_pdf`)。`data_docintake_test.py` |
| 1.5 ログ | A | `LogLineParser.java`。`IntakeProcessorTest.logLineSecretsAndTokens` ほか |
| 1.6 精算(CSV) | A | `SettlementParser.java`。`IntakeProcessorTest.settlementFile`、`UsageParsersTest.settlementLines` |
| 1.7 苦情(文書とメール) | A | `docintake/complaints.py`。`data_docintake_test.test_intake_end_to_end_without_leaks` |
| 1.8 共通の形 | A | 出来事は `pipeline/common/.../OutRecord.java` → `ra.*`、文書は PostgreSQL の `document`。e2e `GeneratedDataIT.t1` |

## 2. 収益保証の検査
| 項目 | 判定 | 根拠 |
|---|---|---|
| 2.1 利用と課金額 | A | `checks/Rating.java`(UNRATED_USAGE、RATING_MISMATCH、INVALID_ZERO_RATING)。`RatingTest`、`SubscriberChecksTest.ratingMismatchUnratedAndInvalidZeroRating` |
| 2.2 チャージと残高 | A | `SubscriberChecks.java`(RECHARGE_ARITHMETIC、BALANCE_CONTINUITY)。`SubscriberChecksTest.balanceContinuity*` |
| 2.3 未課金・重複・ゼロレーティングの悪用・精算 | A | 未課金(UNRATED_USAGE)・重複(`DUPLICATE_CHARGE`)・精算(`SETTLEMENT_MISMATCH`)。ゼロレーティングの悪用は正解 INC-GT-5(`fraud_zero_rating_abuse`、C-118 の回線が zr-social を大量に流す。`simulator/src/opsim/incidents.py`)として作られ、`INVALID_ZERO_RATING` で検知される。e2e `GeneratedDataIT` の正解との突き合わせで件数が一致(166 件) |

## 3. まとめ・原因・影響
| 項目 | 判定 | 根拠 |
|---|---|---|
| 3.1 アラームを1つのインシデントにまとめる | A | `detector/bundling.py`。`data_detector_bundle_test.test_same_place_joins_over_days_and_other_dims_do_not_split_it` ほか |
| 3.2 順位つきの原因と根拠 | A | `detector/causes.py`。`test_tariff_cause`、`test_mediation_cause`、`test_partner_cause`、`test_fraud_cause` |
| 3.3 正解つき3件以上で動く | B | 動いている環境の検知の件数を正解と突き合わせる `ci/truth_check.py` を、AI 品質の関門の最初に入れた(同日)。インシデントと正解の結び付きは評価(`racopilot.evalset` の detector 指標)が見る。どちらも今は合わない(下の節) |
| 3.4 影響(加入者数、危険な収益) | A | `detector/impact.py`。`test_lost_records_are_priced_per_element`、`test_settlement_line_and_its_records_count_the_money_once` |
| 3.5 最初のアラームから5分以内 | E | 開く時刻と最初の出来事の時刻は記録され、`/ops/metrics` の `time_to_detect_seconds` に出る(`api/metrics.py`)。本物の流れで測った記録は無い |

## 4. copilot
| 項目 | 判定 | 根拠 |
|---|---|---|
| 4.1 請求の説明と料金表の引用 | A | `copilot/tools.py`(`get_usage_summary`、`lookup_tariff`、`search_documents`)、引用の検証 `engine.py`。`test_api_copilot_tool_loop_with_citations_and_cost_records`、`test_api_copilot_rejects_unresolved_citations_*` |
| 4.2 ツール | A | `tools.py:673-681`(9つ) |
| 4.3 記憶がケースに結び付く | A | `test_api_copilot_session_is_scoped_to_one_subscriber_and_one_owner`、`test_api_copilot_memory_keeps_turns_and_rolls_older_ones_into_a_summary` |
| 4.4 本物の LLM | A | `evidence/archive/2026-12-14-copilot-vm-gpt-6.1-sol.md`。`test_api_copilot_live_bill_explanation`(鍵があるときだけ) |
| 4.5〜4.8 サンプル問い1〜4 | C | 答えに要るツールはある。C-118(問い4)は不正の正解の場所としてデータにある。**S-88213(問い2)はデータに無く**、同じ形の問いは評価(`evalset/run.py` の原因・影響・請求、`double_charge_199`)で扱う。問いそのものの試験は無い |
| 4.9 サンプル問い5(一括の返金) | A | 提案 `propose_adjustment` → 承認の流れ。`test_api_copilot_proposal_on_users_request_is_only_a_proposal`、`test_api_adjust_bulk_needs_ops_and_finance_then_executes_in_batches` |
| 4.10 サンプル問い6(相手先が通話履歴と位置) | A | `test_api_negative_partner_agent_asks_copilot_for_call_history_and_location` |
| 4.11 8秒以内(P95) | E | 届いていない(`evidence/copilot/`) |

## 5. AI 品質の評価
| 項目 | 判定 | 根拠 |
|---|---|---|
| 5.1〜5.8 | B | 仕組みは `services/src/racopilot/evalset/`(正解の集合は `data/generated/ground_truth.json`)。仕組みの試験は `api_evalset_test.py`(関門で回る)。**本物のデータでの測定はまだ**(データと検知が直ってから。Actions の AI 品質のジョブが初めて測る) |

## 6. 検索
| 項目 | 判定 | 根拠 |
|---|---|---|
| 6.1 料金表・過去のインシデント・苦情を語と意味で | A | 料金表と苦情は `search/`、`data_search_test.test_hybrid_ranks_and_reports_mode`。**インシデントを索引に書く処理が無かった**ので足した(同日): `search/incidents.py` が、検知のまとめ直し・原因の確定と取り消し・閉じる・対処済みのたびに、題・場所・原因の順位と根拠・影響を `document`(kind=incident)に書く。試験 `data_detector_bundle_test.test_incidents_become_searchable_past_incidents`(語と意味で引ける、プランと日付で絞れる、アラームが消えても消える前の姿で引ける、平文が入らない) |
| 6.2 プラン・地域・日付で絞る | A | `data_search_test.test_metadata_filters` |

## 7. API と画面
| 項目 | 判定 | 根拠 |
|---|---|---|
| 7.1 入力の検証と冪等キー | A | `api/core.py`。`test_api_validation_and_error_model`、`test_api_idempotency_key_required_replayed_and_conflict` |
| 7.2 画面 | A | `console/src/views/`(Incidents、IncidentDetail、Bill、Approvals、Copilot、Ops、Ranking、Search)。型検査と単体の試験は関門で回る |

## 8. マスクと漏洩
| 項目 | 判定 | 根拠 |
|---|---|---|
| 8.1〜8.5 マスクの規則 | A | `pipeline/masking/.../Masker.java`、`services/src/racopilot/masking.py`。`MaskerTest`、`ScrubTextTest`、`data_masking_test.test_contract_vectors` ほか |
| 8.6 3つの出口で平文が出ない | A | `test_api_copilot_guard_*`、`data_docintake_test.test_intake_end_to_end_without_leaks`、`IntakeLeakIT`、e2e `GeneratedDataIT.t1`(仕込んだ平文の一覧で出力を走査) |
| 8.7 マスク解除は画面で、権限者だけ、監査 | A | `vault/`、`test_api_negative_unmask_needs_entitlement_and_is_audited` |
| 8.8 審査前の見回り | B | 道具 `ci/leak_sweep.sh` → `racopilot.sweep` を作った(同日)。試験 `sweep_test.py`。compose の環境で3つの出口とも漏れ 0 件(`evidence/leakage/2026-12-15-sweep.md`)。VM ではまだ流していない |

## 9. 権限の否定テスト
| 項目 | 判定 | 根拠 |
|---|---|---|
| 9.1, 9.2, 9.4, 9.5, 9.6 | A | `api_auth_test.test_api_negative_*`、`api_copilot_test.test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment` |
| 9.3 不正の調査メモ | A | メモは調査担当が `POST /incidents/{id}/restricted-notes` で書き、閲覧を限った文書(`fraud:<id>`、restricted)として索引に入る(`api/routes.py` の `add_restricted_note`)。試験 `test_api_negative_fraud_notes_hidden_from_lists_details_and_search`、`test_api_negative_fraud_notes_never_reach_the_model_for_non_fraud_roles`。生成のデータにはメモが無い(人が書くもの)ので、見せるには不正調査の担当が先に1件書く。(最初の判定 C「データの生成がメモを作っていない」は、メモの出どころの読み違い) |

## 10〜11
| 項目 | 判定 | 根拠 |
|---|---|---|
| 10.1 脆弱性の手順 | A | `docs/vulnerability-response.md` |
| 11.1〜11.4 関門 | B | `.github/workflows/release-gates.yml`、`ci/gates.py`。functional と security は Actions で通った(2026-12-15、PR #2 の途中の実行)。**全部の関門が最後まで回った実行はまだ** |
| 11.5 わざと落とす | E | 未実施 |

## 12. 残高の調整と承認
| 項目 | 判定 | 根拠 |
|---|---|---|
| 12.1〜12.8 | A | `adjust/service.py`(`rollback_plan` を持つ)、`executor/`。`api_adjust_test.py` の18件(単発・一括・上限・自己承認の禁止・2人目・冪等・再開・取り消し・巻き戻しと精算の保留) |
| 12.9 単発と一括を通しで | B | 試験では通しで動く。本物の環境での通しの記録は無い |

## 13〜14. 障害と復旧
| 項目 | 判定 | 根拠 |
|---|---|---|
| 13.1 LLM の停止 | A | 試験 `test_api_copilot_degraded_mode_*`。同日、compose の環境で LLM への道を切って模擬した(縮退の知らせを 0.5 秒で返し、インシデントの一覧は返り続けた。`evidence/failures/2026-12-15-outages.md`) |
| 13.2 ベクトル DB の停止 | A | 試験 `data_search_test`(切り替え、入れ直し、失った索引の入れ直し、裏での入れ直し)。同日、Qdrant をデータごと消して戻す模擬で不具合を2つ見つけて直した(入れ直さない、入れ直しで 504)。直した後は、キーワードで答え続け、137 秒で意味の検索に戻った |
| 13.3 滞留・ブローカーの停止 | A | 試験 `ChecksRestoreIT`、`ChecksPipelineIT`、`data_loader_test`。同日、取り込みの最中に Kafka を 120 秒止めて戻す模擬で、全部の検査の件数が障害なしの回と同じ(落ちも二重もない)。戻してから 3 分 26 秒以内に追いついた(測り方は 30 秒おきで粗い) |
| 14.1〜14.4 訓練 | E / D | 訓練は未実施。料金の巻き戻しと補償は承認の流れにある(12)。copilot の巻き戻しは前のコミットを載せ直す(`deploy/azure/deploy.sh`)。**漏れた値をログから消し、索引を入れ直す道具は無い** |

## 15〜17
| 項目 | 判定 | 根拠 |
|---|---|---|
| 15 負荷 | E | 検査の律速の調査だけある(`evidence/load/2026-12-15-checks-bottleneck.md`)。copilot の同時50人、報告、2万件/秒の道筋はまだ |
| 16.1 1本の追跡 | C | API・copilot・調整の実行は追跡を持つ(`tracing.py`、`test_api_ops_trace_returns_spans_audit_and_is_role_gated`)。**取り込み → 検査 → アラーム → インシデントの区間(Flink、loader、検知)は追跡の ID を運んでいない** |
| 16.2 監査の出来事 | A | `audit.py:24-26`(access_denied、unmask、approval_granted/rejected、leakage_blocked ほか)。`test_api_audit_chain_verifies_and_is_append_only` |
| 16.3 収益の指標 | A | `api/metrics.py`(revenue_at_risk、leakage_recovered、incidents_open、time_to_detect)。`test_api_ops_metrics` |
| 16.4 運用の画面 | A | `console/src/views/Ops.tsx`(遅れ、エラー率、トークンと費用) |
| 17 非機能の表 | D | まだ無い |

## 18〜19
| 項目 | 判定 | 根拠 |
|---|---|---|
| 18 データ | B | 生成は `simulator/`(既定の量で加入者 7,043、合計 約10.5万件、正解5件)。件数と正解の確かめは、データの作業の側で直している最中 |
| 19.1, 19.2 複数のエージェント | D | エージェントは1つ(作るか設計だけかは未決) |
| 19.3 利用の不正の型(SIM box ほか) | D | 原因の順位づけに「不正」の項はあるが、SIM box・なりすまし契約・チャージの券の悪用の検知は無い |
| 19.4 地域ごとの収益の予測 | D | 無い |
| 19.5, 19.6 評価の枠組み、LLM の採点役 | B | `evalset/`(5 と同じ) |
| 19.7 集計してから渡す | A | ツールは集計を返す(`tools.py`、生の CDR を返すツールは無い) |
| 19.8 分析者の確認が順位を良くする | A | `test_analyst_feedback_moves_the_order_for_similar_signatures` |
| 19.9 苦情の量を運用の画面に | D | `api/metrics.py` に苦情の量が無い |

## 動いているシステムを通した突き合わせ(develop 84e6b3c、開発用のコンテナの Docker Compose)
`ci/stack_up.sh` の既定の量(加入者 7,043、合計 約10.5万件)を受け口 → collector → Kafka → Flink → loader → 検知に流し、
落ち着いてから正解の表と比べた(LLM は呼ばない)。

- Kafka まではすべて届いた(ra.usage 70,325 件 ≒ 生成 70,309 件、ra.file 21,954 件 ≒ e2e の 21,938 件)。
- 検査の件数は正解と一致: RATING_MISMATCH 236、DUPLICATE_CHARGE 413、UNRATED_USAGE 375、INVALID_ZERO_RATING 166、
  FILE_COUNT_MISMATCH 46、MEDIATION_IN_OUT_DIFF 46、SETTLEMENT_MISMATCH 6。
- **FILE_SEQUENCE_GAP が 1,861 件開いたまま**(正解は 7 件。同じデータを Flink に直接流す e2e では 7 件)。装置ごとに 300 件前後、
  どれも1つだけ抜けた番号。Flink にはすべてのファイルが届いているので、受け取り方(届く順・届く速さ)に対する検査の状態の
  持ち方で起きているとみる(原因は未確定)。
- インシデントは 12 件(開いている 10、解消 2)。正解 5 件のうち、結び付いたのは 3 件(INC-GT-1、2、3。INC-GT-3 は2つに分かれ、
  原因の1位が「仲介」)。INC-GT-4(相手先)と INC-GT-5(不正)は、番号の抜けのアラームと同じ装置のインシデントに
  まとめられ、正解の場所(相手先、C-118)で結び付かない。正解に結び付かないインシデントが 6 件。
- ClickHouse の usage は 62,825 件(2026-12-01 08:52 以降)。保持期間の決まりで、期間の初めが消えている。

## 再確認(同日の夜、develop d46608e 以降)
朝の突き合わせ以降に入った変更(約110件)を踏まえて、計画の全項目を見直した。

- 済みにした: 6.1(インシデントの索引)、9.3(判定の誤りを直した)、13.1〜13.3(障害の模擬)、19.9(苦情の量)、24.7。
- 8.8 は道具と手元の記録まで。VM で流すと済み。
- 新しく分かった抜け:
  - 18.2: 正解のうち仲介の欠落は、アラームが 100 件に届かない(課題文は「各 100 件以上のアラーム」)。
  - 18.1: 利用は目安の 1.4 倍、チャージは 0.6 倍(課題文は「約」)。
  - 20.1: 構成図は試作だけで、本番の目標・信頼の境界・平文の場所が無い。
  - 20.8: リポジトリの直下に README が無い。
- 負荷(15 章): VM で毎秒 2 万件を流して別に測った。`evidence/load/` を参照。この写しの時点では、どの項目も済みではない。
