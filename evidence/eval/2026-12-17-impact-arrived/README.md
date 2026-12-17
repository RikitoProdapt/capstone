# 2026-12-17 影響額の測り方を変えた: 届いた分は ±10%、届かなかった分は「見積もり」と示すか

## 決めたこと(本人の了承: 案A)
- 影響額の ±10%(要件)は、**届いた記録から数えた分**で比べる。正解とシステムの両方から、届かなかった記録の分を除く。
  - 正解の側: 正解の表の `detail.dropped_records`(届かなかった記録)の額の合計を除く。
  - システムの側: インシデントの影響の `estimate.elements`(自社の装置で消えた件数 × 1 件あたりの額)を除く。
- **届かなかった記録の分**は、件数しか申告されず額は原理的に数えられないので、±10% を当てない。代わりに、システムが
  「見積もり」と示しているか(`impact.estimated` が真で、届かなかった分の見積もりがある)を見る。指標
  `detector.unarrived_marked_estimated`、しきい値 1.0。届かなかった記録の無いデータでは、確かめる対象が無いので通す。
- コード: `services/src/racopilot/evalset/truth.py`(`unarrived`、`expected_arrived`、`unarrived_estimate`)、`run.py`。

## 通る例(実データ)
- 手元の compose のスタックを種 7 の既定の量で起こし(検査ごとの件数は 9 種類とも正解と一致)、
  `racopilot.evalset --detector-only`(LLM なし)で測った。結果は同じ場所の `report.md`、`rows.json`、`summary.json`。

| 正解 | 全体(正解 / システム) | 届いた分(正解 / システム / 差) | 届かなかった分(正解 / 見積もりと示したか) |
|---|---|---|---|
| INC-GT-1 料金の誤り | 5,434.00 / 5,434.00 | 5,434.00 / 5,434.00 / 0% | なし |
| INC-GT-2 仲介の欠落 | 4,229.95 / 1,833.97 | 0 / 0 / 対象外 | 4,229.95 / 示した |
| INC-GT-3 重複課金 | 2,047.65 / 2,047.65 | 2,047.65 / 2,047.65 / 0% | なし |
| INC-GT-4 相手先の欠落 | 6,663.38 / 6,233.17 | 6,663.38 / 6,233.17 / 6.5% | なし |
| INC-GT-5 不正 | 141,806.00 / 141,806.00 | 141,806.00 / 141,806.00 / 0% | なし |

`detector.impact_within_10pct` 1.0(4 件)、`detector.unarrived_marked_estimated` 1.0(1 件)、原因の上位3位 1.0。
前の測り方(全体で比べる)では、同じデータで仲介の欠落が −57% になり、関門 ai-quality が落ちていた(PR RikitoProdapt/capstone#4、f6d8b2e)。

## 落ちる例(試験で固定した)
`services/tests/api_evalset_test.py`。試験用の環境の API を本物どおりに呼んで測る。結果は `tests.txt`。
1. `test_evalset_impact_passes_when_counted_part_is_within_10pct_and_unarrived_part_is_marked_estimated`(通る例):
   届いた分 260 は正解と一致、届かなかった分は見積もり 40(正解は 100)と示した → 通る。届かなかった分の額の違いは問わない。
2. `test_evalset_impact_fails_when_unarrived_part_is_not_marked_or_counted_part_is_off`(落ちる例を2つ):
   - 届かなかった記録があるのに、システムが見積もりと示さず、全部を確かな数として出した → `detector.unarrived_marked_estimated` 0、関門は落ちる。
   - 届いた分の額が 200(正解 260、差 23%)→ `detector.impact_within_10pct` が落ちる。

## 引き換え
- 届かなかった分の額の正しさは、関門では問わない。見積もりの額の作り(件数 × 1 件あたりの額)が正しいかは、
  `docs/contracts.md` の決まりと単体試験で見る。分析担当には、見積もりであることと、装置の元の記録から取り直せば
  正確に数えられることを示す(メインバックエンド担当に、見積もりの幅と手当ての案内を頼んだ)。
