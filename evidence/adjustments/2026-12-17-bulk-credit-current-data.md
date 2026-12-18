# Bulk credit on the current data set (2026-12-17)

_Japanese version below: [日本語](#japanese)_

A bulk credit run end to end on the data every evaluation uses (seed 7, `--peak-rate 0.1`), because the 2026-12-15 drill data is out of date. Result: 140 subscribers credited ₹5,434.00, equal to the INC-GT-1 ground truth (`evidence/eval/2026-12-16-detector.md`), after two approvals; reconciled clean.

## Conditions
- Fresh clone at `f166d8c`, started with `ci/stack_up.sh` only, in the development container. `ci/truth_check.py` matched the ground truth for all 9 check types with cases.
- Driven through the API (`POST /adjustments`, `POST /adjustments/{id}/approve`), the calls the screens make. Screens of the same run: `screenshots/03-incident-detail.png`, `07-approvals-pending.png`, `08-approvals-reconciled.png`, `10-trace.png`.

## Audit records (trace `92fb439e399552a93cd25ea2dcf22707` for approval and execution)
| # | Time (UTC) | Actor | Event | Detail |
|---|---|---|---|---|
| 4 | 14:30:39.264 | analyst1 | `incident_confirmed` | `INC-20261217-2F5ECB62` (rating mismatch on `TRF-023`, the labelled INC-GT-1): `tariff`, the top-ranked cause |
| 5 | 14:30:39.337 | analyst1 | `adjustment_proposed` | credit, bulk, `overcharged` (each subscriber's over-charge), 140 subscribers, ₹5,434.00; needs `approver_ops` and `approver_finance` |
| 10 | 14:31:16.388 | ops1 | `approval_granted` | as `approver_ops`; still missing `approver_finance` |
| 12 | 14:31:16.515 | fin1 | `approval_granted` | as `approver_finance`; nothing missing |
| 13 | 14:31:17.246 | system:executor | `adjustment_batch_executed` | 140 done, 0 failed, batch 0 |
| 14 | 14:31:17.273 | system:executor | `adjustment_executed` | 140 done |
| 15 | 14:31:17.725 | system:executor | `adjustment_reconciled` | clean: 140 of 140, 0 held, 0 failed, 0 mismatched; ₹5,434.00 requested and credited |

- Proposal to reconciliation: 38 s. The script gave both approvals about 37 s after the proposal; execution and reconciliation took under 1 s.
- Rollback plan recorded with the proposal: "Reverse each credit by its OCS credit id if the refund was wrong". The reversal was not run.

---

<a id="japanese"></a>

# 今のデータでの一括の補償(2026-12-17)

2026-12-15 の訓練のデータは古くなったので、すべての評価が使うデータ(種 7、`--peak-rate 0.1`)で一括の補償を通しで動かした。結果: 2人の承認のあと、140 人に ₹5,434.00 を補償した。INC-GT-1 の正解と同じ(`evidence/eval/2026-12-16-detector.md`)で、突き合わせは差なし。

## 条件
- `f166d8c` をまっさらに複製し、開発用のコンテナで `ci/stack_up.sh` だけで起こした。`ci/truth_check.py` で、正解のある 9 種類の検査がすべて一致した。
- 流れは、画面が呼ぶのと同じ API(`POST /adjustments`、`POST /adjustments/{id}/approve`)で通した。同じ回の画面: `screenshots/03-incident-detail.png`、`07-approvals-pending.png`、`08-approvals-reconciled.png`、`10-trace.png`。

## 監査の記録(承認と実行の trace `92fb439e399552a93cd25ea2dcf22707`)
| # | 時刻(UTC) | 誰が | 出来事 | 中身 |
|---|---|---|---|---|
| 4 | 14:30:39.264 | analyst1 | `incident_confirmed` | `INC-20261217-2F5ECB62`(`TRF-023` の料金の食い違い。正解の INC-GT-1)。順位1位の原因 `tariff` を確定 |
| 5 | 14:30:39.337 | analyst1 | `adjustment_proposed` | 補償、一括、`overcharged`(加入者ごとに取りすぎた額)、140 人、₹5,434.00。`approver_ops` と `approver_finance` が要る |
| 10 | 14:31:16.388 | ops1 | `approval_granted` | `approver_ops` として。`approver_finance` がまだ |
| 12 | 14:31:16.515 | fin1 | `approval_granted` | `approver_finance` として。足りないものなし |
| 13 | 14:31:17.246 | system:executor | `adjustment_batch_executed` | 140 件済み、失敗 0、束 0 |
| 14 | 14:31:17.273 | system:executor | `adjustment_executed` | 140 件済み |
| 15 | 14:31:17.725 | system:executor | `adjustment_reconciled` | 差なし: 140 件中 140 件、保留 0、失敗 0、食い違い 0。求めた額も補償した額も ₹5,434.00 |

- 提案から突き合わせまで 38 秒。スクリプトが提案の約 37 秒後に2人の承認を出し、実行と突き合わせは 1 秒かからなかった。
- 提案に書いた戻し方: "Reverse each credit by its OCS credit id if the refund was wrong"。取り消しは流していない。
