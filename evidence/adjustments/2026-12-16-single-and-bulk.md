# 単発と一括の補償を、動いている環境で通しで動かした(2026-12-16)

課題文: 「承認、上限の確かめ、監査の記録つきの是正の流れを、単発と一括の両方で」。環境は Claude のクラウドのコンテナの compose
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
