# Bulk credit on the current data set (2026-12-17)

_Japanese version below: [日本語](#japanese)_

A bulk credit run end to end on the data set every evaluation uses (seed 7, `--peak-rate 0.1`), after the generator changes that made the 2026-12-15 drill data out of date.

## Conditions
- A fresh clone of the repository at commit `f166d8c` (branch for the submission), started with `ci/stack_up.sh` only, in the development container. `ci/truth_check.py` matched the ground truth for all 9 check types with cases before the run.
- The workflow was driven through the API (`POST /adjustments`, `POST /adjustments/{id}/approve`), the same calls the screens make. Screens of the same run: `screenshots/03-incident-detail.png`, `07-approvals-pending.png`, `08-approvals-reconciled.png`, `10-trace.png`.

## What happened
| Step | Who | Result |
|---|---|---|
| Confirm the cause of incident `INC-20261217-2F5ECB62` (rating mismatch on tariff `TRF-023`, the labelled tariff error INC-GT-1) | analyst1 (RA analyst) | `incident_confirmed`, cause `tariff`, the top-ranked cause |
| Propose a bulk credit, `amount_mode` `overcharged` (each subscriber gets back what they were over-charged) | analyst1 | `adjustment_proposed`: 140 subscribers, ₹5,434.00 in total; requires `approver_ops` and `approver_finance` |
| Approve | ops1 (ops approver) | `approval_granted` as `approver_ops`, still missing `approver_finance` |
| Approve | fin1 (finance approver) | `approval_granted` as `approver_finance`, nothing missing |
| Execute (one batch) | `system:executor` | `adjustment_batch_executed`: 140 done, 0 failed; `adjustment_executed` |
| Reconcile with the OCS stub | `system:executor` | `adjustment_reconciled`: clean, 140 of 140 items, 0 held, 0 failed, 0 mismatched; ₹5,434.00 requested and ₹5,434.00 credited |

- Proposal to reconciliation: 38 s (14:30:39 → 14:31:17 UTC), of which the two approvals were given by script about 37 s after the proposal. Execution and reconciliation took under 1 s after the second approval.
- The total ₹5,434.00 equals the ground-truth over-charge of INC-GT-1 for this data set (`evidence/eval/2026-12-16-detector.md`).
- Rollback plan recorded with the proposal: "Reverse each credit by its OCS credit id if the refund was wrong". The reversal was not run here (it is covered by `evidence/adjustments/2026-12-16-single-and-bulk.md` and the drill).

## Audit records (trace `92fb439e399552a93cd25ea2dcf22707` for the approval and execution)
| # | Time (UTC) | Actor | Event | Detail |
|---|---|---|---|---|
| 4 | 14:30:39.264 | analyst1 | `incident_confirmed` | confirmed `tariff`, matched the top-ranked cause |
| 5 | 14:30:39.337 | analyst1 | `adjustment_proposed` | credit, bulk, `overcharged`, 140 subscribers, ₹5,434.00 |
| 10 | 14:31:16.388 | ops1 | `approval_granted` | as `approver_ops`; still missing `approver_finance` |
| 12 | 14:31:16.515 | fin1 | `approval_granted` | as `approver_finance`; nothing missing |
| 13 | 14:31:17.246 | system:executor | `adjustment_batch_executed` | 140 done, 0 failed, batch 0 |
| 14 | 14:31:17.273 | system:executor | `adjustment_executed` | 140 done |
| 15 | 14:31:17.725 | system:executor | `adjustment_reconciled` | clean; ₹5,434.00 requested and credited |

---

<a id="japanese"></a>

# 今のデータでの一括の補償(2026-12-17)

すべての評価が使うデータ(種 7、`--peak-rate 0.1`)で、一括の補償を最初から最後まで通した。生成器が変わって 2026-12-15 の訓練のデータが古くなったため。

## 条件
- リポジトリをまっさらに複製したもの(提出用の枝、コミット `f166d8c`)を、開発用のコンテナで `ci/stack_up.sh` だけで起こした。通す前に `ci/truth_check.py` で、正解のある9種類の検査がすべて一致した。
- 流れは API(`POST /adjustments`、`POST /adjustments/{id}/approve`)で通した。画面が呼ぶのと同じ口。同じ回の画面: `screenshots/03-incident-detail.png`、`07-approvals-pending.png`、`08-approvals-reconciled.png`、`10-trace.png`。

## 起きたこと
| 段 | 誰が | 結果 |
|---|---|---|
| インシデント `INC-20261217-2F5ECB62`(料金表 `TRF-023` の料金の食い違い。正解の料金設定の誤り INC-GT-1)の原因を確定する | analyst1(分析担当) | `incident_confirmed`、原因 `tariff`。順位が1位の原因 |
| 一括の補償を提案する。`amount_mode` は `overcharged`(加入者ごとに取りすぎた額を返す) | analyst1 | `adjustment_proposed`: 140 人、合計 ₹5,434.00。`approver_ops` と `approver_finance` が要る |
| 承認する | ops1(運用の承認者) | `approval_granted`(`approver_ops`)。`approver_finance` がまだ |
| 承認する | fin1(財務の承認者) | `approval_granted`(`approver_finance`)。足りないものなし |
| 実行する(1 回の束) | `system:executor` | `adjustment_batch_executed`: 140 件済み、失敗 0。`adjustment_executed` |
| OCS の代役と突き合わせる | `system:executor` | `adjustment_reconciled`: 一致。140 件中 140 件、保留 0、失敗 0、食い違い 0。求めた額 ₹5,434.00、補償した額 ₹5,434.00 |

- 提案から突き合わせまで 38 秒(14:30:39 → 14:31:17 UTC)。そのうち、2 人の承認はスクリプトで提案の約 37 秒後に出した。2 人目の承認から、実行と突き合わせまでは 1 秒かからなかった。
- 合計 ₹5,434.00 は、このデータの INC-GT-1 の取りすぎの正解の額と同じ(`evidence/eval/2026-12-16-detector.md`)。
- 提案に書いた戻し方: "Reverse each credit by its OCS credit id if the refund was wrong"。ここでは取り消しは流していない(`evidence/adjustments/2026-12-16-single-and-bulk.md` と訓練で扱った)。

## 監査の記録(承認と実行の trace `92fb439e399552a93cd25ea2dcf22707`)
| # | 時刻(UTC) | 誰が | 出来事 | 中身 |
|---|---|---|---|---|
| 4 | 14:30:39.264 | analyst1 | `incident_confirmed` | `tariff` を確定。順位1位の原因と一致 |
| 5 | 14:30:39.337 | analyst1 | `adjustment_proposed` | 補償、一括、`overcharged`、140 人、₹5,434.00 |
| 10 | 14:31:16.388 | ops1 | `approval_granted` | `approver_ops` として。`approver_finance` がまだ |
| 12 | 14:31:16.515 | fin1 | `approval_granted` | `approver_finance` として。足りないものなし |
| 13 | 14:31:17.246 | system:executor | `adjustment_batch_executed` | 140 件済み、失敗 0、束 0 |
| 14 | 14:31:17.273 | system:executor | `adjustment_executed` | 140 件済み |
| 15 | 14:31:17.725 | system:executor | `adjustment_reconciled` | 一致。求めた額と補償した額がどちらも ₹5,434.00 |
