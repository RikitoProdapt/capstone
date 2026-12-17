# ADR 0001: Detection is triggered by the arrival of records

_Japanese version below: [日本語](#japanese)_

## Context
Today, tariff misconfigurations and mediation device faults "go unnoticed for days." The existing monitoring raises more than 150 kinds of alarms, but detection is slow and investigation is manual. What we are building is monitoring that looks directly at the specified data flows.

## Options
1. At a fixed interval (for example, every minute), run SQL checks against the store.
2. Each time a record arrives, run checks triggered by that single record.
3. Put the checks, written in SQL, on a streaming SQL database (RisingWave, Materialize, etc.).

## Decision
We adopt option 2. Triggered by each arriving record, we check that record's calculation, the file sequence number, the record count, that subscriber's running total, and the previous arrival on each path.

## Rationale
- Values change only when a record arrives. Processing that runs when nothing has arrived ends up re-examining things that have not changed.
- With 1, people have to decide on and maintain a fixed value: the interval. Shortening the interval increases load; lengthening it delays detection.
- 3 has the advantage that checks can be written in SQL, but at the time we looked into it there were the following problems: window-closing output does not advance when input stops, and the free editions have restrictions on persisting state.

## Trade-offs
- "Something that should arrive does not arrive" cannot be found by the arrival of that record itself. This is found, triggered by the arrival of other records, by comparing aggregates against their usual values (ADR 0003).
- If all inputs stop at the same time, this mechanism cannot find it. This is handled not by detection but by system liveness monitoring.

---

<a id="japanese"></a>

# ADR 0001: 検知は記録の到着をきっかけに動かす

## 背景
現状は、料金設定の誤りや中継装置の障害が「数日気づかれない」。既存の監視は 150 種類以上のアラームを出すが、検知が遅く、調査は人手である。新しく作るのは、指定されたデータの流れを直接見る監視である。

## 選択肢
1. 一定間隔(たとえば1分)で、ストアに SQL を投げて検査する。
2. 記録が届くたびに、その1件をきっかけに検査する。
3. ストリーム用の SQL データベース(RisingWave、Materialize など)に検査を SQL で載せる。

## 決定
2 を採る。届いた1件をきっかけに、その記録の計算、ファイルの連番、件数、その加入者の累計、各経路の直前の到着を検査する。

## 理由
- 数値が変わるのは記録が届いた時だけである。届いていないのに動く処理は、何も変わっていないものを見直すことになる。
- 1 は間隔という固定値を人が決めて保守することになる。間隔を縮めれば負荷が増え、延ばせば検知が遅れる。
- 3 は検査を SQL で書ける利点があるが、調べた時点で次の問題があった。窓を閉じる出力は入力が止まると進まない。無償版は状態の保存に制限がある。

## 引き換え
- 「届くはずのものが届かない」は、その記録自身の到着では見つけられない。これは別の記録の到着をきっかけに、集計をふだんと比べて見つける(ADR 0003)。
- すべての入力が同時に止まった場合は、この仕組みでは見つけられない。これは検知ではなく、システムの生存監視で扱う。
