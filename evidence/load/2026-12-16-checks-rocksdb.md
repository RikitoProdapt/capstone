# Contents of the checks RocksDB, and checkpoint stalls (2026-12-16, VM)

_Japanese version below: [日本語](#japanese)_

A dated record. It stays as the facts at that time and is not rewritten later.

## Method

- VM (E8s_v5, one P40 disk). Checks at parallelism 4, window 1 hour, checkpoint every 60 seconds, 4 RocksDB background threads.
- Exported RocksDB internal counters to Prometheus (`5122221`, `state.backend.rocksdb.metrics.*`). At 06:30 UTC, summed the 4 subtasks
  per column family. History data has been flowing since 04:33, in the middle of processing the backlog (about 100 million raw records) at 14,000–28,000 records per second.
  At the same time, a load of 50 million ledger rows into PostgreSQL (docintake) was also running on the same disk.

## Contents of the state

| State | Entries (estimate) | Size (live) | memtable |
|---|---|---|---|
| fingerprint (duplicate detection) | 98 million | 6.5GB | 112MB |
| per-subscriber metadata | 47 million | 2.4GB | 128MB |
| ledger rows | 51.5 million | 2.2GB | 2MB |
| recharges | 6.4 million | 0.5GB | 3MB |
| recharge resend check | 8.4 million | 0.3GB | 0MB |

- The largest is the fingerprint. One per usage record, with a TTL of twice the window (2 hours). 14,000 records per second × 2 hours ≈ 100 million, which
  matches the estimated count. Whether expired entries remain undeleted cannot be told from this one sample (only 2 hours have passed since 04:33).
- The entry estimate (estimate-num-keys) also counts overwrite and delete markers, so it comes out high (the check for rejected rows showed 9.5 million,
  while the rows actually rejected were about 89,000).

## Synchronous phase of the checkpoint

- 8–13 seconds each time (per subtask; with a 60-second interval, 15–22% of the time). On 2026-12-15 (without the ledger load) it was about 2.2 seconds.
- The synchronous phase flushes the memtables (about 250MB in total) to disk. The disk is one P40 (limit 250MB/s), shared with Kafka, ClickHouse and
  PostgreSQL. When the ledger load made the disk busy, the synchronous phase grew 4–6 times longer. Its length is set by the disk write speed.

## Findings and next steps

- To reduce the checks stalls, put RocksDB on a disk separate from the others (local NVMe on E8ds_v5, or a dedicated data disk).
  This is a cost and VM-configuration decision for the operator (not decided as of 2026-12-17; the VM still has one P40 disk).
- Keeping fingerprints for twice the window takes more than half of the state. The TTL of twice the window is a margin for pruning delay (ADR 0011). If the margin is
  reduced to 1× the window + the pruning interval (1/8 of the window), fingerprints are expected to shrink by about 40% (estimate).

---

<a id="japanese"></a>

# 検査の RocksDB の中身と、チェックポイントの止まり(2026-12-16、VM)

日付つきの記録。その時点の事実として残し、後から書き換えない。

## 測り方

- VM(E8s_v5、ディスク P40 1 本)。検査は並列度 4、窓 1 時間、チェックポイント 60 秒ごと、RocksDB の裏の手 4。
- RocksDB の中の数を Prometheus に出した(`5122221`、`state.backend.rocksdb.metrics.*`)。06:30 UTC に、列ファミリーごとに
  4 つの subtask を足した。04:33 から過去分を流し、溜まり(生の記録 約 1 億件)を毎秒 1.4〜2.8 万件で処理している最中。
  同じ時刻に、PostgreSQL へ台帳 5,000 万行の取り込み(docintake)も同じディスクで動いていた。

## 状態の中身

| 状態 | 項目数(見積もり) | 大きさ(live) | memtable |
|---|---|---|---|
| fingerprint(重複の判定) | 9,800 万 | 6.5GB | 112MB |
| 加入者ごとの管理情報 | 4,700 万 | 2.4GB | 128MB |
| 台帳の行 | 5,150 万 | 2.2GB | 2MB |
| チャージ | 640 万 | 0.5GB | 3MB |
| チャージの再送の確かめ | 840 万 | 0.3GB | 0MB |

- いちばん大きいのは fingerprint。1 件の利用に 1 つで、TTL は窓の 2 倍(2 時間)。毎秒 1.4 万件 × 2 時間 ≒ 1 億なので、
  見積もりの数と合う。切れた項目が消えずに残っているかは、この 1 回だけでは分からない(04:33 から 2 時間しか経っていない)。
- 項目数の見積もり(estimate-num-keys)は、上書きや削除の印も数えるので多めに出る(弾いた行の確かめが 950 万と出たが、
  実際に弾いた行は約 8.9 万)。

## チェックポイントの同期の段階

- 1 回あたり 8〜13 秒(subtask ごと。60 秒ごとなので時間の 15〜22%)。2026-12-15(台帳の取り込みが無いとき)は約 2.2 秒。
- 同期の段階では memtable(合計 約 250MB)をディスクに書き出す。ディスクは P40(上限 250MB/s)1 本で、Kafka、ClickHouse、
  PostgreSQL と分け合う。台帳の取り込みでディスクが混むと、同期が 4〜6 倍に伸びた。同期の長さはディスクの書き込みの速さで決まる。

## 分かったことと次の手

- 検査の止まりを減らすには、RocksDB の置き場をほかと分けたディスクにする(E8ds_v5 のローカル NVMe、または専用のデータディスク)。
  費用と VM の構成の判断なので、事業者が決める(2026-12-17 の時点で未定。VM のディスクは P40 1 本のまま)。
- fingerprint を窓の 2 倍持つのが、状態の半分以上を占める。TTL を窓の 2 倍にしたのは掃除の遅れの余裕(ADR 0011)。余裕を
  窓の 1 倍 + 掃除の間隔(窓の 1/8)に縮めれば、fingerprint は約 4 割減る見込み(推定)。
