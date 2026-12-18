# Alarm to incident on the VM (2026-12-17)

_Japanese version below: [日本語](#japanese)_

Requirement: an incident "within 5 minutes of the first alarm". Result: met for 98.5% of alarms, not for all; the slow ones are file sequence gaps.

## Conditions
- The Azure VM (`example-vm`, 8 cores), the full stack from `deploy/compose.yaml`, with the continuous sender running.
- Data at the time of measurement: 550,095,067 usage rows in ClickHouse, 20,573 alarms (19,649 open), 36 incidents.
- `incident-builder` is one separate process, triggered by the loader after each load (ADR 0001).
- Read-only SQL on the operational DB at 14:14 UTC, over alarms written in the previous 6 hours.
- Measure: `alarm.first_bundled_at − alarm.created_at` per alarm (migrations V9, V10), the same value as `alarm_to_incident_seconds` in `GET /ops/metrics`.

## Results
| Item | Value |
|---|---|
| Alarms bundled (alarm row written in the last 6 h) | 6,006 |
| Alarm → incident, median | 108.3 s |
| Alarm → incident, P95 | 211.2 s |
| Alarm → incident, max | 3,613.7 s |
| Alarms over 5 minutes | 88 of 6,006 (1.5%) |
| Open alarms not yet in an incident at measurement time | 4 (oldest written 12 minutes earlier, `FILE_SEQUENCE_GAP`) |
| `incident-builder` run time per cycle (275 cycles in 6 h, from its log) | min 43.9 s, median 68.0 s, P95 187.2 s, max 224.9 s |

The three slowest alarms are all `FILE_SEQUENCE_GAP` (45 to 60 minutes).

## Reading
- The waiting time is mostly the `incident-builder` cycle (about 1 minute at the median, up to almost 4 minutes) plus the wait for the next load to trigger it.
- Why some sequence-gap alarms wait up to an hour was not investigated.

---

<a id="japanese"></a>

# VM でのアラームからインシデントまで(2026-12-17)

要求:「最初のアラームから 5 分以内」にインシデント。結果: アラームの 98.5% で満たし、全部ではない。遅いのはファイルの連番の抜け。

## 条件
- Azure の VM(`example-vm`、8 コア)。`deploy/compose.yaml` の全部の部品を動かし、流し続ける送り手も動いている。
- 測った時点のデータ: ClickHouse の利用記録 550,095,067 行、アラーム 20,573 件(開いているもの 19,649 件)、インシデント 36 件。
- `incident-builder` は別の1つのプロセスで、loader が入れ終わるたびに動かす(ADR 0001)。
- 14:14 UTC に、業務の DB へ読むだけの SQL で、直前 6 時間に書かれたアラームを測った。
- 物差し: アラームごとの `alarm.first_bundled_at − alarm.created_at`(移行 V9、V10)。`GET /ops/metrics` の `alarm_to_incident_seconds` と同じ値。

## 結果
| 項目 | 値 |
|---|---|
| インシデントに入ったアラーム(直近 6 時間に行を書いたもの) | 6,006 件 |
| アラーム → インシデント 中央値 | 108.3 秒 |
| アラーム → インシデント P95 | 211.2 秒 |
| アラーム → インシデント 最大 | 3,613.7 秒 |
| 5 分を超えたアラーム | 6,006 件中 88 件(1.5%) |
| 測った時点で、まだインシデントに入っていない開いたアラーム | 4 件(いちばん古いものは 12 分前に書いた `FILE_SEQUENCE_GAP`) |
| `incident-builder` の 1 回の時間(6 時間で 275 回。そのログから) | 最小 43.9 秒、中央値 68.0 秒、P95 187.2 秒、最大 224.9 秒 |

いちばん遅い 3 件は、どれも `FILE_SEQUENCE_GAP`(45〜60 分)。

## 読み方
- 待ちの大半は `incident-builder` の 1 回の時間(中央値で約 1 分、長いと 4 分近く)と、次の取り込みで頼まれるまでの待ち。
- 連番の抜けのアラームの一部が 1 時間近く待つ理由は、調べていない。
