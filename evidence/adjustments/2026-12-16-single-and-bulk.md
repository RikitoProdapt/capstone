# Single and bulk credits run end to end on a live environment (2026-12-16)

_Japanese version below: [日本語](#japanese)_

> **Note on the data version (added 2026-12-17).** Both runs used data made by the test-data generator as of 2026-12-15 (the bulk run is the 2026-12-15 drill; the single run's incident ID carries the same date). "Matches the ground truth" means the ground-truth table of that data. The generator has changed since; on current data the ground truth for INC-GT-1 is Rs 5,434 (`evidence/eval/2026-12-16-detector.md`), not Rs 5,160. The runs have not been repeated on current data, so they are not claimed to match the current ground truth. A separate bulk credit was run on current data on 2026-12-17: 140 subscribers, Rs 5,434.00, equal to the current ground truth of INC-GT-1, two approvals, reconciled clean (`evidence/adjustments/2026-12-17-bulk-credit-current-data.md`). The single credit has not been repeated on current data.

Requirement (from the brief): "The adjustment workflow with approval, limit validation and audit log, for a single and a bulk adjustment." Environment: Docker Compose in the development container
(default volume of `ci/stack_up.sh`). All operations went through the API, as users with the same roles as on the screens.

## Bulk (credit for a tariff error)
Done inside the recovery drill (`evidence/drills/2026-12-15-tariff-release.md`): 128 subscribers, Rs 5,160 (matches the ground truth). Two people, operations and finance, approved;
all 128 were sent, and each paid amount was reconciled one by one against the online charging system (OCS) records (clean).

## Single (credit for a duplicate charge)
- Subscriber `76XX-CIRCLE22-SUB_ISPJJD3K5YAC` (one subscriber in the duplicate-charge ground truth INC-GT-3. Ground-truth over-charge Rs 199. Same shape as sample question 2 in the brief).
- analyst1 proposed a single credit of Rs 199 (evidence: incident INC-20261215-43038416). Required approval: one person, from either operations or finance.
- ops1 approved → the executor sent it to the OCS stub → reconciliation: requested 199.00 = paid 199.00 (clean).
- Audit trail: adjustment_proposed (analyst1) → approval_granted (ops1) → adjustment_batch_executed → adjustment_executed →
  adjustment_reconciled (system:executor).

Limits, the ban on requesters approving their own proposals, the second approval, idempotency and cancellation are covered by tests (`services/tests/api_adjust_test.py`, run in the gates).

---

<a id="japanese"></a>

# 単発と一括の補償を、動いている環境で通しで動かした(2026-12-16)

> **データの版についての注(2026-12-17 に追記)。** どちらも、2026-12-15 時点の試験用データの生成で作ったデータで行った(一括は 2026-12-15 の訓練。単発のインシデントの ID も同じ日付)。「正解と一致」は、そのデータの正解の表との一致のこと。生成はその後に変わっていて、今のデータでは INC-GT-1 の正解は Rs 5,160 ではなく Rs 5,434(`evidence/eval/2026-12-16-detector.md`)。今のデータではやり直していないので、今の正解と一致するとは言わない。別に 2026-12-17 に、今のデータで一括の補償を通した: 140 人、Rs 5,434.00 で今の INC-GT-1 の正解と同じ、承認2人、突き合わせは差なし(`evidence/adjustments/2026-12-17-bulk-credit-current-data.md`)。単発の補償は今のデータではやり直していない。

求められていること(課題文より。原文は英語の部分に引く): 承認、上限の確かめ、監査の記録つきの是正の流れを、単発と一括の両方で。環境は開発用のコンテナの Docker Compose
(`ci/stack_up.sh` の既定の量)。操作は API で、画面と同じ役割の利用者で行った。

## 一括(料金の誤りの補償)
復旧の訓練の中で行った(`evidence/drills/2026-12-15-tariff-release.md`): 128 人、Rs 5,160(正解と一致)。運用と財務の2人が承認し、
128 件すべて送って、払った額を課金システムの記録と1件ずつ突き合わせた(clean)。

## 単発(二重課金の補償)
- 加入者 `76XX-CIRCLE22-SUB_ISPJJD3K5YAC`(二重課金の正解 INC-GT-3 の1人。正解の取りすぎ Rs 199。課題文のサンプル問い2と同じ形)。
- analyst1 が単発の補償 Rs 199 を提案(根拠: インシデント INC-20261215-43038416)。要る承認は運用か財務のどちらか1人。
- ops1 が承認 → 実行役が課金システムの代役に送る → 突き合わせ: 求めた額 199.00 = 払った額 199.00(clean)。
- 監査の記録: adjustment_proposed(analyst1)→ approval_granted(ops1)→ adjustment_batch_executed → adjustment_executed →
  adjustment_reconciled(system:executor)。

上限、申請者の自己承認の禁止、2人目の承認、冪等、取り消しは試験(`services/tests/api_adjust_test.py`、関門で回る)。
