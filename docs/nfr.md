# Non-functional requirements: results

_Japanese version below: [日本語](#japanese)_

Result per NFR in the brief, as of 2026-12-17. Design: `docs/architecture.md`, `docs/scaling.md`. Reasons and plans for every gap: `docs/release-notes.md` section 6.

| NFR | Target | Result | Status |
|---|---|---|---|
| Throughput | 20,000 usage records/s at peak (1.5 billion/day) | Checks 11,000–16,000/s with all stages on one 8-core VM; no sustained run ([night test](../evidence/load/2026-12-16-night-20k.md)) | Not met |
| Throughput | 4 million recharges/day | Not measured | Untested |
| Latency | Charging decision within 50 ms (P99) | Design only ([scaling](scaling.md)) | Exception |
| Latency | Incident within 5 min of first alarm | VM: median 108 s, P95 211 s; 98.5% within 5 min, the rest up to about 1 hour ([record](../evidence/detection/2026-12-17-vm-alarm-to-incident.md)) | Not met |
| Latency | Copilot answer within 8 s (P95) | Billing inquiries P95 6.6 s of LLM time, one user; end to end under load not measured. Investigation P95 16.4 s, proposed target 30 s ([record](../evidence/copilot/2026-12-16-recommend-only.md)) | Untested / Exception |
| Scale | 50 million subscribers | 50-million-subscriber world replayed on the VM ([checks](../evidence/load/2026-12-15-checks-vm-20k.md)) | Met |
| Scale | 150+ control alarm types | 11 definite checks plus deviation tables (ADR 0008) | Not met |
| Scale | 500 tariff plans | 30 generated | Untested |
| Scale | 400 concurrent users | 50 users: 0 errors, P95 16.8 s ([record](../evidence/load/2026-12-16-copilot-50.md)) | Untested |
| Availability | Charging 99.99%, copilot 99.9% | Outage simulations only; uptime not measured ([outages](../evidence/failures/2026-12-15-outages.md)) | Untested |
| Availability | Charging never depends on the LLM | Charging is outside this system; detection uses no LLM and ran through an LLM outage ([outages](../evidence/failures/2026-12-15-outages.md)) | Met |
| Security | No clear identifiers or precise locations in prompts, embeddings, logs | 0 seeded values at all three exits in the final release run 50229804470 ([sweep](../evidence/ci/2026-12-18-release-run-50229804470/ai_quality-leak-sweep.txt)); not swept on the VM | Met (VM untested) |
| Security | RBAC; approved and audited adjustments | Negative tests pass; attempts 3 and 4 are not audited ([record](../evidence/security/2026-12-17-negative-tests.md)) | Partial |
| Compliance | DPDP Act, licence retention, audit trail | Audit chain built; retention values not set | Not met |
| Reliability | No lost or double-counted usage | Kafka stopped 120 s: same counts per check ([outages](../evidence/failures/2026-12-15-outages.md)) | Met |
| Reliability | Idempotent bulk adjustments | Tested (`api_adjust_test`) | Met |
| Accuracy | Root cause in top 3 for ≥70% of incidents | Top 3: 5/5; ranked first 5/5 (only 4 candidate causes); development data ([detector](../evidence/eval/2026-12-16-detector.md)) | Met |
| Accuracy | Impact within 10% of ground truth | 4/4 on arrived records; mediation loss −57% on the total ([impact](../evidence/eval/2026-12-17-impact-arrived/)) | Exception |
| Recoverability | Tariff or release rollback within 15 min, verified | Tariff rollback 5.2 s plus approvals on 2026-12-15 data ([drill](../evidence/drills/2026-12-15-tariff-release.md)); not re-run on current data; release rollback not drilled | Partial (rest Untested) |
| Observability | Traces, audit events, revenue metrics, dashboards | Audit, metrics and dashboards built; no trace from intake to incident | Partial |

---

<a id="japanese"></a>

# 非機能要件の結果

課題文の非機能要件ごとの結果。2026-12-17 時点。設計: `docs/architecture.md`、`docs/scaling.md`。足りない所の理由と計画は、すべて `docs/release-notes.md` の 6章。

| 非機能要件 | 目標 | 結果 | 状態 |
|---|---|---|---|
| 処理量 | 山で毎秒 2 万件の利用記録(1日 15 億件) | 8 コアの VM 1台で全部の段を動かすと、検査は毎秒 1.1〜1.6 万件。保ち続けた実行は無い([夜間の試験](../evidence/load/2026-12-16-night-20k.md)) | 満たしていない |
| 処理量 | チャージ 1日 400 万件 | 測っていない | 未試験 |
| 時間 | 課金判定 50 ms 以内(P99) | 設計だけ([規模](scaling.md)) | 例外 |
| 時間 | 最初のアラームから 5 分以内にインシデント | VM: 中央値 108 秒、P95 211 秒。98.5% が 5 分以内、残りは最大 約1時間([記録](../evidence/detection/2026-12-17-vm-alarm-to-incident.md)) | 満たしていない |
| 時間 | copilot の答え 8 秒以内(P95) | 請求の問い合わせは LLM の時間で P95 6.6 秒、1人。負荷をかけた端から端までは未測定。調査は P95 16.4 秒、提案した目標は 30 秒([記録](../evidence/copilot/2026-12-16-recommend-only.md)) | 未試験 / 例外 |
| 規模 | 5,000 万加入者 | 5,000 万加入者の世界を VM で流した([検査](../evidence/load/2026-12-15-checks-vm-20k.md)) | 満たした |
| 規模 | アラームの種類 150 以上 | 確定側の検査 11 種類と程度側の表(ADR 0008) | 満たしていない |
| 規模 | 料金プラン 500 | 生成するのは 30 | 未試験 |
| 規模 | 同時に 400 人 | 50 人: エラー 0、P95 16.8 秒([記録](../evidence/load/2026-12-16-copilot-50.md)) | 未試験 |
| 可用性 | 課金 99.99%、copilot 99.9% | 障害の模擬だけ。稼働率は測っていない([障害](../evidence/failures/2026-12-15-outages.md)) | 未試験 |
| 可用性 | 課金は LLM に依存しない | 課金はこのシステムの外。検知は LLM を使わず、LLM の障害のあいだも動いた([障害](../evidence/failures/2026-12-15-outages.md)) | 満たした |
| セキュリティ | プロンプト・埋め込み・ログに平文の識別子や正確な位置を出さない | 最終のリリースの実行 50229804470 で、3つの出口とも仕込んだ値は 0 件([見回り](../evidence/ci/2026-12-18-release-run-50229804470/ai_quality-leak-sweep.txt))。VM では見回っていない | 満たした(VM は未試験) |
| セキュリティ | RBAC。承認と監査のある是正 | 否定テストは通る。試み3と4は監査に残らない([記録](../evidence/security/2026-12-17-negative-tests.md)) | 一部 |
| 法令 | DPDP 法、免許による保存、監査の記録 | 監査の鎖は作った。保存の期間の値は未確定 | 満たしていない |
| 信頼性 | 利用を落とさず二重に数えない | Kafka を 120 秒止めても検査ごとの件数は同じ([障害](../evidence/failures/2026-12-15-outages.md)) | 満たした |
| 信頼性 | 一括の是正は冪等 | 試験した(`api_adjust_test`) | 満たした |
| 正確さ | インシデントの 70% 以上で原因が上位3位 | 上位3位: 5/5。1位: 5/5(原因の候補は 4 つだけ)。開発に使ったデータ([検知](../evidence/eval/2026-12-16-detector.md)) | 満たした |
| 正確さ | 影響が正解の 10% 以内 | 届いた記録で 4/4。仲介の欠落は合計で −57%([影響](../evidence/eval/2026-12-17-impact-arrived/)) | 例外 |
| 復旧 | 料金かリリースの巻き戻しを 15 分以内に、確かめつきで | 料金の巻き戻しは 2026-12-15 のデータで 5.2 秒と承認の時間([訓練](../evidence/drills/2026-12-15-tariff-release.md))。いまのデータでは流し直していない。リリースの巻き戻しは訓練していない | 一部(残りは未試験) |
| 観測 | 追跡、監査の出来事、収益の指標、ダッシュボード | 監査・指標・ダッシュボードは作った。取り込みからインシデントまでの追跡が無い | 一部 |
