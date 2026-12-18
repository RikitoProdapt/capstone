# Alarm to incident with the continuous sender, local stack (2026-12-16)

_Japanese version below: [日本語](#japanese)_

> **Superseded** by [`evidence/detection/2026-12-17-vm-alarm-to-incident.md`](../detection/2026-12-17-vm-alarm-to-incident.md); kept as a dated record, not relied on.

Requirement: an incident "within 5 minutes of the first alarm". Result on a local stack at 20 records/s: every alarm joined an incident within 0.1 s of being written, and injected faults became incidents 11–61 s after injection.

> **See also (added 2026-12-17).** This ran locally, before `incident-builder` became a separate process. The VM measurement on current code is `evidence/detection/2026-12-17-vm-alarm-to-incident.md` (median 108 s, P95 211 s, 1.5% of alarms over 5 minutes).

## Conditions
- Local compose stack (`rgate`), develop 26570c0. After the seed 7 history, the continuous sender (`opsim-engine live --flat-rate 20`) ran at 20 records/s. It first filled the gap from 12-14 to "now" (about 4.18 million records); faults were injected after that was processed.
- Faults (`opsim.inject`, 15 minutes each): a tariff error on regular data (`tariff --rating-group default`) and a duplicate charge (`duplicate`).
- Alarm → incident: `alarm.first_bundled_at − alarm.created_at` per alarm (migrations V9, V10; same as `alarm_to_incident_seconds`). Injection → detection: injection time against the incident's `first_arrival_at` and `opened_at`.

## Results
- All 3,211 open alarms were in an incident: median −0.3 s, P95 0.1 s, max 0.1 s, 0 over 5 minutes. Negative values arise because `created_at` is the start of the writing transaction. 1,107 alarms still arriving at measurement time had all joined 2 minutes later.
- Bundling runs in the same process after each loader write (ADR 0001), so incidents form with the record batches.

| Fault | Injected | First record arrived | Alarm and incident |
|---|---|---|---|
| Tariff error (TRF-027, regular data) | 10:32:57 | 10:33:05 | 10:33:11 (14 s) |
| Tariff error (TRF-003, regular data) | 11:01:39 | 11:02:31 | 11:02:40 (61 s) |
| Duplicate charge (1 device) | 11:01:39 | 11:01:40 | 11:01:50 (11 s) |

Arrival to alarm took 6–10 s. Arrival depends on the device's file boundaries (10 minutes for data, 60 for roaming) and per-file record limit; at 20 records/s files closed early on the limit. In low-volume periods records wait for the boundary.

## Notes
- The measure was corrected twice. `incident.created_at − first_detected_at` counted re-bundling delay (up to 585 s) as delay, so V9 records when each alarm first joins an incident. `first_detected_at` is a check's detection time and can be later than bundling, so V10 measures from writing the alarm row.
- Not measured: alarm → incident under heavy volume (the 4.18 million fill predates V10; by `incident.created_at`, new incidents then came 31–87 s after the first alarm's detection).

---

<a id="japanese"></a>

# 流し続ける送り手での、アラームからインシデントまで(手元、2026-12-16)

> **置き換わった記録。** 今は [`evidence/detection/2026-12-17-vm-alarm-to-incident.md`](../detection/2026-12-17-vm-alarm-to-incident.md) を見る。日付つきの記録として残すだけで、根拠にしない。

要求:「最初のアラームから 5 分以内」にインシデント。結果: 手元で毎秒 20 件のとき、どのアラームも書かれて 0.1 秒以内にインシデントに入り、仕込んだ障害は仕込んで 11〜61 秒でインシデントになった。

> **あわせて見るもの(2026-12-17 追記)。** これは手元で、`incident-builder` を別のプロセスにする前に測った。今のコードでの VM の測定は `evidence/detection/2026-12-17-vm-alarm-to-incident.md`(中央値 108 秒、P95 211 秒、5 分を超えたアラームは 1.5%)。

## 条件
- 手元の compose(`rgate`)、develop 26570c0。種 7 の過去のデータのあと、流し続ける送り手(`opsim-engine live --flat-rate 20`)を毎秒 20 件で動かした。送り手は最初に 12-14 から「今」までの隙間を埋めた(約 418 万件)。障害は、それを処理し終えてから仕込んだ。
- 障害(`opsim.inject`、それぞれ 15 分): 普通のデータの料金表の誤り(`tariff --rating-group default`)と重複課金(`duplicate`)。
- アラーム → インシデント: アラームごとの `alarm.first_bundled_at − alarm.created_at`(移行 V9、V10。`alarm_to_incident_seconds` と同じ)。仕込み → 検知: 仕込んだ時刻と、インシデントの `first_arrival_at`、`opened_at`。

## 結果
- 開いたアラーム 3,211 件がすべてインシデントに入った: 中央値 −0.3 秒、P95 0.1 秒、最大 0.1 秒、5 分超は 0。負になるのは、`created_at` が書き込みのトランザクションの始まりの時刻だから。測った時点で届いている途中だった 1,107 件も、2 分後には全部入っていた。
- まとめは、loader が書き終えるたびに同じプロセスで動く(ADR 0001)ので、インシデントは記録の塊と一緒にできる。

| 障害 | 仕込んだ | 最初の記録が届いた | アラームとインシデント |
|---|---|---|---|
| 料金表の誤り(TRF-027、普通のデータ) | 10:32:57 | 10:33:05 | 10:33:11(14 秒) |
| 料金表の誤り(TRF-003、普通のデータ) | 11:01:39 | 11:02:31 | 11:02:40(61 秒) |
| 重複課金(装置 1 台) | 11:01:39 | 11:01:40 | 11:01:50(11 秒) |

届いてからアラームまでは 6〜10 秒。届くまでは、装置のファイルの区切り(データは 10 分、ローミングは 60 分)と1ファイルの件数の上限で決まる。毎秒 20 件では上限で早く閉じた。量の少ない時間帯は区切りまで待つ。

## 注
- 物差しを2度直した。`incident.created_at − first_detected_at` は、まとめ直しの待ち(最大 585 秒)を遅れに数えたので、V9 でアラームが最初にインシデントに入った時刻を残すようにした。`first_detected_at` は検査が検知した時刻で、まとめより後になることがあるので、V10 でアラームの行を書いた時刻から測るようにした。
- 測っていないこと: 大量に流れているときのアラーム → インシデント(418 万件を埋めたのは V10 より前。当時の `incident.created_at` では、新しいインシデントは最初のアラームの検知から 31〜87 秒後)。
