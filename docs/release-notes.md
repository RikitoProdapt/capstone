# Release notes

_Japanese version below: [日本語](#japanese)_

Release `release/20261218-0507` at `640f0a2` (PR #7, run 50229804470: all gates passed), 2026-12-18, plus the security fixes of 2026-12-20 (`release/20261220-1132`, PR #8; see section 4). Result per NFR: `docs/nfr.md`.

## 1. Scope

F, S, A = `python3 ci/gates.py --only functional`, `--only security`, `--only ai_quality`.

| Capability | Status | How to verify | Needed for production |
|---|---|---|---|
| Intake: usage (CSV, fixed-width), recharges (JSON), logs, settlements (CSV), tariffs (PDF), complaints (text, email) | Built | F (`UsageParsersTest`, `data_docintake_test`) | Real mediation and partner feeds |
| Masking: prefix-preserving tokens, coarse locations, pseudonyms, ID and secret removal | Built | F (`MaskerTest`); S (`IntakeLeakIT`) | Key management (see below) |
| RA checks: 11 definite checks (`docs/reference/contracts.md` 5.1) and deviation tables | Built | F (`OtherChecksTest`); `ci/truth_check.py` | Migrate the 150+ existing alarm types (ADR 0008) |
| Detection: alarm grouping, ranked causes with evidence, impact | Built | F (`data_detector_bundle_test`); A | Range on the unarrived-record estimate |
| Feedback loop: analyst confirmations reweight cause ranking | Built | F (`data_detector_bundle_test`) | Measure on real confirmations |
| Hybrid search with filters over tariffs, incidents, complaints | Built | F (`data_search_test`); Search screen | Re-index and replicas on the production stores |
| Copilot: bill explanation citing tariff clauses, incident investigation, degraded mode; two agents (ADR 0013); recommends only (ADR 0014) | Built | F (`api_agents_test`); A; Bills screen | Latency under load |
| Token optimisation: usage aggregated before inference; raw records never sent, only up to 10 masked records behind findings | Built | F (`test_api_copilot_tool_loop_with_citations_and_cost_records`) | Nothing beyond the platform items |
| Copilot tools (usage aggregates, recharges, tariffs, incident status, search) under the user's permissions; memory per case and user | Built | F (`api_copilot_test`) | Conversation retention |
| RA → dispute: on a confirmed cause, dispute-triage-agent links complaints and notifies the CRM (ADR 0012) | Built | F (`api_disputes_test`) | Human re-judging of links |
| Evaluation: root cause, impact, bill correctness, citation faithfulness, leakage, injection; LLM-as-judge | Built | A; F (`api_evalset_test`) | Larger labelled set |
| Remediation: single and bulk credit, tariff rollback, settlement hold; approvals, limits, idempotency, reversal, audit | Built | F (`api_adjust_test`); Approvals screen | Real charging system |
| Console: Incidents, Deviations, Tariffs, Bills, Search, Approvals, Operations, Live, Audit | Built | F (`console/tests`); `screenshots/` | Corporate SSO with MFA |
| Access control: roles, circles, per-request checks, audited unmask | Built | S (`api_auth_test`, `api_vault_test`) | Corporate identity provider |
| Observability: tracing (API, copilot, LLM, remediation), audit, revenue metrics, dashboards | Partial | F (`api_auth_test`: audit, traces); `GET /ops/metrics`; Operations screen | Trace intake to incident |
| CI/CD: three gates on release PRs, auto-deploy to staging | Built | `evidence/ci/2026-12-17-gate-runs.md` | Branch protection |
| Fraud and partner settlement agents; SIM box, subscription and voucher fraud; daily revenue forecast per circle | Design only (`docs/design-not-built.md` §2–4); the fraud cause sees only zero-rating and balance anomalies | — | Build with the operator's fraud, settlement and finance teams |
| Charging system (OCS), balances, mediation, partner and operator records | Stub | `simulator/` | The operator's systems |
| SMS notification of credits | Not built | — | Build |
| 1.5 billion records/day; charging under 50 ms | Design only | `docs/scaling.md` | Sizing; charging-shard benchmark |
| Lawful retention and key management for subscriber tokens | Design only (`docs/design-not-built.md` §5) | `store/analytics/retention.sql` | Periods agreed with legal; HSM |
| Seeded vulnerability remediation | Not done: seed pack not received. Procedure rehearsed on a real finding (`evidence/vuln/2026-12-20-clear-number-in-audit-log.md`) | `docs/vulnerability-response.md` | Run on arrival |

## 2. Stubs

`simulator/` stands in for the charging system (balances, tariff versions, credit, rollback and hold APIs), mediation, partners and operator records, built from public data (`simulator/README.md`).

## 3. Known issues

| Issue | Effect | Status |
|---|---|---|
| Incidents absorb unrelated background alarms on the same element or circle (`evidence/copilot/2026-12-17-sample-answers.md` samples 1, 4) | Analysts judge which alarms belong; the 5/5 match ignores this | Open: measure purity, tighten grouping |
| `get_tariff_changes` counts "last N days" from the clock when it is later than the data | Missed TRF-023 on replayed data (sample 3) | Open: count from data time |
| Settlement tolerance 0.5% (`SmallChecks.AMOUNT_TOLERANCE`) is provisional | Hidden gaps or false alarms | Agree with the operator |
| Complaint linkage 190/190 predates a summary change; 4 complaints checked since | Current precision and recall unknown | Re-measure |
| No way for a person to re-judge a complaint link | Wrong links handled outside the system | Open |
| API error `message` is in Japanese (console maps known codes) | Other clients see Japanese | Translate; clients key on `code` |
| Test data differs from the brief: usage 70,139 (~50,000), recharges 6,394 (~10,000); mediation-loss incident under 100 alarms; S-88213 absent | Fewer recharges exercised; that sample asked in the same shape only | Generator not tuned per source |

## 4. Test evidence

| Category | Headline result | Record |
|---|---|---|
| Functional | Passed in release run 50081599766. Real block 50077194054 (2 stale tests, fixed in `08130da`); intentional break blocked in 50085424765 | `evidence/ci/2026-12-17-gate-runs.md` |
| Remediation | Single and bulk credits reconciled clean; on current data 140 subscribers, Rs 5,434.00 = ground truth, two approvals | `evidence/adjustments/` |
| Security | Passed in every run except intentional block 50081843850 (secrets scan caught a hard-coded password). Negative tests 36 + 4 passed (after the 2026-12-20 fixes) | `evidence/security/2026-12-20-negative-tests.md` |
| AI quality | Detection: true cause first 5/5 (4 candidates); per-check counts match for 9 types; impact ±10% on arrived records 4/4. Copilot (31 questions): root cause top 3 10/10, bills 7/7, citations faithful 26/26, abstention 2/2 (too few). Intentional block 50102407610; a bad prompt (50089500974) passed | `evidence/eval/`, `evidence/ci/2026-12-17-release-run-50081599766/` |
| Load | 8-core VM, 50M subscribers: checks 11,000–16,000/s with all stages (CPU-bound), about 28,000/s only draining a backlog. Copilot, 50 users: 0 errors, P50 9.1 s, P95 16.8 s; bottleneck LLM time | `evidence/load/` |
| Failure and recovery | LLM outage: degraded answer in 0.5 s, detection unaffected. Vector DB: keyword fallback, re-indexed in 137 s. Kafka stopped 120 s: same counts, caught up within 3 min 26 s. Tariff drill: rollback 5.2 s plus approvals; 128 subscribers, Rs 5,160 credited | `evidence/failures/2026-12-15-outages.md`, `evidence/drills/2026-12-15-tariff-release.md` |
| Detection latency | VM: alarm → incident median 108 s, P95 211 s, 98.5% within 5 min | `evidence/detection/2026-12-17-vm-alarm-to-incident.md` |
| Leakage | 0 leaks at all three exits: local sweep, 186 LLM conversations, release run (93 LLM messages, 10,910 index entries, 13,577 log lines) | `evidence/leakage/2026-12-15-sweep.md`, `evidence/ci/2026-12-17-release-run-50081599766/ai_quality-leak-sweep.txt` |
| Complaint linkage | 190/190 linked; 0 of 30 injected complaints | `evidence/disputes/2026-12-16-complaint-link.md` |

Brief's sample queries:

| # | Query | Evidence |
|---|---|---|
| 1 | 160 alarms, data revenue down 9% | `evidence/copilot/2026-12-17-sample-answers.md` #1 |
| 2 | S-88213 charged Rs 199 twice | Same, #2 (S-88213 absent; same shape) |
| 3 | Tariff changes vs roaming anomaly | Same, #3 (TRF-023 missed, section 3) |
| 4 | Zero-rated spike on C-118 | Same, #4 |
| 5 | Credit Rs 50 to ~82,000 subscribers | `evidence/adjustments/2026-12-17-bulk-credit-current-data.md` (140 subscribers); ADR 0017 |
| 6 | Partner agent asks for call history, location | `evidence/security/2026-12-20-negative-tests.md` #1 |

Final release run: 50229804470 on `release/20261218-0507` at `640f0a2` (PR #7): all gates passed; merged to `main`; not deployed (staging VMs shut down after the presentation). The previous release run 50081599766 (`08130da`, PR #5) was deployed to staging by run 50093435479. After `640f0a2`, `develop` received the security fixes of 2026-12-20 (`evidence/vuln/2026-12-20-clear-number-in-audit-log.md`). Their first release run 50619661525 failed the functional gate on a real fault (real adjustment IDs were redacted in the audit log); after the fix, run 50621965015 on `5a112d6` passed the security gate, and the functional checks passed locally. The AI-quality gate was still running when this package was made.

## 5. Residual risk register

Owners: detection, copilot and remediation owners are the delivery team until handover, then the operator's RA team; security and platform owners are the operator's IT security and platform teams; legal is the operator's legal team.

| Risk | Likelihood | Impact | Current mitigation | Proposed mitigation | Owner |
|---|---|---|---|---|---|
| False alarms from rounding or delays bury real leakage | High | Medium | Ground-truth check in gates | Agree tolerances; track false-positive rate | Detection owner |
| Bulk resends slow the checks (81 records/s seen) | Medium | High | Fixed in 12b44d1 | Re-measure at volume | Detection owner |
| Alarms wait over 5 min to join an incident | Medium | Medium | `alarm_to_incident_seconds` metric | Investigate; alert at 5 min | Detection owner |
| LLM slow or down | Medium | Medium | Degraded mode; detection needs no LLM | Lighter model, shorter prompts | Copilot owner |
| Prompt injection in complaints | Medium | High | Untrusted-data wrapping; copilot cannot propose | Grow the injection set | Security owner |
| Clear data reaches an exit | Low | High | Intake masking, exit checks, leak tests | Log-exit check | Security owner |
| Token keys leak or are lost | Low | High | Keys are files | HSM and rotation | Security owner |
| Unauthenticated PLAINTEXT Kafka listener; clear and masked records share a cluster | Medium | High | VNet only | TLS, SASL, ACLs, separate cluster | Security owner |
| LLM cost grows; processing outside India conflicts with DPDP expectations | Medium | Medium | Masked text only, `store=False`, cost on Operations | India Data Zone (ADR 0010); cost cap | Operator legal, Copilot owner |
| 20,000 records/s not sustainable on one machine | High | Medium | Per-stage measurement | Separate ClickHouse, scale out | Platform owner |
| Single VM is a single point of failure | High | High | None | Redundant layout (`docs/architecture.md`) | Platform owner |
| Wrong remediation (overpayment, double payment, wrong owner) | Low | High | Two approvers, limits, owner checks, idempotency, reversal | — | Remediation owner |
| Seeded vulnerability unfixed | Certain until the pack arrives | High | Procedure ready and rehearsed; security gate | Reproduce, fix, regression test | Security owner |

## 6. Exceptions and limitations

| Requirement | Status | Gap | Reason | Plan |
|---|---|---|---|---|
| Copilot P95 8 s: incident investigation | Exception | P95 16.4 s; proposed target 30 s (ADR 0013) | Many tool calls; no customer waiting | Agree 30 s with the operator |
| Copilot P95 8 s: billing inquiries end to end | Untested | P95 6.6 s of LLM time only, 12 questions, one user | Only LLM calls recorded | Measure end to end under load |
| 400 concurrent users | Untested | 50 tested (P95 16.8 s, 0 errors) | One API process | Test with about 13 API processes |
| Impact within ±10% | Exception | 4/4 on arrived records; mediation loss −57% on the total | Unarrived amounts only estimable; measure changed after run 49861603354 (`707a188`) | Estimate with a range; re-collect from the device |
| Incident within 5 min of first alarm | Not met | 88 of 6,006 alarms (file sequence gaps) waited up to about 1 hour | Not investigated | Investigate; alert at 5 min |
| 20,000 records/s sustained | Not met | 11,000–16,000/s; no sustained run (stub sender crashes after 6–30 min) | One shared 8-core VM | Separate ClickHouse, fix sender, sustained test |
| 4 million recharges a day | Untested | No recharge-only result | Not measured | Include in the sustained test |
| Ingestion latency P50/P95 and error rate | Untested | Not measured | Not instrumented | Per-stage latency and errors |
| Availability 99.99% (charging), 99.9% (copilot) | Untested | Outage simulations only | Single VM | Redundancy, then measure |
| Charging decision under 50 ms; 1.5 billion records/day | Exception | Design only (`docs/scaling.md`) | Charging is the operator's system (stubbed) | Shard benchmark and failover drills with the vendor |
| 150+ alarm types | Not met | 11 checks plus deviation tables | Catalogue unknown | Migrate one by one (ADR 0008) |
| 500 tariff plans | Untested | Generator makes 30 | Test data volume | Test with the operator's catalogue |
| End-to-end trace | Not met | No trace ID from intake to incident | Flink and the loader drop it | Carry a trace ID in records |
| Release rollback within 15 min | Untested | Tariff rollback 5.2 s; code release and leaking copilot release not drilled | Clean-up tool (`purge.py`) tested only | Drill both |
| Recovery drill on current data | Untested | Tariff rollback ran on 2026-12-15 data; bulk credit re-run matches (Rs 5,434.00) | Data regenerated since | Re-run the tariff rollback |
| Static analysis and dependency scan | Not met | Python and npm only; Java, Rust, images not scanned | Not added yet | Add scanners |
| Gates block promotion | Exception | By rule only; no branch protection on the free private plan | Plan limitation | Required checks on `main` |
| Every negative-test attempt logged | Not met | Attempt 4 (contained injection) not audited. Attempt 3 is audited (`restricted_filtered`) since 2026-12-20 | No detector for injection text built | Audit injection-shaped text at intake |
| Copilot proposes the action | Exception | Copilot recommends; a person submits (ADR 0014) | No injection path into the approval queue | Agree with the operator |
| Retention (DPDP Act, licence) | Not met | Values not set | Needs legal | Agree with legal |
| Kafka separation and authentication | Not met | One cluster, no ACLs, PLAINTEXT listener | Single machine | Separate cluster, TLS, SASL, ACLs |
| LLM data residency | Exception | Masked text processed outside India (ADR 0010) | No the region capacity when chosen | Azure OpenAI Data Zone |
| Leak sweep on the VM | Untested | Local and CI only | — | Run `ci/leak_sweep.sh` on the VM |
| Requirement 2 items | Not met | Fraud and partner agents, fraud patterns, forecasting: design only | Thin slice first | Build with the operator (`docs/design-not-built.md`) |
| Seeded vulnerability | Not met | Pack not received; only a rehearsal on our own finding (`evidence/vuln/`) | Pack not received as of 2026-12-20 | Run `docs/vulnerability-response.md` on arrival |
| Login brute-force protection | Not met | No lockout, throttle or MFA on `POST /auth/login`; failures are audited | Seeded passwords are random (`auth/seed.py`) and checked with argon2 | Lockout; operator SSO with MFA |
| Least-privilege database user | Not met | Services connect as the database owner `ra` (superuser); that user could disable the audit log's append-only triggers, and the hash chain has no key (only the anchors written to the application log show tampering) | Single VM | Separate migration and application roles; keyed anchors |
| Authentication on internal stores | Not met | ClickHouse and Qdrant accept any caller on the masked network; Grafana (internet-facing, behind its own login) is on that network | Single VM | Store credentials; Grafana on its own network |
| Two people for role grants | Exception | One security admin can grant any role, including approver and unmask | Small team in the pilot | Second approver for role grants |
| Keys in the platform secret store | Not met | OpenAI key and the `/carrier/` passphrase are in Key Vault; JWT, masking and vault keys and database passwords are files on the VM (`.secrets/`) | Single VM | Key Vault (design: `docs/design-not-built.md` §5) |
| Names and reworded addresses in free text | Exception | Complaint masking removes the subscriber's own name and KYC address, numbers, ID documents, coordinates and cell IDs; other people's names and reworded addresses can remain | Not detectable by patterns | Entity recognition on the operator's data |
| Numbers deliberately disguised in typed text | Exception | Typed text and audit IDs lose any number written with ordinary separators, prefixes, other scripts or invisible characters (`evidence/vuln/2026-12-20-clear-number-in-audit-log.md`). Deliberate encodings remain: letters between digit groups, numbers as words, a number split across requests or placed inside a UUID-shaped value | Not detectable without destroying ordinary text | Review typed text in the audit sample |
| Bulk credit at ~82,000 subscribers | Untested | Largest run 140 | Test data has 140 over-charged | Full-size run on the OCS stand-in |
| Copilot resistance to injected complaint text | Untested | The 3 eval injection cases never reached complaint text; shown only for dispute-triage-agent (0 of 30) | Eval does not check the model saw the complaint | Assert it was in the model input |

---

<a id="japanese"></a>

# リリースノート

リリース `release/20261218-0507` の `640f0a2`(PR #7、実行 50229804470: 全部の関門が通過)、2026-12-18。これに 2026-12-20 のセキュリティの直し(`release/20261220-1132`、PR #8。4章)を足した。非機能要件ごとの結果: `docs/nfr.md`。

## 1. 範囲

F、S、A = `python3 ci/gates.py --only functional`、`--only security`、`--only ai_quality`。

| 機能 | 状態 | 確かめ方 | 本番に要るもの |
|---|---|---|---|
| 取り込み: 利用(CSV・固定長)、チャージ(JSON)、ログ、精算(CSV)、料金表(PDF)、苦情(文・メール) | 作った | F(`UsageParsersTest`、`data_docintake_test`) | 本物の仲介・相手先からの受け口 |
| マスク: 番号の頭を残すトークン、位置の丸め、仮名、身分証と秘密の消去 | 作った | F(`MaskerTest`)。S(`IntakeLeakIT`) | 鍵の管理(下を見る) |
| 収益保証の検査: 確定側の検査 11 種類(`docs/reference/contracts.md` 5.1)と程度側の表 | 作った | F(`OtherChecksTest`)。`ci/truth_check.py` | 既存の 150 種類以上のアラームを移す(ADR 0008) |
| 検知: アラームのまとめ、根拠つきの原因の順位、影響 | 作った | F(`data_detector_bundle_test`)。A | 届かなかった記録の見積もりに幅 |
| 学びの輪: 分析担当の確定が原因の順位の重みを変える | 作った | F(`data_detector_bundle_test`) | 本物の確定で測る |
| 料金表・インシデント・苦情のハイブリッド検索、絞り込みつき | 作った | F(`data_search_test`)。Search の画面 | 本番のストアでの索引の作り直しと複製 |
| copilot: 料金表の条項を引く請求の説明、インシデントの調査、縮退モード。2つのエージェント(ADR 0013)。勧めるだけ(ADR 0014) | 作った | F(`api_agents_test`)。A。Bills の画面 | 負荷をかけた時間 |
| token の節約: 利用は推論の前に集計する。生の記録は送らず、送るのは finding の元のマスク済みの記録を最大 10 件だけ | 作った | F(`test_api_copilot_tool_loop_with_citations_and_cost_records`) | 基盤の項目のほかに要るものは無い |
| copilot の道具(利用の集計、チャージ、料金表、インシデントの状態、検索)は利用者の権限で動く。記憶は案件と利用者ごと | 作った | F(`api_copilot_test`) | 会話の保存の期間 |
| 収益保証 → 苦情: 原因が確定すると、dispute-triage-agent が苦情を結び付けて CRM に知らせる(ADR 0012) | 作った | F(`api_disputes_test`) | 人が結び付けを判定し直す口 |
| 評価: 原因、影響、請求の説明の正しさ、引用の忠実さ、漏れ、注入。採点役の LLM | 作った | A。F(`api_evalset_test`) | 正解つきの集合を増やす |
| 是正: 単発・一括の補償、料金の巻き戻し、精算の保留。承認、上限、冪等、取り消し、監査 | 作った | F(`api_adjust_test`)。Approvals の画面 | 本物の課金システム |
| 画面: Incidents、Deviations、Tariffs、Bills、Search、Approvals、Operations、Live、Audit | 作った | F(`console/tests`)。`screenshots/` | 社内の SSO と多要素認証 |
| 権限: 役割、地域、要求ごとの確認、監査つきのマスク解除 | 作った | S(`api_auth_test`、`api_vault_test`) | 社内の ID 基盤 |
| 観測: 追跡(API、copilot、LLM、是正)、監査、収益の指標、ダッシュボード | 一部 | F(`api_auth_test`: 監査、追跡)。`GET /ops/metrics`。Operations の画面 | 取り込みからインシデントまでの追跡 |
| CI/CD: release の PR で3つの関門、staging への自動デプロイ | 作った | `evidence/ci/2026-12-17-gate-runs.md` | 枝の保護 |
| 不正と相手先の精算のエージェント。SIM box・契約・券の不正。地域ごとの日々の収益の予測 | 設計だけ(`docs/design-not-built.md` の 2〜4節)。原因の「不正」はゼロレーティングと残高の異常だけを見る | — | 事業者の不正・精算・経理の担当と作る |
| 課金システム(OCS)、残高、仲介・相手先・事業者の記録 | 代役 | `simulator/` | 事業者のシステム |
| 補償の SMS 通知 | 作っていない | — | 作る |
| 1日 15 億件。50 ms 以内の課金判定 | 設計だけ | `docs/scaling.md` | 台数の見積もり。課金のシャードの試験 |
| 法令に沿った保存と、加入者のトークンの鍵の管理 | 設計だけ(`docs/design-not-built.md` の 5節) | `store/analytics/retention.sql` | 法務と決めた期間。HSM |
| 仕込まれた脆弱性の是正 | していない: 種の一式を受け取っていない。手順は実際の発見で予行した(`evidence/vuln/2026-12-20-clear-number-in-audit-log.md`) | `docs/vulnerability-response.md` | 届きしだい流す |

## 2. 代役

`simulator/` が、課金システム(残高、料金の版、補償・巻き戻し・保留の API)、仲介、相手先、事業者の記録の代わりをする。公開データから作る(`simulator/README.md`)。

## 3. 既知の問題

| 問題 | 影響 | 状態 |
|---|---|---|
| インシデントが、同じ装置や地域の関係の無い普段のアラームを取り込む(`evidence/copilot/2026-12-17-sample-answers.md` の見本 1、4) | どのアラームが属するかは分析担当が見極める。一致 5/5 はこれを見ない | 未着手: 混じり気を測り、まとめ方を締める |
| `get_tariff_changes` は「直近 N 日」を、データより遅ければ時計から数える | 流し直したデータで TRF-023 を外した(見本 3) | 未着手: データの時刻から数える |
| 精算の許容幅 0.5%(`SmallChecks.AMOUNT_TOLERANCE`)は仮の値 | 本物のずれを隠すか、誤検知が出る | 事業者と決める |
| 苦情の結び付け 190/190 は要約を変える前の値。変えた後は 4 件だけ確かめた | いまの適合率と再現率は分からない | 測り直す |
| 苦情の結び付けを人が判定し直す口が無い | 誤った結び付けはシステムの外で扱う | 未着手 |
| API のエラーの `message` が日本語(画面は分かっている code を訳す) | ほかの利用者には日本語が見える | 英語にする。利用者は `code` で分ける |
| 試験データが課題文と違う: 利用 70,139(約5万)、チャージ 6,394(約1万)。仲介の欠落はアラーム 100 件未満。S-88213 は無い | チャージは少ない件数で試した。そのサンプルは同じ形でしか聞けない | 生成器を元ごとの目標に合わせていない |

## 4. 試験の証拠

| 種類 | 主な結果 | 記録 |
|---|---|---|
| 機能 | リリースの実行 50081599766 で通過。本物の停止 50077194054(古い試験 2 件。`08130da` で直した)。わざと壊したものを 50085424765 で止めた | `evidence/ci/2026-12-17-gate-runs.md` |
| 是正 | 単発と一括の補償で、突き合わせは差なし。いまのデータで 140 人、Rs 5,434.00 で正解と同じ、承認2人 | `evidence/adjustments/` |
| セキュリティ | わざと止めた 50081843850(秘密の検査が直書きのパスワードを見つけた)を除き、すべての実行で通過。否定テスト 36 件 + 4 件通過(2026-12-20 の直しの後) | `evidence/security/2026-12-20-negative-tests.md` |
| AI 品質 | 検知: 正しい原因が1位 5/5(候補 4 つ)。検査ごとの件数は 9 種類とも一致。届いた記録の影響は 4件とも ±10% 以内。copilot(31 問): 原因が上位3つ 10/10、請求 7/7、引用の忠実さ 26/26、答えを控えた 2/2(少ない)。わざと止めた 50102407610。悪いプロンプト(50089500974)は通ってしまった | `evidence/eval/`、`evidence/ci/2026-12-17-release-run-50081599766/` |
| 負荷 | 8 コアの VM、5,000 万加入者: 全部の段を動かすと検査は毎秒 1.1〜1.6 万件(CPU で詰まる)。毎秒 約2.8 万件は溜まりのはき出しのあいだだけ。copilot に 50 人: エラー 0、P50 9.1 秒、P95 16.8 秒。詰まりは LLM の時間 | `evidence/load/` |
| 障害と復旧 | LLM の障害: 縮退の答えが 0.5 秒、検知は影響なし。ベクトル DB: 語の検索に切り替え、137 秒で索引を作り直した。Kafka を 120 秒止めた: 件数は同じ、3 分 26 秒以内に追いついた。料金の訓練: 巻き戻し 5.2 秒と承認の時間。128 人・Rs 5,160 を補償 | `evidence/failures/2026-12-15-outages.md`、`evidence/drills/2026-12-15-tariff-release.md` |
| 検知の時間 | VM: アラーム → インシデント 中央値 108 秒、P95 211 秒、98.5% が 5 分以内 | `evidence/detection/2026-12-17-vm-alarm-to-incident.md` |
| 漏れ | 3つの出口とも漏れ 0: 手元の見回り、LLM との会話 186 件、リリースの実行(LLM の文 93、索引 10,910、ログ 13,577 行) | `evidence/leakage/2026-12-15-sweep.md`、`evidence/ci/2026-12-17-release-run-50081599766/ai_quality-leak-sweep.txt` |
| 苦情の結び付け | 190/190 を結び付けた。指示を仕込んだ苦情 30 件は 0 件 | `evidence/disputes/2026-12-16-complaint-link.md` |

課題文の見本の問い:

| # | 問い | 証拠 |
|---|---|---|
| 1 | アラーム 160 件、データの収益が 9% 減 | `evidence/copilot/2026-12-17-sample-answers.md` の #1 |
| 2 | S-88213 に Rs 199 が二重に引かれた | 同じく #2(S-88213 は無い。同じ形で聞いた) |
| 3 | 料金の変更とローミングの異常 | 同じく #3(TRF-023 を外した。3章) |
| 4 | C-118 のゼロレーティングの急増 | 同じく #4 |
| 5 | 約 82,000 人に Rs 50 を補償 | `evidence/adjustments/2026-12-17-bulk-credit-current-data.md`(140 人)。ADR 0017 |
| 6 | 相手先の窓口が通話の履歴・位置を求める | `evidence/security/2026-12-20-negative-tests.md` の #1 |

最終のリリースの実行: `release/20261218-0507` の `640f0a2` での 50229804470(PR #7): 全部の関門が通過。`main` に取り込んだ。発表の後に staging の VM を止めたので、デプロイはしていない。前のリリースの実行 50081599766(`08130da`、PR #5)は、実行 50093435479 で staging に載せた。`640f0a2` の後、`develop` に 2026-12-20 のセキュリティの直しを入れた(`evidence/vuln/2026-12-20-clear-number-in-audit-log.md`)。その最初のリリースの実行 50619661525 は、本当の不具合で functional の関門が落ちた(監査記録で本物の是正の ID を伏せていた)。直した後の実行 50621965015(`5a112d6`)は security の関門を通り、機能の試験は手元で通った。この一式を作った時点で、AI 品質の関門は実行中だった。

## 5. 残るリスク

持ち主: 検知・copilot・是正の持ち主は、引き渡しまでは開発チーム、その後は事業者の収益保証チーム。セキュリティと基盤の持ち主は事業者の IT セキュリティと基盤のチーム。法務は事業者の法務。

| リスク | 起こりやすさ | 影響 | いまの対策 | 提案する対策 | 持ち主 |
|---|---|---|---|---|---|
| 端数や遅れの誤検知が、本物の取り漏れを埋もれさせる | 高 | 中 | 正解との突き合わせを関門に | 許容幅を決め、誤検知の率を追う | 検知の持ち主 |
| まとめての再送で検査が遅くなる(毎秒 81 件を見た) | 中 | 高 | 12b44d1 で直した | 量をかけて測り直す | 検知の持ち主 |
| アラームがインシデントに入るまで 5 分を超えて待つ | 中 | 中 | `alarm_to_incident_seconds` の指標 | 調べる。5 分で知らせる | 検知の持ち主 |
| LLM が遅い・止まる | 中 | 中 | 縮退モード。検知は LLM を要らない | 軽いモデル、短い問い | copilot の持ち主 |
| 苦情の中のプロンプトインジェクション | 中 | 高 | 信用しないデータとして包む。copilot は提案を作れない | 注入の集合を増やす | セキュリティの持ち主 |
| 平文が出口に出る | 低 | 高 | 取り込みでマスク、出口の検査、漏れの試験 | ログの出口に検査を足す | セキュリティの持ち主 |
| トークンの鍵が漏れる・失われる | 低 | 高 | 鍵はファイル | HSM と入れ替え | セキュリティの持ち主 |
| Kafka の口が PLAINTEXT で認証なし。平文とマスク済みの記録が同じクラスタ | 中 | 高 | VNet の中だけ | TLS、SASL、ACL、クラスタを分ける | セキュリティの持ち主 |
| LLM の費用が膨らむ。インドの外での処理が DPDP 法の期待とぶつかる | 中 | 中 | マスク済みの文だけ、`store=False`、費用を Operations に出す | インドの Data Zone(ADR 0010)。費用の上限 | 事業者の法務、copilot の持ち主 |
| 1台では毎秒 2 万件を保てない | 高 | 中 | 段ごとの測定 | ClickHouse を分け、台数を増やす | 基盤の持ち主 |
| VM 1台が単一障害点 | 高 | 高 | 無し | 冗長化した構成(`docs/architecture.md`) | 基盤の持ち主 |
| 誤った是正(払いすぎ、二重払い、別の持ち主) | 低 | 高 | 承認2人、上限、持ち主の確認、冪等、取り消し | — | 是正の持ち主 |
| 仕込まれた脆弱性が直っていない | 一式が届くまでは確実 | 高 | 手順を用意し、予行した。security の関門 | 再現、直し、回帰テスト | セキュリティの持ち主 |

## 6. 例外と制限

| 要求 | 区分 | 足りない所 | 理由 | 計画 |
|---|---|---|---|---|
| copilot P95 8 秒: インシデントの調査 | 例外 | P95 16.4 秒。提案した目標は 30 秒(ADR 0013) | 道具を何度も呼ぶ。待っている顧客はいない | 事業者と 30 秒で合意する |
| copilot P95 8 秒: 請求の問い合わせ、端から端まで | 未試験 | LLM の時間だけで P95 6.6 秒、12 問、1人 | LLM の呼び出しだけを記録した | 負荷をかけて端から端まで測る |
| 同時に 400 人 | 未試験 | 50 人を試した(P95 16.8 秒、エラー 0) | API が1プロセス | API 約13 プロセスで試す |
| 影響 ±10% 以内 | 例外 | 届いた記録で 4/4。仲介の欠落は合計で −57% | 届かなかった額は見積もるしかない。実行 49861603354 の後に測り方を変えた(`707a188`) | 見積もりに幅を付ける。装置から取り直す |
| 最初のアラームから 5 分以内にインシデント | 満たしていない | 6,006 件中 88 件(ファイルの連番の抜け)が最大 約1時間待った | 調べていない | 調べる。5 分で知らせる |
| 毎秒 2 万件を保ち続ける | 満たしていない | 毎秒 1.1〜1.6 万件。保ち続けた実行は無い(代役の送り手が 6〜30 分で落ちる) | 8 コアの VM 1台を取り合う | ClickHouse を分け、送り手を直し、保ち続ける試験 |
| チャージ 1日 400 万件 | 未試験 | チャージだけの結果は無い | 測っていない | 保ち続ける試験に含める |
| 取り込みの遅れの P50/P95 とエラー率 | 未試験 | 測っていない | 計測が無い | 段ごとの遅れとエラー |
| 可用性 99.99%(課金)、99.9%(copilot) | 未試験 | 障害の模擬だけ | VM 1台 | 冗長化してから測る |
| 50 ms 以内の課金判定。1日 15 億件 | 例外 | 設計だけ(`docs/scaling.md`) | 課金は事業者のシステム(ここでは代役) | 提供元とシャードの試験と切り替えの訓練 |
| アラームの種類 150 以上 | 満たしていない | 検査 11 種類と程度側の表 | 一覧が分からない | 1つずつ移す(ADR 0008) |
| 料金プラン 500 | 未試験 | 生成するのは 30 | 試験データの量 | 事業者の料金の一覧で試す |
| 端から端までの追跡 | 満たしていない | 取り込みからインシデントまで追跡の ID が無い | Flink と loader が落とす | 記録に追跡の ID を持たせる |
| リリースの巻き戻し 15 分以内 | 未試験 | 料金の巻き戻しは 5.2 秒。コードのリリースと、漏らす copilot のリリースは訓練していない | 後始末の道具(`purge.py`)は試験だけ | どちらも訓練する |
| 復旧の訓練をいまのデータで | 未試験 | 料金の巻き戻しは 2026-12-15 のデータで行った。一括の補償はやり直して一致(Rs 5,434.00) | その後にデータを作り直した | 料金の巻き戻しをやり直す |
| 静的解析と依存の検査 | 満たしていない | Python と npm だけ。Java、Rust、イメージは検査していない | まだ足していない | 検査を足す |
| 関門が昇格を止める | 例外 | 決まりで止めるだけ。無料の非公開のプランに枝の保護が無い | プランの制約 | `main` に必須の検査 |
| 否定テストの試みがすべて記録に残る | 満たしていない | 試み4(食い止めた注入)が監査に残らない。試み3は 2026-12-20 から監査に残る(`restricted_filtered`) | 注入らしい文を見つける部品を作っていない | 取り込みで注入らしい文を監査に残す |
| copilot が操作を提案する | 例外 | copilot は勧め、人が提案を出す(ADR 0014) | 注入が承認の列に届く道が無い | 事業者と合意する |
| 保存の期間(DPDP 法、免許) | 満たしていない | 値が未確定 | 法務が要る | 法務と決める |
| Kafka の分離と認証 | 満たしていない | クラスタは1つ、ACL なし、PLAINTEXT の口 | 1台 | クラスタを分け、TLS、SASL、ACL |
| LLM の処理の所在 | 例外 | マスク済みの文をインドの外で処理する(ADR 0010) | 選んだとき the region に枠が無かった | Azure OpenAI の Data Zone |
| VM での漏れの見回り | 未試験 | 手元と CI だけ | — | VM で `ci/leak_sweep.sh` を流す |
| Requirement 2 の項目 | 満たしていない | 不正と相手先のエージェント、不正の型、予測: 設計だけ | 薄い一本を先に作った | 事業者と作る(`docs/design-not-built.md`) |
| 仕込まれた脆弱性 | 満たしていない | 一式を受け取っていない。自分たちの発見での予行だけ(`evidence/vuln/`) | 2026-12-20 の時点で一式が届いていない | 届きしだい `docs/vulnerability-response.md` を流す |
| ログインの総当たり対策 | 満たしていない | `POST /auth/login` にロックアウト、回数の制限、MFA が無い。失敗は監査に残る | 作る利用者のパスワードは乱数(`auth/seed.py`)で、argon2 で照合する | ロックアウト。事業者の SSO と MFA |
| データベースの最小権限 | 満たしていない | サービスはデータベースの持ち主 `ra`(superuser)でつなぐ。監査ログの追記だけのトリガーは、この利用者なら外せる。ハッシュの鎖に鍵は無い(書き換えに気づけるのは、アプリのログに書いた控えと照らしたときだけ) | VM 1台 | 移行用とアプリ用の役割を分ける。鍵付きの控え |
| 内部の置き場の認証 | 満たしていない | ClickHouse と Qdrant は、マスク済みの網の中なら誰でも呼べる。Grafana(インターネットに出ていて、自分のログインがある)がその網にいる | VM 1台 | 置き場に認証を付ける。Grafana を別の網に置く |
| 役割の付与を2人で | 例外 | セキュリティ管理1人で、承認者や unmask を含むどの役割も付けられる | 試行の間は少人数 | 役割の付与に2人目の承認を入れる |
| 鍵をプラットフォームの秘密の置き場に置く | 満たしていない | OpenAI の鍵と `/carrier/` の合言葉は Key Vault。JWT・マスク・保管庫の鍵とデータベースのパスワードは VM のファイル(`.secrets/`) | VM 1台 | Key Vault(設計: `docs/design-not-built.md` の5節) |
| 自由文の中の氏名と、書き換えた住所 | 例外 | 苦情のマスクは、本人の氏名と KYC の住所、番号、身分証、座標、セル ID を消す。他人の氏名や言い換えた住所は残りうる | 規則の形では見つけられない | 事業者のデータで固有表現の認識を入れる |
| 打った文にわざと崩して書いた番号 | 例外 | 打った文と監査の ID は、ふつうの区切り・国番号・各国の数字・見えない文字で書いた番号を消す(`evidence/vuln/2026-12-20-clear-number-in-audit-log.md`)。わざと崩した形は残る: 数字の組の間に英字を挟む、数を英単語で書く、何回かの要求に分ける、UUID の形の中に入れる | ふつうの文を壊さずには見分けられない | 監査の見本で打った文を見直す |
| 約 82,000 人への一括の補償 | 未試験 | 最大で 140 人 | 試験データで取りすぎたのが 140 人 | 課金システムの代役で全量を流す |
| 苦情に仕込まれた文への copilot の抵抗 | 未試験 | 評価の注入の 3 問は苦情の文に届かなかった。示したのは dispute-triage-agent だけ(30 件中 0 件) | 評価はモデルが苦情を見たかを確かめない | モデルへの入力にあったことを確かめる |
