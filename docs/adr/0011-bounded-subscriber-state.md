# ADR 0011: Per-subscriber checks drop state that is no longer needed and keep only a short window's worth

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15). Updates the state described in [ADR 0002](0002-flink.md).

## Context
`SubscriberChecks` kept every usage record's contents for 7 days, for resend checks, duplicate-charge reference, and re-evaluation when a tariff arrives late. At 20,000 records/s that is about 12 billion records (about 3.4 TB). At production density (50 million subscribers), throughput fell to about 1/10 once state reached 3.5 GB and exceeded RocksDB memory ([evidence](../../evidence/load/2026-12-15-checks-bottleneck.md)). State growing with days and flow is not sustainable.

## Options
1. Keep the design; add workers, fast disks and memory for TB-scale state.
2. Keep the same state elsewhere (memory, ClickHouse).
3. Keep each record only as long as a purpose needs it; drop the rest.

## Decision
Option 3.
- Rating checks (`UNRATED_USAGE`, `RATING_MISMATCH`, `INVALID_ZERO_RATING`) check each record on arrival and keep only records with findings.
- When a new tariff version arrives, usage on that tariff since its effective start is pulled from ClickHouse and re-fed through the checks, after confirming that all earlier-evaluated usage has landed. Evaluation stays in one path.
- Resend (`record_id`) and duplicate fingerprints are kept as hashes for the window only (default 1 hour of arrival time).
- The balance ledger collapses segments older than the window.
- The window (`CHECKS_SUBSCRIBER_WINDOW_MINUTES`) is provisionally 1 hour until agreed with the operator ([ADR 0019](0019-working-assumptions.md)).

Why: option 2 hits the same volume problem (TB does not fit in memory; ClickHouse is poor at per-record reads and writes). Option 1 works, but machines, cost and checkpoint-restore time grow with flow and days. No purpose needs normal records kept long; ClickHouse already holds them. State levels off at about 25 GB at 20,000/s × 1 hour (an estimate), within the measured fast region.

## Trade-offs
- Late-tariff re-evaluation lags a few minutes and stops if ClickHouse or the loader is down (regular checks continue). ClickHouse must retain usage at least as long as tariffs can be backdated.
- Re-feeds can reach tens of millions of records for a heavily used tariff; feed-rate throttling is needed.
- Records later than the window miss balance, duplicate and resend checks; a daily reconciliation batch in ClickHouse would catch them and is not built.
- Order-independence tests (tariff vs usage first) now need ClickHouse and the loader.

---

<a id="japanese"></a>

# ADR 0011: 加入者ごとの検査は、要らなくなった状態を捨て、短い窓の分だけ持つ

状態: 採用(2026-12-15)。[ADR 0002](0002-flink.md) に書いた状態を改める。

## 背景
`SubscriberChecks` は、再送の確かめ、二重課金の照合、料金表が後から届いた時の評価し直しのために、すべての利用記録の中身を 7 日分持っていた。毎秒 2 万件では約 120 億件(約 3.4 TB)になる。本番の密度(加入者 5,000 万人)では、状態が 3.5 GB に達して RocksDB のメモリを超えると、処理量は約 1/10 に落ちた([証跡](../../evidence/load/2026-12-15-checks-bottleneck.md))。日数と流量に比例して増える状態は続けられない。

## 選択肢
1. 今の作りのまま、ワーカー、速いディスク、メモリを足して TB 級の状態を持つ。
2. 同じ状態を別の場所(メモリ、ClickHouse)に持つ。
3. 記録は、目的が要る間だけ持ち、残りは捨てる。

## 決定
3 を採る。
- 料金の検査(`UNRATED_USAGE`、`RATING_MISMATCH`、`INVALID_ZERO_RATING`)は届いた時に検査し、検出があった記録だけを持つ。
- 料金表の新しい版が届いたら、その料金で適用開始以降の利用を ClickHouse から引き、検査に流し直す。それまでに評価した利用がすべて入ったことを確かめてから流す。評価の道は1本のままにする。
- 再送(`record_id`)と重複の指紋は、窓の間だけ hash で持つ(既定は届いた時刻で 1 時間)。
- 残高の台帳は、窓より前の区間を畳む。
- 窓(`CHECKS_SUBSCRIBER_WINDOW_MINUTES`)は、事業者と合意するまで仮に 1 時間とする([ADR 0019](0019-working-assumptions.md))。

理由:2 も同じ量の問題に当たる(TB はメモリに入らず、ClickHouse は1件ずつの読み書きが苦手)。1 は動くが、台数、費用、チェックポイントからの復元時間が流量と日数に比例して増える。ふつうの記録を長く持つ必要がある目的は無く、それは ClickHouse にある。状態は毎秒 2 万件 × 1 時間で約 25 GB(見積もり)で頭打ちになり、測った速い範囲に収まる。

## 引き換え
- 料金表が遅れて届いた時の評価し直しは数分遅れ、ClickHouse かローダーが止まると止まる(ふだんの検査は止まらない)。ClickHouse は、料金表をさかのぼって適用しうる期間以上、利用を残す必要がある。
- よく使われる料金では、流し直しが数千万件になりうる。流す速さを絞る仕組みが要る。
- 窓より遅れて届いた記録は、残高・重複・再送の検査から漏れる。ClickHouse での日次の突き合わせで拾えるが、作っていない。
- 届く順(料金表と利用のどちらが先か)に依らないことを確かめる試験に、ClickHouse とローダーが要るようになった。
