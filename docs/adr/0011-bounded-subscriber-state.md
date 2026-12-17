# ADR 0011: Per-subscriber checks drop state that is no longer needed and keep only a short window's worth

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15). Updates the state described in ADR 0002.

## Context
The per-subscriber checks (`SubscriberChecks`) kept the contents of usage records, normal ones included, for the retention period (7 days). There were three purposes:
checking for resends, serving as the reference for duplicate-charge checks, and re-evaluation when a tariff arrives later. The state is determined by "records per second × retention period",
and at the target of 20,000 records per second it comes to about 12 billion records, about 3.4 TB. Measured locally at production density (50 million subscribers), throughput kept dropping once the state exceeded
the memory given to RocksDB, falling to about 1/10 at 3.5 GB of state (`evidence/load/2026-12-15-checks-bottleneck.md`).
In both volume and speed, a design that grows in proportion to the number of days or the flow rate is not sustainable.

## Options
1. Keep the current design, add more workers, and hold TB-scale state on fast disks and large memory.
2. Change where the state is kept (memory, ClickHouse).
3. Set how long each record is kept by "what it is needed for, and until when", and drop what is no longer needed.

## Decision
We adopt option 3.

- The rating checks (`UNRATED_USAGE`, `RATING_MISMATCH`, `INVALID_ZERO_RATING`) check each arriving record against the tariff on the spot.
  They do not keep the contents of usage judged normal. Only records that produced a finding are kept, for resolution and correction.
- Re-evaluation when a new tariff version arrives does not walk the check state; instead, it pulls "usage on that tariff after the version's effective start" from ClickHouse
  and feeds it back through the checks. The re-feed happens only after confirming that all usage the checks evaluated before the version arrived has landed in ClickHouse.
  Evaluation and how findings and alarms are emitted stay inside the checks (a single path).
- Resend checking (`record_id`) and the duplicate fingerprint are kept as hashes, not contents, and only for the window (default 1 hour, measured by arrival time).
- The balance ledger collapses segments older than the window and keeps only a little per subscriber (the same idea as before, with the period aligned to the window).
- The window is configurable (`CHECKS_SUBSCRIBER_WINDOW_MINUTES`). It was first set to 6 hours; on 2026-12-15 it was set to 1 hour as a provisional value until agreed with the operator.
  Once the operator's actual delays and resends are known, it will be adjusted to match (ADR 0019).

## Rationale
- Even with a different store (2), holding the same volume runs into the same problem. TB-scale state does not fit in memory, and ClickHouse is poor at per-record reads and writes.
  Option 1 works, but the number of machines, the cost and the recovery time (restoring TB-scale state from a checkpoint) keep growing in proportion to the flow rate and the number of days.
- Re-examined purpose by purpose, none of the reasons requires keeping normal records for long. Rating evaluation does not need the records (a resent record gets the same `finding_id`).
  Keeping raw records for a long time is the store's job, and normal records are all in ClickHouse anyway.
- The state levels off at one window's worth and does not grow as days pass. At 20,000 records per second and 1 hour, it is expected to be about 25 GB (an estimate; `evidence/load/2026-12-15-checks-throughput.md`). At this size, most of the state
  can fit in the workers' memory, which falls in the fast region that was measured.

## Trade-offs
- Re-evaluation when a tariff arrives late is delayed by a few minutes because it goes through ClickHouse. If ClickHouse or the loader is down,
  re-evaluation stops too (the regular checks do not stop). Usage is retained in ClickHouse for at least as long as a tariff can be backdated.
- The re-feed volume can reach tens of millions of records for a version of a heavily used tariff. A mechanism to throttle the feed rate is needed.
- Records that arrive later than the window are not reflected in the in-stream checks (balance continuity, duplicate charges, resend checking). Catching them requires a daily reconciliation
  (batch checks in ClickHouse). This has not been built yet.
- Tests that confirm "the final result is the same whichever of the tariff or the usage arrives first" now need ClickHouse and the loader.

---

<a id="japanese"></a>

# ADR 0011: 加入者ごとの検査は、要らなくなった状態を捨て、短い窓の分だけ持つ

状態: 採用(2026-12-15)。ADR 0002 に書いた状態を改める。

