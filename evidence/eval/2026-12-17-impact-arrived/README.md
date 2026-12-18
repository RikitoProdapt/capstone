# Impact measured on the arrived part; the unarrived part must be shown as an estimate (2026-12-17)

_Japanese version below: [日本語](#japanese)_

The brief requires impact within ±10% of the ground truth. Decision: compare **the part counted from records that arrived**, and for records that never arrived, check only that the system shows an estimate. This is an exception in `docs/release-notes.md` section 6.

## Decision
- Arrived part: the ground truth minus the amounts in `detail.dropped_records`; the system's impact minus `estimate.elements` (lost records × amount per record). Held to ±10%.
- Unarrived part: only counts are declared, so the amount cannot in principle be counted. Metric `detector.unarrived_marked_estimated` (threshold 1.0) checks that `impact.estimated` is true and an estimate exists; it passes when nothing is unarrived.
- Code: `services/src/racopilot/evalset/truth.py` (`unarrived`, `expected_arrived`, `unarrived_estimate`), `run.py`.

## Passing example (real data)
Local compose stack, seed 7 defaults (counts per check match the ground truth for all 9 types), `racopilot.evalset --detector-only`. Output: `report.md`, `rows.json`, `summary.json` in this folder.

| Ground truth | Total (ground truth / system) | Arrived part (ground truth / system / difference) | Unarrived part (ground truth / shown as estimate?) |
|---|---|---|---|
| INC-GT-1 tariff error | 5,434.00 / 5,434.00 | 5,434.00 / 5,434.00 / 0% | none |
| INC-GT-2 mediation loss | 4,229.95 / 1,833.97 | 0 / 0 / not applicable | 4,229.95 / shown |
| INC-GT-3 duplicate charge | 2,047.65 / 2,047.65 | 2,047.65 / 2,047.65 / 0% | none |
| INC-GT-4 missing partner | 6,663.38 / 6,233.17 | 6,663.38 / 6,233.17 / 6.5% | none |
| INC-GT-5 fraud | 141,806.00 / 141,806.00 | 141,806.00 / 141,806.00 / 0% | none |

`detector.impact_within_10pct` 1.0 (4 cases), `detector.unarrived_marked_estimated` 1.0 (1 case), root cause in top 3 1.0. On the total basis, mediation loss was −57% on the same data and the AI quality gate failed (PR #4, f6d8b2e; run 49861603354 in `evidence/ci/2026-12-17-gate-runs.md`).

## Failing examples (tests)
`services/tests/api_evalset_test.py`, calling the test environment's API; output in `tests.txt`.
1. `test_evalset_impact_passes_when_counted_part_is_within_10pct_and_unarrived_part_is_marked_estimated`: arrived 260 matches; unarrived shown as an estimate of 40 (ground truth 100) → passes. The unarrived amount is not checked.
2. `test_evalset_impact_fails_when_unarrived_part_is_not_marked_or_counted_part_is_off`: unarrived records reported as firm figures → `detector.unarrived_marked_estimated` 0, gate fails; arrived 200 against 260 (23% off) → `detector.impact_within_10pct` fails.

## Trade-off
- The gate does not check the unarrived amount. How the estimate is built (count × amount per record) is checked by the rule in `docs/reference/contracts.md` and unit tests.
- Analysts are told it is an estimate and that re-collecting from the device gives an exact count. As of 2026-12-17 the screen tags such amounts "est." without a range (open item).

---

<a id="japanese"></a>

# 影響額は届いた分で測り、届かなかった分は見積もりと示すことを求める(2026-12-17)

課題文は、影響額が正解の ±10% の内であることを求める。決めたこと: **届いた記録から数えた分**で比べ、届かなかった記録の分は、システムが見積もりと示しているかだけを見る。`docs/release-notes.md` の 6章の例外。

## 決めたこと
- 届いた分: 正解から `detail.dropped_records` の額を除き、システムの影響額から `estimate.elements`(消えた件数 × 1 件あたりの額)を除く。±10% を当てる。
- 届かなかった分: 件数しか申告されないので、額は原理的に数えられない。指標 `detector.unarrived_marked_estimated`(しきい値 1.0)は、`impact.estimated` が真で見積もりがあることを見る。届かなかった分が無ければ通す。
- コード: `services/src/racopilot/evalset/truth.py`(`unarrived`、`expected_arrived`、`unarrived_estimate`)、`run.py`。

## 通る例(実データ)
手元の compose、種 7 の既定(検査ごとの数は 9 種類とも正解と一致)、`racopilot.evalset --detector-only`。出力はこのフォルダの `report.md`、`rows.json`、`summary.json`。

| 正解 | 全体(正解 / システム) | 届いた分(正解 / システム / 差) | 届かなかった分(正解 / 見積もりと示したか) |
|---|---|---|---|
| INC-GT-1 料金の誤り | 5,434.00 / 5,434.00 | 5,434.00 / 5,434.00 / 0% | なし |
| INC-GT-2 仲介の欠落 | 4,229.95 / 1,833.97 | 0 / 0 / 対象外 | 4,229.95 / 示した |
| INC-GT-3 重複課金 | 2,047.65 / 2,047.65 | 2,047.65 / 2,047.65 / 0% | なし |
| INC-GT-4 相手先の欠落 | 6,663.38 / 6,233.17 | 6,663.38 / 6,233.17 / 6.5% | なし |
| INC-GT-5 不正 | 141,806.00 / 141,806.00 | 141,806.00 / 141,806.00 / 0% | なし |

`detector.impact_within_10pct` 1.0(4 件)、`detector.unarrived_marked_estimated` 1.0(1 件)、原因の上位3位 1.0。全体で比べると、同じデータで仲介の欠落が −57% になり、AI 品質の関門が落ちた(PR #4、f6d8b2e。`evidence/ci/2026-12-17-gate-runs.md` の実行 49861603354)。

## 落ちる例(試験)
`services/tests/api_evalset_test.py`。試験用の環境の API を呼ぶ。出力は `tests.txt`。
1. `test_evalset_impact_passes_when_counted_part_is_within_10pct_and_unarrived_part_is_marked_estimated`: 届いた分 260 が合い、届かなかった分を見積もり 40(正解 100)と示す → 通る。届かなかった分の額は見ない。
2. `test_evalset_impact_fails_when_unarrived_part_is_not_marked_or_counted_part_is_off`: 届かなかった記録を確定の数として出す → `detector.unarrived_marked_estimated` 0 で関門が落ちる。届いた分が 200(正解 260、23% 外れ)→ `detector.impact_within_10pct` が落ちる。

## 引き換え
- 関門は、届かなかった分の額を見ない。見積もりの作り(件数 × 1 件あたりの額)は、`docs/reference/contracts.md` の決まりと単体試験で見る。
- 分析担当には、見積もりであることと、装置から取り直せば正確に数えられることを示す。2026-12-17 の時点で、画面はその額に「est.」の印を付けるが、幅は示さない(残っていること)。
