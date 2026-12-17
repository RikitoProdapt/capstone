# Bringing store-loader to 20,000 records per second (2026-12-15, evening, VM)

_Japanese version below: [日本語](#japanese)_

A dated record. It stays as the facts at that time and is not rewritten later. The previous record is `2026-12-15-checks-vm-20k.md`.

## 1. Before the fix

- On the VM (E8s_v5), ra.* at about 9,800 records per second (usage 5,800, check results 2,000, alarms 2,000). The usage backlog kept growing.
- CPU 0.45 cores. One process, one thread: reads 2,000 records at a time, inserts into ClickHouse, writes to PostgreSQL, and advances the offset.

## 2. Breakdown measured locally (no Kafka, `apply_batch` only, 100,000 usage records)

| Records per batch | Rate | ClickHouse insert | PostgreSQL | Python |
|---|---|---|---|---|
| 2,000 | 14,560/s | 4.9 s | 0.5 s | 1.4 s |
| 20,000 | 28,966/s | 2.0 s | 0.1 s | 1.4 s |

ClickHouse creates a part for each insert, so many small inserts are slow.

## 3. What we fixed

1. Records read per batch 2,000 → 20,000 (`9a282de`). On the VM, ra.* at about 14,500 records per second (usage 12,800). CPU used one full core,
   and 98% of the time went to decoding and writing to the stores (`apply_batch`).
2. 4 processes in the same consumer group (`4e1bebf`, compose `scale: 4`; there are 4 partitions).
   - Duplicates are removed by ID, so running them side by side gives the same result. "Bundling" runs one at a time under a PostgreSQL lock (as before).
   - Progress (`pipeline_progress`) and alarms are now written in stream order and ID order (no deadlock when several processes write).

## 4. Result (17:00–17:01)

- About 11,000 records per second per process, about 45,000 for the 4 (values from the logs). CPU 0.8–0.97 cores per process, ClickHouse 0.8 cores.
- The usage backlog started to shrink, from 23.8 million to 19.1 million.

## 5. Not yet confirmed

- The delay of "bundling" (detection) once the backlog is fully drained and the loader keeps up with 20,000 records per second.
- Whether ClickHouse part counts and merges settle at 20,000 records per second.

---

<a id="japanese"></a>

# store-loader を毎秒 2 万件に(2026-12-15 夕方、VM)

日付つきの記録。その時点の事実として残し、後から書き換えない。前の記録は `2026-12-15-checks-vm-20k.md`。

## 1. 直す前

- VM(E8s_v5)で、ra.* を毎秒約 9,800 件(利用 5,800、検査の結果 2,000、アラーム 2,000)。利用の溜まりは増え続けた。
- CPU は 0.45 コア。1 プロセス・1 スレッドで、2,000 件ずつ読み、ClickHouse に入れ、PostgreSQL に書き、オフセットを進める。

## 2. 手元で測った内訳(Kafka なし、`apply_batch` だけ、利用 10 万件)

| 1 回の件数 | 速さ | ClickHouse への insert | PostgreSQL | Python |
|---|---|---|---|---|
| 2,000 | 14,560/s | 4.9 秒 | 0.5 秒 | 1.4 秒 |
| 20,000 | 28,966/s | 2.0 秒 | 0.1 秒 | 1.4 秒 |

ClickHouse は 1 回の insert ごとに part を作るので、小さく何度も入れると遅い。

## 3. 直したこと

1. 1 回に読む件数を 2,000 → 20,000(`9a282de`)。VM で ra.* 毎秒約 1.45 万件(利用 1.28 万件)。CPU は 1 コアを使い切り、
   時間の 98% が読み解きとストアへの書き込み(`apply_batch`)になった。
2. 同じ consumer group で 4 プロセス(`4e1bebf`、compose の `scale: 4`。パーティションが 4 つ)。
   - ID で重複を除くので、並べても結果は同じ。「まとめる」は PostgreSQL のロックで 1 つずつ動く(もとから)。
   - 進み具合(`pipeline_progress`)とアラームは、流れの順・ID の順に書くようにした(複数で書いてもデッドロックしない)。

## 4. 結果(17:00〜17:01)

- プロセスごとに毎秒約 1.1 万件、4 つで約 4.5 万件(ログの値)。CPU は 1 プロセス 0.8〜0.97 コア、ClickHouse 0.8 コア。
- 利用の溜まりは 2,380 万件から 1,910 万件に減り始めた。

## 5. まだ確かめていないこと

- 溜まりを全部はき出した後、毎秒 2 万件に追いついた状態での「まとめる」(検知)の遅れ。
- ClickHouse の part の数とマージが、毎秒 2 万件で落ち着くか。
