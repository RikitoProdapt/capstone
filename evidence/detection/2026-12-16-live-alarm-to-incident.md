# 2026-12-16 Alarm-to-incident time measured with the continuous sender (requirement "within 5 minutes of the first alarm")

_Japanese version below: [日本語](#japanese)_

> **See also (added 2026-12-17).** This run was on a local stack, before `incident-builder` became a separate process. The measurement on the VM with the current code is `evidence/detection/2026-12-17-vm-alarm-to-incident.md` (median 108 s, P95 211 s, 88 of 6,006 alarms (1.5%) over 5 minutes, max about 1 hour on `FILE_SEQUENCE_GAP`).

## Conditions
- Local compose stack (`rgate`). develop 26570c0 (includes the V8–V10 timestamp columns). After streaming the past data at the seed 7 default volume,
  the continuous sender (`opsim-engine live`) ran at a constant 20 records per second (`--flat-rate 20`).
- When the sender started, it filled the gap from the end of the past data (12-14) to "now" (about 4.18 million records; `--clock-start` cannot stop the fill).
  That is heavier than the brief's peak volume for the local 4 cores. Failures were injected after all of it had been processed.
- Failures: with `opsim.inject`, a tariff error on regular data (`tariff --rating-group default`) and a duplicate charge (`duplicate`), 15 minutes each.
- How it was measured:
  - Alarm → incident: from the time the alarm row was written to the operational DB (`alarm.created_at`, V10) to the time it first joined an incident
    (`alarm.first_bundled_at`, the V9 trigger). Per alarm. Same as the operational metric `alarm_to_incident_seconds`.
  - Injection to detection: the time the failure was injected, and that incident's `first_arrival_at` (time the first record arrived) and `opened_at`.

## Results

### Alarm → incident
- All 3,211 open alarms joined an incident. From row creation to joining: median −0.3 s, P95 0.1 s, max 0.1 s
  (negative values because the comparison is with the start time of the transaction that wrote the row). 0 took over 5 minutes.
- The 1,107 not yet joined at measurement time were batches arriving at that moment; all had joined 2 minutes later.
- Bundling happens in the same process each time ingestion (loader) finishes writing (ADR 0001), so incidents form together with the record batches.

### Injection to detection

| Failure | Injected | First record arrived | Alarm and incident |
|---|---|---|---|
| Tariff error (TRF-027, regular data) | 10:32:57 | 10:33:05 | 10:33:11 (14 s) |
| Tariff error (TRF-003, regular data) | 11:01:39 | 11:02:31 | 11:02:40 (61 s) |
| Duplicate charge (1 device) | 11:01:39 | 11:01:40 | 11:01:50 (11 s) |

From arrival to alarm: 6–10 s. Time to arrival is set by the device's file boundaries (10 minutes for data, 60 minutes for roaming) and
the per-file record limit. At 20 records per second files close early on the limit, so records arrived within 1 minute. In low-volume periods they wait for the boundary.

## Fixes to the measurement
- First we measured `incident.created_at − first alarm's first_detected_at` (V8). Incidents that took a new ID on re-bundling inherit
  earlier alarms, so the time until re-bundling (up to 585 s) was counted as delay. We changed it to keep, per alarm, the time it first joined an
  incident (V9).
- `alarm.first_detected_at` is the detection time of the first finding a check added to the alarm; when findings arrive out of order it does not line up with the operational DB's
  clock (it had times later than joining the incident). We changed it to measure from the time the alarm row was written (V10).

## Open items
- Incidents formed while the 4.18 million fill records were streaming predate the alarm-row timestamp (before V10), so
  alarm → incident under heavy volume has not been measured (by incident.created_at at that time, new incidents were
  31–87 s after the first alarm's detection).
- Not yet measured on the VM (near-production volume).

---

<a id="japanese"></a>

# 2026-12-16 流し続けの送り手で、アラームからインシデントまでを測った(要件「最初のアラームから 5 分以内」)

> **あわせて見るもの(2026-12-17 に追記)。** この回は手元のスタックで、`incident-builder` を別のプロセスにする前。今のコードの VM での測定は `evidence/detection/2026-12-17-vm-alarm-to-incident.md`(中央値 108 秒、P95 211 秒、5 分を超えたのは 6,006 件中 88 件(1.5%)、最大は `FILE_SEQUENCE_GAP` で約 1 時間)。

## 条件
- 手元の compose のスタック(`rgate`)。develop 26570c0(V8〜V10 の時刻の列を含む)。種 7 の既定の量の過去を流した後、
  流し続けの送り手(`opsim-engine live`)を、いつも毎秒 20 件(`--flat-rate 20`)で動かした。
- 送り手を起こした時、過去の終わり(12-14)から「いま」までを埋めた(約 418 万件。`--clock-start` では埋めるのを止められない)。
  手元の 4 コアには課題文の山の量より重い。これを流し切った後に、障害を起こした。
- 障害: `opsim.inject` で、ふつうのデータの料金の誤り(`tariff --rating-group default`)と、重複課金(`duplicate`)を 15 分ずつ。
- 測り方:
  - アラーム → インシデント: アラームの行を業務の DB に書いた時刻(`alarm.created_at`、V10)から、初めてインシデントに入った時刻
    (`alarm.first_bundled_at`、V9 のトリガ)まで。アラームごと。運用の指標の `alarm_to_incident_seconds` と同じ。
  - 起こしてから見つかるまで: 障害を起こした時刻と、そのインシデントの `first_arrival_at`(最初の記録が届いた時刻)・`opened_at`。

## 結果

### アラーム → インシデント
- 開いているアラーム 3,211 件のすべてが、インシデントに入った。行ができてから入るまで、中央値 −0.3 秒、P95 0.1 秒、最大 0.1 秒
  (負の値は、行を書いたトランザクションの始まりの時刻と比べているため)。5 分を超えたものは 0 件。
- 測った時にまだ入っていなかった 1,107 件は、その瞬間に届いた束で、2 分後にはすべて入っていた。
- 取り込み(loader)が書き終えるたびに、同じ処理の中でまとめる作り(ADR 0001)なので、インシデントは記録の束と一緒にできる。

### 起こしてから見つかるまで

| 障害 | 起こした | 最初の記録が届いた | アラームとインシデント |
|---|---|---|---|
| 料金の誤り(TRF-027、ふつうのデータ) | 10:32:57 | 10:33:05 | 10:33:11(14 秒) |
| 料金の誤り(TRF-003、ふつうのデータ) | 11:01:39 | 11:02:31 | 11:02:40(61 秒) |
| 重複課金(1 台の装置) | 11:01:39 | 11:01:40 | 11:01:50(11 秒) |

届いてからアラームになるまで 6〜10 秒。届くまでの時間は、装置のファイルの区切り(データは 10 分、ローミングは 60 分)と
1 ファイルの件数の上限で決まる。毎秒 20 件では上限で早く閉じるので 1 分以内に届いた。量の少ない時間は、区切りまで待つ。

## 測り方を直したこと
- 初めは `incident.created_at − 最初のアラームの first_detected_at` で測った(V8)。まとめ直しで新しい ID を取ったインシデントが、
  前からのアラームを受け継ぐので、まとめ直しまでの時間(最大 585 秒)を遅れとして数えた。アラームごとに、初めてインシデントに
  入った時刻を残す形にした(V9)。
- `alarm.first_detected_at` は、検査がアラームに最初に足し込んだ finding の検知時刻で、finding の届く順が前後すると業務の DB の
  時計と並ばない(インシデントに入った後の時刻が付いていた)。アラームの行を書いた時刻から測る形にした(V10)。

## 残ること
- 埋め合わせの 418 万件を流している最中にできたインシデントは、アラームの行の時刻を持つ前(V10 の前)だったので、
  重い量のときのアラーム → インシデントは測れていない(その時の incident.created_at では、新しいインシデントは
  最初のアラームの検知から 31〜87 秒)。
- VM(本番に近い量)では、まだ測っていない。