## 背景
加入者ごとの検査(`SubscriberChecks`)は、利用記録の中身を正常なものも含めて保持期間(7 日)持っていた。目的は3つ:
再送の確かめ、重複課金の元、料金表が後から届いたときの判定し直し。状態は「毎秒の件数 × 保持期間」で決まり、
目標の毎秒 2 万件では約 120 億件、約 3.4TB になる。手元で本番の濃さ(5,000 万加入者)で測ると、状態が RocksDB に渡したメモリを
超えたところから速さが下がり続け、状態 3.5GB で約 1/10 になった(`evidence/load/2026-12-15-checks-bottleneck.md`)。
量と速さの両方で、日数や流量に比例して膨らむ作りは持続可能でない。

## 選択肢
1. いまの作りのまま、処理役を増やし、速いディスクと大きなメモリで TB 級の状態を持つ。
2. 状態の置き場を替える(メモリ、ClickHouse)。
3. 記録ごとに「何のために、いつまで要るか」で持つ期間を分け、要らなくなったものを捨てる。

## 決定
3 を採る。

- 料金の検査(`UNRATED_USAGE`、`RATING_MISMATCH`、`INVALID_ZERO_RATING`)は、届いた記録をその場で料金表と照らす。
  正常と判定した利用の中身は持たない。finding を出した記録だけ、解消・訂正のために残す。
- 料金表の新しい版が届いたときの判定し直しは、検査の状態を回るのではなく、ClickHouse から「そのタリフで、版の有効開始より後の利用」を
  引いて、検査に流し直す。流し直すのは、版が届く前に検査が判定した利用が全部 ClickHouse に入ったことを確かめてから。
  判定と finding・アラームの出し方は検査の中に残す(通り道を1本にする)。
- 再送の確かめ(`record_id`)と重複の fingerprint は、中身ではなく hash で、窓の間(既定 1 時間、届いた時刻で測る)だけ持つ。
- 残高の台帳は、窓を過ぎた区間を畳み、加入者ごとに少しだけ残す(これまでと同じ考え方で、期間を窓に合わせる)。
- 窓は設定で変える(`CHECKS_SUBSCRIBER_WINDOW_MINUTES`)。初めは 6 時間としたが、2026-12-15 に、事業者と合意するまでの仮の値として 1 時間にした。
  事業者の遅延と再送の実態が分かれば、それに合わせて変える(ADR 0019)。

## 理由
- 置き場を替えても(2)、同じ量を持てば同じ問題にぶつかる。メモリには TB 級は載らず、ClickHouse は 1 件ずつの読み書きが苦手。
  1 は動くが、台数・費用・復旧の時間(TB 級の状態をチェックポイントから戻す)が流量と日数に比例して増え続ける。
- 正常な記録を長く持つ理由は、目的ごとに数え直すと短い。料金の判定には記録が要らない(再送されても同じ記録には同じ `finding_id` が付く)。
  生の記録を長く持つのはストアの役目で、正常な記録はどのみち ClickHouse に全部入っている。
- 状態が窓の分で頭打ちになり、日がたっても増えない。毎秒 2 万件・1 時間で約 25GB の見込み(推定。`evidence/load/2026-12-15-checks-throughput.md`)。この大きさなら、状態の大半を
  処理役のメモリに載せられ、測った速い領域に入る。

## 引き換え
- 料金表が後から届いたときの判定し直しが、ClickHouse を経るぶん数分遅れる。ClickHouse と入れ手(loader)が止まっていると、
  判定し直しも止まる(ふだんの検査は止まらない)。ClickHouse に利用を残す期間は、料金表がさかのぼりうる期間以上にする。
- 流し直しの量は、よく使われるタリフの版なら数千万件になりうる。流す速さを絞る仕組みが要る。
- 窓より遅れて届いた記録は、流れの中の検査(残高のつながり、重複課金、再送の確かめ)に反映されない。拾うには日ごとの突き合わせ
  (ClickHouse でのまとめた検査)が要る。まだ作っていない。
- 「料金表と利用のどちらが先に届いても最後の結果は同じ」を確かめるテストに、ClickHouse と入れ手が要るようになる。
