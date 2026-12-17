# ADR 0003: Split detection into definite checks and deviation checks, and rank deviations without thresholds

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
Some checks can state definitively, by looking at a single arriving record, whether it is correct or wrong (amount mismatch, unbilled usage, duplicates, balance mismatch, sequence number gaps, record count differences, total differences). On the other hand, some things cannot be stated definitively from a single record and appear only as changes in volume or in how records arrive, such as "a device's data records dropped by 90%" or "a device's files are later than usual."
The definite checks have no time-driven mechanism. A sequence number gap is only known when the next file arrives, and a record count difference only when the closing row arrives. Gaps such as a device stopping so the next file never comes, or the closing row never coming, cannot be caught by the definite checks.

## Options
1. Set a threshold per check ("alarm on a 20% drop from the previous day," etc.).
2. Set one global ratio or probability criterion, and raise an alarm when it is met.
3. Set no thresholds. Enumerate what to watch and its axes, line up multiple measures comparing each axis value with the past, and rank them by size of deviation. The person looking at the table makes the judgment.

## Decision
We adopt option 3.
- For clear-cut cases, the definite checks (Flink) raise an alarm on the spot.
- The deviation checks watch only what the definite checks cannot catch. They do not create alarms automatically.
- The deviation checks do not keep tables. When someone queries, they are built for the specified time width (`GET /degree/tables`, shown on the Deviations screen, and the copilot tool `get_degree_tables`; both read the same thing).
- The comparison baseline is the same time slot in the past (the previous day, the same weekday in the previous week), counting only what had arrived by the same point in time. The measures shown side by side are median, min, max, z, pct and ratio, rather than squeezing them into one.
- What to watch is enumerated (usage records, files, recharges, logs, settlement). These items rarely change.
- Storage follows `docs/contracts.md` 5.2. We keep both the raw records and a cache of computed results that can be rebuilt from the raw records at any time. The time width is decided by the querying side.

## Rationale
- Thresholds have to be decided on and maintained by people. With many things to watch and many axis values, they cannot be maintained, and the usual values also move.
- Even a 3% drop overall can be a 90% loss on a specific device. Slicing by axis and ranking finds it.
- Keeping the judgment outside the table means that a person and any automated reader (such as a watcher agent, if one is added later) look at the same table and can reach the same judgment.
- Comparing "what had arrived by the same point in time" keeps devices that usually arrive late from looking "low."

## Trade-offs
- Nothing is noticed unless someone goes to look. A watcher agent that would look at the table regularly has not been built; how often it would look and what it could create (an alarm, a note on an incident, only a suggestion) is to be agreed with the operator. Until then, an RA analyst reads the Deviations screen.
- A single look cannot tell whether something is late or missing. Re-examining the same time slot from a later point in time tells you.
- We have not measured the cost at production volume (cache refresh, queries combining the past 8 weeks).

---

<a id="japanese"></a>

# ADR 0003: 検知を確定側と程度側に分け、程度側は線を引かずに並べる

状態: 採用(2026-12-15)

## 背景
届いた1件を見て、正しいか誤りかを言い切れる検査がある(金額の不一致、未課金、重複、残高の不一致、連番の抜け、件数の差、合計の差)。一方で、「ある装置の data の記録が 9 割減った」「ある装置のファイルがいつもより遅い」のように、1件を見ても言い切れず、量や届き方の変化としてしか現れないものがある。
確定側の検査には、時間で動く仕組みが無い。連番の抜けは次のファイルが届いた時、件数の差は締めの行が届いた時にしか分からない。装置が止まって次のファイルが来ない、締めの行が来ない、といった欠けは、確定側では拾えない。

## 選択肢
1. 検査ごとにしきい値を置く(「前日比 20% 減でアラーム」など)。
2. 全体に1つの倍率や確率の基準を置き、満たしたらアラームにする。
3. しきい値を置かない。見るものと軸を列挙し、軸の値ごとに過去と比べた物差しを複数並べ、ぶれの大きい順に並べる。判断は表を見た人がする。

## 決定
3 を採る。
- 白黒がつくものは、確定側(Flink)がその場でアラームにする。
- 程度側は、確定側で拾えないものだけを見る。アラームは自動では作らない。
- 程度側は表を持たない。問い合わせがあった時に、指定した幅で作る(`GET /degree/tables`。Deviations の画面に出す。copilot のツール `get_degree_tables` も同じものを読む)。
- 比べる相手は、過去の同じ時間帯(前の日、前の週の同じ曜日)のうち、同じ時点までに届いていた分。物差しは中央・最小・最大・z・pct・ratio を並べ、1つに押し込めない。
- 見るものは列挙する(利用記録、ファイル、チャージ、ログ、精算)。項目はそうそう変わらない。
- 持ち方は `docs/contracts.md` 5.2。生の記録と、生の記録からいつでも作り直せる計算結果のキャッシュを両方持つ。幅は問い合わせる側が決める。

## 理由
- しきい値は人が決めて保守することになる。見るものと軸の値が多いと維持できず、ふだんの値も動く。
- 全体で 3% の減少でも、特定の装置では 90% の欠損ということがある。軸で切って並べれば見つかる。
- 判断を表の外に置くと、人と、機械で読むもの(後で見張りのエージェントを足すならそれも)が同じ表を見て、同じ判断ができる。
- 「同じ時点までに届いていた分」で比べると、ふだん遅れて届く装置を「少ない」と見せない。

## 引き換え
- 誰かが見に行かないと気づけない。表を定期的に見る見張りのエージェントは作っていない。見に行く間隔と、作ってよいもの(アラーム、インシデントへの書き込み、提案だけ)は事業者と取り決める。それまでは分析担当が Deviations の画面を見る。
- 1回見ただけでは、遅れか欠けかは分からない。時点を後にして同じ時間帯を見直すと分かる。
- 本番の量での重さ(キャッシュのリフレッシュ、過去 8 週間を合わせる問い合わせ)は測っていない。
