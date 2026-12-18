# ADR 0001: Detection is triggered by the arrival of records

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
Tariff misconfigurations and mediation faults currently go unnoticed for days. The existing 150+ alarm types detect slowly, and investigation is manual. We need monitoring that looks directly at the specified data flows.

## Options
1. Run SQL checks against the store at a fixed interval (e.g. every minute).
2. Run checks each time a record arrives, triggered by that record.
3. Write the checks in a streaming SQL database (RisingWave, Materialize).

## Decision
Option 2. Each arriving record triggers checks on its calculation, the file sequence number, the record count, the subscriber's running total, and the previous arrival on each path. `incident-builder` (grouping, cause ranking, impact) also runs when `store-loader` finishes a load, not on a clock.

Why: values change only when records arrive. Option 1 needs a hand-maintained interval (shorter costs load, longer delays detection). In option 3, window output stops advancing when input stops, and free editions limit state persistence.

Some parts still poll: `file-collector` (1 s), `baseline-deviation-aggregator` (60 s), `complaint-intake` (30 s), `dispute-triage-agent` (10 s).

## Trade-offs
- Missing data is not caught on arrival. `FILE_SEQUENCE_GAP` fires only when the element's next file arrives, a count difference only when the closing row arrives. A fully silent element raises no alarm; a person can see it on the Deviations screen ([ADR 0003](0003-definite-and-degree.md)). No watcher agent reads that screen.
- All inputs stopping at once is left to system liveness monitoring.
- Alarm-to-incident time depends on load and grouping time: median 108 s, P95 211 s on the VM; 88 of 6,006 alarms (1.5%) took over 5 min, the longest about 1 h (`FILE_SEQUENCE_GAP`) ([evidence](../../evidence/detection/2026-12-17-vm-alarm-to-incident.md)).

---

<a id="japanese"></a>

# ADR 0001: 検知は記録の到着をきっかけに動かす

状態: 採用(2026-12-15)

## 背景
今は、料金設定の誤りや中継装置の障害が何日も気づかれない。既存の 150 種類以上のアラームは検知が遅く、調査は人手である。指定されたデータの流れを直接見る監視が要る。

## 選択肢
1. 一定間隔(たとえば1分)で、ストアに SQL を投げて検査する。
2. 記録が届くたびに、その1件をきっかけに検査する。
3. ストリーム用の SQL データベース(RisingWave、Materialize)に検査を書く。

## 決定
2 を採る。届いた1件をきっかけに、その記録の計算、ファイルの連番、件数、その加入者の累計、各経路の直前の到着を検査する。`incident-builder`(まとめ、原因の順位、影響)も、時計ではなく `store-loader` が入れ終わった時に動く。

理由:数値が変わるのは記録が届いた時だけである。1 は間隔を人が決めて保守することになる(縮めれば負荷が増え、延ばせば検知が遅れる)。3 は入力が止まると窓の出力が進まず、無償版は状態の保存に制限がある。

間隔で動く部分は残る:`file-collector`(1 秒)、`baseline-deviation-aggregator`(60 秒)、`complaint-intake`(30 秒)、`dispute-triage-agent`(10 秒)。

## 引き換え
- 届かないものは、到着では見つけられない。`FILE_SEQUENCE_GAP` はその装置の次のファイルが届いた時に、件数の差は締めの行が届いた時に初めて出る。装置が完全に黙るとアラームは出ない。人は Deviations の画面([ADR 0003](0003-definite-and-degree.md))で見つけられる。その画面を見る見張りのエージェントは無い。
- すべての入力が同時に止まった場合は、システムの生存監視に任せる。
- アラームからインシデントまでの時間は、取り込みとまとめ1回の時間で決まる。VM で中央 108 秒、P95 211 秒。6,006 件中 88 件(1.5%)が 5 分を超え、最長は約 1 時間(`FILE_SEQUENCE_GAP`)([証跡](../../evidence/detection/2026-12-17-vm-alarm-to-incident.md))。
