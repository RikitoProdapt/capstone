# Alarm to incident on the VM (2026-12-17)

_Japanese version below: [日本語](#japanese)_

Requirement: an alarm becomes part of an incident within 5 minutes of the first alarm.

## Conditions
- Environment: the Azure VM (`example-vm`, 8 cores), the full stack from `deploy/compose.yaml`, with the continuous sender delivering records the whole time.
- Data at the time of measurement: 550,095,067 usage rows in ClickHouse, 20,573 alarms (19,649 open), 36 incidents.
- `incident-builder` runs as its own single process. The loader asks it to run after each load (no clock trigger, ADR 0001).
- Measured at 2026-12-17 14:14 UTC with read-only SQL on the operational DB, over alarms written in the previous 6 hours.
- Measure: `alarm.first_bundled_at − alarm.created_at` per alarm (wall clock from writing the alarm row to its first incident; migrations V9 and V10). This is the same value as `alarm_to_incident_seconds` in `GET /ops/metrics`.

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
- The requirement is met for 98.5% of alarms. It is not met for all of them. The slow ones are file sequence gaps.
- The waiting time is mostly the `incident-builder` cycle (about 1 minute at the median, up to almost 4 minutes) plus the wait for the next load to trigger it.
- Why some sequence-gap alarms wait up to an hour was not investigated.
- Earlier on 2026-12-17 (before the fix in the incident queries), one cycle took 27 minutes. That run was not recorded as a file. The numbers above replace it.

---

<a id="japanese"></a>

# VM でのアラームからインシデントまで(2026-12-17)

要件: 最初のアラームから 5 分以内にインシデントになる。

## 条件
- 環境: Azure の VM(`example-vm`、8 コア)。`deploy/compose.yaml` の全部の部品を動かし、流し続けの送り手が記録を送り続けている。
- 測った時点のデータ: ClickHouse の利用記録 550,095,067 行、アラーム 20,573 件(開いているもの 19,649 件)、インシデント 36 件。
- `incident-builder` は別の 1 つのプロセスで動く。loader が入れ終わるたびに頼む(時計では動かない。ADR 0001)。
- 2026-12-17 14:14 UTC に、業務の DB へ読むだけの SQL で、直前 6 時間に書かれたアラームを測った。
- 物差し: アラームごとの `alarm.first_bundled_at − alarm.created_at`(アラームの行を書いてから初めてインシデントに入るまでの壁の時計。移行 V9、V10)。`GET /ops/metrics` の `alarm_to_incident_seconds` と同じ値。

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
- 要件を満たすのはアラームの 98.5%。全部ではない。遅いのはファイルの連番の抜け。
- 待ちの大半は `incident-builder` の 1 回の時間(中央値で約 1 分、長いと 4 分近く)と、次の取り込みで頼まれるまでの待ち。
- 連番の抜けのアラームの一部が 1 時間近く待つ理由は、調べていない。
- 同じ日の早い時間(インシデントの問い合わせを直す前)には 1 回 27 分かかった。その回はファイルに残していない。上の数字で置き換える。
