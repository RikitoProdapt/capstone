# store-loader at 20,000 records per second (2026-12-15, evening, VM)

_Japanese version below: [日本語](#japanese)_

store-loader was the next bottleneck after the checks ([checks at 20,000/s](2026-12-15-checks-vm-20k.md)). Result: about 45,000 records/s with 4 processes, and the usage backlog started to shrink.

## Before the fix
- VM (E8s_v5): ra.* at about 9,800 records/s (usage 5,800, check results 2,000, alarms 2,000); the usage backlog kept growing.
- 0.45 cores. One process, one thread: reads 2,000 records, inserts into ClickHouse, writes to PostgreSQL, advances the offset.

## Breakdown measured locally (no Kafka, `apply_batch` only, 100,000 usage records)

| Records per batch | Rate | ClickHouse insert | PostgreSQL | Python |
|---|---|---|---|---|
| 2,000 | 14,560/s | 4.9 s | 0.5 s | 1.4 s |
| 20,000 | 28,966/s | 2.0 s | 0.1 s | 1.4 s |

ClickHouse creates a part per insert, so many small inserts are slow.

## Fixes
1. Batch 2,000 → 20,000 records (`9a282de`). On the VM, ra.* at about 14,500/s (usage 12,800), one full core, 98% of it in `apply_batch`.
2. 4 processes in one consumer group (`4e1bebf`, compose `scale: 4`; 4 partitions). Duplicates are removed by ID, so the result is the same. Bundling still runs one at a time under a PostgreSQL lock. Progress (`pipeline_progress`) and alarms are written in stream and ID order, so parallel writers do not deadlock.

## Result (17:00–17:01)
- About 11,000 records/s per process, about 45,000 for 4 (from the logs). 0.8–0.97 cores per process; ClickHouse 0.8 cores.
- The usage backlog fell from 23.8 million to 19.1 million.

## Not confirmed
- Bundling (detection) delay once the backlog is drained and the loader keeps up with 20,000/s.
- Whether ClickHouse part counts and merges settle at 20,000/s.

---

<a id="japanese"></a>

# store-loader を毎秒 2 万件に(2026-12-15 夕方、VM)

store-loader は、検査の次のボトルネックだった([毎秒 2 万件での検査](2026-12-15-checks-vm-20k.md))。結果: 4 プロセスで毎秒約 4.5 万件になり、利用の溜まりが減り始めた。

## 直す前
- VM(E8s_v5)で、ra.* を毎秒約 9,800 件(利用 5,800、検査の結果 2,000、アラーム 2,000)。利用の溜まりは増え続けた。
- 0.45 コア。1 プロセス・1 スレッドで、2,000 件読み、ClickHouse に入れ、PostgreSQL に書き、オフセットを進める。

## 手元で測った内訳(Kafka なし、`apply_batch` だけ、利用 10 万件)

| 1 回の件数 | 速さ | ClickHouse への insert | PostgreSQL | Python |
|---|---|---|---|---|
| 2,000 | 14,560/s | 4.9 秒 | 0.5 秒 | 1.4 秒 |
| 20,000 | 28,966/s | 2.0 秒 | 0.1 秒 | 1.4 秒 |

ClickHouse は insert ごとに part を作るので、小さく何度も入れると遅い。

## 直したこと
1. 1 回の件数を 2,000 → 20,000(`9a282de`)。VM で ra.* 毎秒約 1.45 万件(利用 1.28 万件)。1 コアを使い切り、その 98% が `apply_batch`。
2. 同じ consumer group で 4 プロセス(`4e1bebf`、compose の `scale: 4`。パーティションは 4 つ)。ID で重複を除くので、結果は同じ。まとめる処理は、これまでどおり PostgreSQL のロックで1つずつ動く。進み具合(`pipeline_progress`)とアラームは流れの順・ID の順に書くので、並べて書いてもデッドロックしない。

## 結果(17:00〜17:01)
- プロセスごとに毎秒約 1.1 万件、4 つで約 4.5 万件(ログの値)。1 プロセス 0.8〜0.97 コア、ClickHouse 0.8 コア。
- 利用の溜まりは 2,380 万件から 1,910 万件に減った。

## 確かめていないこと
- 溜まりを出し切り、毎秒 2 万件に追いついた状態での、まとめる処理(検知)の遅れ。
- ClickHouse の part の数とマージが、毎秒 2 万件で落ち着くか。
