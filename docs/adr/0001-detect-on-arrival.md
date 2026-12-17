# ADR 0001: Detection is triggered by the arrival of records

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
Today, tariff misconfigurations and mediation device faults "go unnoticed for days." The existing monitoring raises more than 150 kinds of alarms, but detection is slow and investigation is manual. What we are building is monitoring that looks directly at the specified data flows.

## Options
1. At a fixed interval (for example, every minute), run SQL checks against the store.
2. Each time a record arrives, run checks triggered by that single record.
3. Put the checks, written in SQL, on a streaming SQL database (RisingWave, Materialize, etc.).

## Decision
We adopt option 2. Triggered by each arriving record, we check that record's calculation, the file sequence number, the record count, that subscriber's running total, and the previous arrival on each path.
This decision covers the definite checks and what follows them (grouping alarms into incidents, cause ranking and impact: `incident-builder` runs when `store-loader` finishes a load, not on a clock). Some other parts run on intervals: `file-collector` looks at the landing zone every second, the deviation cache (`baseline-deviation-aggregator`) is refreshed every 60 seconds, `complaint-intake` looks for new complaints every 30 seconds, and `dispute-triage-agent` looks for candidates to judge every 10 seconds.

## Rationale
- Values change only when a record arrives. Processing that runs when nothing has arrived ends up re-examining things that have not changed.
- With 1, people have to decide on and maintain a fixed value: the interval. Shortening the interval increases load; lengthening it delays detection.
- 3 has the advantage that checks can be written in SQL, but at the time we looked into it there were the following problems: window-closing output does not advance when input stops, and the free editions have restrictions on persisting state.

## Trade-offs
- "Something that should arrive does not arrive" cannot be found by the arrival of that record itself. A sequence gap (`FILE_SEQUENCE_GAP`) is raised only when the next file from that element arrives, and a record-count difference only when the closing row arrives. If an element falls completely silent, no alarm is raised. It can be found by a person on the Deviations screen (deviation checks, ADR 0003), which compares volumes and arrival timing with the usual values. Deviation checks raise no alarm automatically, and the watcher agent that would look at them regularly has not been built.
- If all inputs stop at the same time, this mechanism cannot find it. This is handled not by detection but by system liveness monitoring.
- Because grouping runs after each load, the time from alarm to incident depends on the load and on how long one grouping run takes. On the VM it was 108 seconds at the median and 211 seconds at P95; 88 of 6,006 alarms (1.5%) took more than 5 minutes, the longest about 1 hour, on `FILE_SEQUENCE_GAP` (`evidence/detection/2026-12-17-vm-alarm-to-incident.md`).

---

<a id="japanese"></a>

# ADR 0001: 検知は記録の到着をきっかけに動かす

状態: 採用(2026-12-15)

## 背景
現状は、料金設定の誤りや中継装置の障害が「数日気づかれない」。既存の監視は 150 種類以上のアラームを出すが、検知が遅く、調査は人手である。新しく作るのは、指定されたデータの流れを直接見る監視である。

## 選択肢
1. 一定間隔(たとえば1分)で、ストアに SQL を投げて検査する。
2. 記録が届くたびに、その1件をきっかけに検査する。
3. ストリーム用の SQL データベース(RisingWave、Materialize など)に検査を SQL で載せる。

## 決定
2 を採る。届いた1件をきっかけに、その記録の計算、ファイルの連番、件数、その加入者の累計、各経路の直前の到着を検査する。
この決定が対象にするのは、確定側の検査と、その後ろ(アラームをインシデントにまとめる、原因の順位、影響。`incident-builder` は時計ではなく、`store-loader` が入れ終わった時に動く)である。ほかに間隔で動く部分がある。`file-collector` は受け口を 1 秒ごとに見る。程度側のキャッシュ(`baseline-deviation-aggregator`)は 60 秒ごとに作り直す。`complaint-intake` は新しい苦情を 30 秒ごとに見る。`dispute-triage-agent` は判定する候補を 10 秒ごとに見る。

## 理由
- 数値が変わるのは記録が届いた時だけである。届いていないのに動く処理は、何も変わっていないものを見直すことになる。
- 1 は間隔という固定値を人が決めて保守することになる。間隔を縮めれば負荷が増え、延ばせば検知が遅れる。
- 3 は検査を SQL で書ける利点があるが、調べた時点で次の問題があった。窓を閉じる出力は入力が止まると進まない。無償版は状態の保存に制限がある。

## 引き換え
- 「届くはずのものが届かない」は、その記録自身の到着では見つけられない。連番の抜け(`FILE_SEQUENCE_GAP`)は、その装置の次のファイルが届いた時に、件数の差は締めの行が届いた時に初めて出る。装置が完全に黙った場合は、アラームは出ない。量と届き方をふだんの値と比べる Deviations の画面(程度側、ADR 0003)で、人が見つけることはできる。程度側は自動ではアラームを出さず、それを定期的に見る見張りのエージェントは作っていない。
- すべての入力が同時に止まった場合は、この仕組みでは見つけられない。これは検知ではなく、システムの生存監視で扱う。
- まとめは入れ終わるたびに動くので、アラームからインシデントまでの時間は、取り込みと、まとめ1回の時間で決まる。VM では中央 108 秒、P95 211 秒で、6,006 件中 88 件(1.5%)が 5 分を超え、最も長いものは `FILE_SEQUENCE_GAP` の約 1 時間だった(`evidence/detection/2026-12-17-vm-alarm-to-incident.md`)。
