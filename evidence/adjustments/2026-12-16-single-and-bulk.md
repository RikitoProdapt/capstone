# Single and bulk credits run end to end (2026-12-16)

_Japanese version below: [日本語](#japanese)_

Requirement: "The adjustment workflow with approval, limit validation and audit log, for a single and a bulk adjustment." Result: both ran through approval, execution and reconciliation with no difference.

> **Note on the data version (added 2026-12-17).** Both runs used the 2026-12-15 generator data; on current data INC-GT-1 is Rs 5,434, not Rs 5,160 (`evidence/eval/2026-12-16-detector.md`). The bulk credit was repeated on current data (`evidence/adjustments/2026-12-17-bulk-credit-current-data.md`); the single credit was not.

## Conditions
Docker Compose in the development container, default `ci/stack_up.sh` volume. Every step through the API, as users with the screen roles.

## Bulk (tariff-error credit)
In the recovery drill (`evidence/drills/2026-12-15-tariff-release.md`): 128 subscribers, Rs 5,160, matching that data's ground truth. Operations and finance approved; all 128 were paid, and each amount was reconciled against the online charging system (OCS) records (clean).

## Single (duplicate-charge credit)
- Subscriber `76XX-CIRCLE22-SUB_ISPJJD3K5YAC`, one of the duplicate-charge ground truth INC-GT-3 (over-charge Rs 199; the shape of the brief's sample query 2).
- analyst1 proposed a single credit of Rs 199 (evidence: incident INC-20261215-43038416). Required: one approver, operations or finance.
- ops1 approved → the executor sent it to the OCS stub → reconciled: 199.00 requested = 199.00 paid (clean).
- Audit: adjustment_proposed (analyst1) → approval_granted (ops1) → adjustment_batch_executed → adjustment_executed → adjustment_reconciled (system:executor).

Limits, no self-approval, the second approval, idempotency and cancellation are covered by `services/tests/api_adjust_test.py` in the gates.

---

<a id="japanese"></a>

# 単発と一括の補償を通しで動かした(2026-12-16)

要求:「承認、上限の確かめ、監査の記録を備えた是正の流れを、単発と一括の両方で」。結果: どちらも承認、実行、突き合わせまで通り、差は無かった。

> **データの版についての注(2026-12-17 追記)。** どちらも 2026-12-15 の生成のデータで行った。今のデータでは INC-GT-1 は Rs 5,160 ではなく Rs 5,434(`evidence/eval/2026-12-16-detector.md`)。一括は今のデータでやり直した(`evidence/adjustments/2026-12-17-bulk-credit-current-data.md`)。単発はやり直していない。

## 条件
開発用のコンテナの Docker Compose、`ci/stack_up.sh` の既定の量。手順はすべて、画面と同じ役割の利用者で API から行った。

## 一括(料金の誤りの補償)
復旧の訓練の中で行った(`evidence/drills/2026-12-15-tariff-release.md`): 128 人、Rs 5,160 で、そのデータの正解と同じ。運用と財務が承認し、128 人すべてに払い、払った額を課金システム(OCS)の記録と1件ずつ突き合わせた(差なし)。

## 単発(重複課金の補償)
- 加入者 `76XX-CIRCLE22-SUB_ISPJJD3K5YAC`。重複課金の正解 INC-GT-3 の1人(取りすぎ Rs 199。課題文の見本の問い 2 と同じ形)。
- analyst1 が単発の補償 Rs 199 を提案(根拠: インシデント INC-20261215-43038416)。要る承認は、運用か財務のどちらか1人。
- ops1 が承認 → 実行役が OCS の代役に送る → 突き合わせ: 求めた 199.00 = 払った 199.00(差なし)。
- 監査: adjustment_proposed(analyst1)→ approval_granted(ops1)→ adjustment_batch_executed → adjustment_executed → adjustment_reconciled(system:executor)。

上限、自分の提案の承認の禁止、2人目の承認、冪等、取り消しは、関門で回る `services/tests/api_adjust_test.py` で確かめている。
