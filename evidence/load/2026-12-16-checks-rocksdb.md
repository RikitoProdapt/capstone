# Contents of the checks RocksDB, and checkpoint stalls (2026-12-16, VM)

_Japanese version below: [日本語](#japanese)_

Result: fingerprints are more than half of the checks state, and the checkpoint's synchronous phase is set by the speed of the one shared disk.

## Conditions
- VM (E8s_v5, one P40 disk). Checks at parallelism 4, window 1 hour, checkpoint every 60 s, 4 RocksDB background threads.
- RocksDB counters exported to Prometheus (`5122221`, `state.backend.rocksdb.metrics.*`), summed over the 4 subtasks per column family at 06:30 UTC.
- At that time history data had been flowing since 04:33 (backlog of about 100 million raw records, 14,000–28,000 records/s), and a 50-million-row ledger load into PostgreSQL (docintake) shared the disk.

## Contents of the state

| State | Entries (estimate) | Size (live) | memtable |
|---|---|---|---|
| fingerprint (duplicate detection) | 98 million | 6.5GB | 112MB |
| per-subscriber metadata | 47 million | 2.4GB | 128MB |
| ledger rows | 51.5 million | 2.2GB | 2MB |
| recharges | 6.4 million | 0.5GB | 3MB |
| recharge resend check | 8.4 million | 0.3GB | 0MB |

- One fingerprint per usage record, TTL twice the window (2 hours): 14,000/s × 2 hours ≈ 100 million, matching the estimate. Whether expired entries linger cannot be told from one sample 2 hours in.
- The entry estimate (estimate-num-keys) also counts overwrite and delete markers, so it runs high (9.5 million for rejected rows, against about 89,000 actually rejected).

## Checkpoint synchronous phase
- 8–13 s per subtask (15–22% of a 60-second interval); about 2.2 s on 2026-12-15 without the ledger load.
- It flushes the memtables (about 250MB) to the one P40 disk (250MB/s), shared with Kafka, ClickHouse and PostgreSQL. The ledger load made it 4–6 times longer.

## Next steps
- Put RocksDB on its own disk (local NVMe on E8ds_v5, or a dedicated data disk). A cost and VM-configuration decision for the operator; as of 2026-12-17 the VM still has one P40.
- Cutting the fingerprint TTL from twice the window to the window plus the pruning interval (1/8 of the window) should shrink fingerprints by about 40% (estimate; the margin is set in ADR 0011).

---

<a id="japanese"></a>

# 検査の RocksDB の中身と、チェックポイントの止まり(2026-12-16、VM)

結果: 検査の状態の半分以上は指紋で、チェックポイントの同期の段の長さは、共用の1本のディスクの速さで決まる。

## 条件
- VM(E8s_v5、ディスクは P40 1 本)。検査は並列度 4、窓 1 時間、チェックポイント 60 秒ごと、RocksDB の裏のスレッド 4。
- RocksDB の数えを Prometheus に出し(`5122221`、`state.backend.rocksdb.metrics.*`)、06:30 UTC に 4 つの部分を列ファミリーごとに足した。
- そのとき、過去のデータが 04:33 から流れていた(生の記録の溜まり約 1 億件、毎秒 1.4 万〜2.8 万件)。PostgreSQL への台帳 5,000 万行の読み込み(docintake)も同じディスクで動いていた。

## 状態の中身

| 状態 | 件数(推定) | 大きさ(生きている分) | memtable |
|---|---|---|---|
| 指紋(重複の検知) | 9,800 万 | 6.5GB | 112MB |
| 加入者ごとの管理情報 | 4,700 万 | 2.4GB | 128MB |
| 台帳の行 | 5,150 万 | 2.2GB | 2MB |
| チャージ | 640 万 | 0.5GB | 3MB |
| チャージの再送の確かめ | 840 万 | 0.3GB | 0MB |

- 指紋は利用記録1件に1つ、TTL は窓の2倍(2 時間)。毎秒 1.4 万件 × 2 時間 ≈ 1 億件で、推定と合う。期限切れが消えずに残るかは、始めて 2 時間の1回の見本からは分からない。
- 件数の推定(estimate-num-keys)は上書きと削除の印も数えるので、多めに出る(弾いた行は 950 万と出たが、実際に弾いた行は約 8.9 万)。

## チェックポイントの同期の段
- 部分ごとに 8〜13 秒(60 秒の間隔の 15〜22%)。台帳の読み込みが無かった 2026-12-15 は約 2.2 秒。
- memtable(約 250MB)を P40 1 本(250MB/s)に書き出す。このディスクは Kafka、ClickHouse、PostgreSQL と共用で、台帳の読み込みで 4〜6 倍に伸びた。

## 次にすること
- RocksDB を専用のディスクに置く(E8ds_v5 のローカル NVMe か、専用のデータディスク)。費用と VM の構成の判断で、事業者が決める。2026-12-17 の時点で、VM はまだ P40 1 本。
- 指紋の TTL を窓の2倍から、窓 + 刈り込みの間隔(窓の 1/8)に縮めれば、指紋は約 40% 減る見込み(推定。余裕の決まりは ADR 0011)。
