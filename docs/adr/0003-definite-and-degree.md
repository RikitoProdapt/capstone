# ADR 0003: Split detection into definite checks and deviation checks, and rank deviations without thresholds

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
Some errors are provable from one record (amount mismatch, unbilled usage, duplicate, balance mismatch, sequence gap, count or total difference). Others show only as changes in volume or timing ("a device's data records dropped 90%", "files later than usual"). The definite checks have no clock, so a device that stops, or a closing row that never comes, escapes them ([ADR 0001](0001-detect-on-arrival.md)).

## Options
1. A threshold per check (e.g. "alarm on a 20% drop from the previous day").
2. One global ratio or probability criterion that raises an alarm.
3. No thresholds: enumerate what to watch and its axes, show several measures against the past per axis value, and rank by deviation. The person reading decides.

## Decision
Option 3.
- Clear-cut cases: the definite checks (Flink) raise an alarm on the spot.
- Deviation checks cover only what the definite checks cannot, and create no alarms.
- Tables are built per query for the requested time width (`GET /degree/tables`, shown on Deviations; the copilot tool `get_degree_tables` reads the same).
- Baseline: the same past time slot (previous day, same weekday last week), counting only what had arrived by the same point in time. Measures: median, min, max, z, pct, ratio, side by side.
- Watched items: usage records, files, recharges, logs, settlement.
- Storage: raw records plus a rebuildable cache ([contracts 5.2](../reference/contracts.md)).

Why: thresholds across many items and axis values cannot be maintained, and baselines move. A 3% overall drop can be a 90% loss on one device; slicing by axis finds it. Keeping judgment outside the table lets people and any later automated reader see the same thing. Comparing by "arrived by the same point" keeps habitually late devices from looking low.

## Trade-offs
- Nothing is noticed unless someone looks. No watcher agent is built; its frequency and what it may create are to be agreed with the operator. Until then an RA analyst reads Deviations.
- One look cannot tell late from missing; re-checking the slot later does.
- Cost at production volume (cache refresh, 8-week queries) is not measured.

---

<a id="japanese"></a>

# ADR 0003: 検知を確定側と程度側に分け、程度側は線を引かずに並べる

状態: 採用(2026-12-15)

## 背景
1件で誤りと言い切れるものがある(金額の不一致、未課金、重複、残高の不一致、連番の抜け、件数や合計の差)。一方で、量や届き方の変化としてしか現れないものがある(「ある装置の data の記録が 9 割減った」「ファイルがいつもより遅い」)。確定側の検査には時計が無いので、装置が止まる、締めの行が来ない、といった欠けは拾えない([ADR 0001](0001-detect-on-arrival.md))。

## 選択肢
1. 検査ごとにしきい値を置く(「前日比 20% 減でアラーム」など)。
2. 全体に1つの倍率や確率の基準を置き、アラームにする。
3. しきい値を置かない。見るものと軸を列挙し、軸の値ごとに過去と比べた物差しを複数並べ、ぶれの大きい順に並べる。判断は見た人がする。

## 決定
3 を採る。
- 白黒がつくものは、確定側(Flink)がその場でアラームにする。
- 程度側は、確定側で拾えないものだけを見る。アラームは作らない。
- 表は問い合わせごとに、指定した幅で作る(`GET /degree/tables`、Deviations の画面に出す。copilot のツール `get_degree_tables` も同じものを読む)。
- 比べる相手は過去の同じ時間帯(前の日、前の週の同じ曜日)のうち、同じ時点までに届いていた分。物差しは中央・最小・最大・z・pct・ratio を並べる。
- 見るもの:利用記録、ファイル、チャージ、ログ、精算。
- 持ち方:生の記録と、作り直せるキャッシュ([contracts 5.2](../reference/contracts.md))。

理由:見るものと軸の値が多いと、しきい値は保守できず、ふだんの値も動く。全体で 3% の減少でも、ある装置では 90% の欠損のことがあり、軸で切れば見つかる。判断を表の外に置くと、人と、後で足す機械の読み手が同じものを見られる。「同じ時点までに届いた分」で比べると、ふだん遅い装置を少なく見せない。

## 引き換え
- 誰かが見に行かないと気づけない。見張りのエージェントは作っていない。見る間隔と作ってよいものは事業者と取り決める。それまでは分析担当が Deviations を見る。
- 1回見ただけでは遅れか欠けか分からない。後で同じ時間帯を見直すと分かる。
- 本番の量での重さ(キャッシュの作り直し、8 週間分の問い合わせ)は測っていない。
