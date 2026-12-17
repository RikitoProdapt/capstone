# Scale and configuration (toward 20,000 per second)

_Japanese version below: [日本語](#japanese)_

For each receiving component, this lists the current throughput and what to add to handle 20,000 usage records per second.
**Measured** means a measured value; each one says where (locally: 4 cores, 15GB; or on the VM: Standard_E8s_v5, 8 cores, 64GB). **Estimated** means calculated values, and **not measured** means not yet measured.
The measurement records are `evidence/load/2026-12-15-checks-bottleneck.md`, `evidence/load/2026-12-15-checks-throughput.md`,
`evidence/load/2026-12-15-checks-vm-20k.md` (all stages running at once on the VM), `evidence/load/2026-12-15-store-loader-20k.md`, `evidence/load/2026-12-16-night-20k.md`.
Reflects the records up to 2026-12-16. Update this when re-measured.

Assumptions:

- "With headroom" means enough to handle twice the normal load, to catch up on the backlog after a stop.
- The checks keep per-subscriber state for the lateness tolerance (window, `CHECKS_SUBSCRIBER_WINDOW_MINUTES`) (ADR 0011).
  The prototype uses 1 hour. The production value is to be agreed with the operator (how late records can arrive). The amount of state scales with window × records per second.

## Architecture diagram

The path that carries 20,000 per second is file-inbox → file-collector → raw-queue → parse-and-mask → masked-queue → revenue-assurance-checks → store-loader → analytics-store. The other components (tariff-complaint-ingest,
incident-builder, case-db, document-search, analyst-api, billing-inquiry-agent, revenue-assurance-agent, dispute-triage-agent, remediation-executor) do not work in proportion to the number of records.

The diagram and component names are in `docs/architecture.md` (measured numbers are written for each component).

## Per component

### file-collector

- Measured (locally, during development): one process hands about 180,000 lines per second to Kafka. There is no dated record of this in `evidence/load/`; treat it as indicative.
- To add: nothing.

### Kafka

- Measured (during development; no dated record in `evidence/load/`, treat as indicative): 0.2–0.8 cores at 25,000–30,000 records per second in and out. One broker is enough for this rate.
- To add:
  - **Partitions from 4 → 16 or more**. One partition can be read by only one reader, so to have more than 4 readers for the checks or ingestion,
    the partitions must be increased. Increasing them in operation changes which partition a subscriber goes to, so do it at a quiet time.
  - Retention disk: the current limit (about 50GB in total) is about 1 hour of raw records at 20,000 per second. Increase it in proportion to the time you want to be able to recover from an outage
    (about 260GB for 6 hours).

### parse-and-mask

- Measured (locally, `evidence/load/2026-12-15-checks-throughput.md`): about 28,000 per second on 1 core (parsing lines, hiding numbers, validating shape).
- To add: 1 core (2 cores with headroom). To add readers, also increase the Kafka partitions.

### revenue-assurance-checks ― the first bottleneck

- Measured (locally): per-subscriber checks run at 6,000–8,000 per second per core after state has plateaued (parallelism 2). The other checks (files, logs, settlement,
  rejected lines, adding up alarms) are light.
- Measured (VM, parallelism 4, window 6 hours, `evidence/load/2026-12-15-checks-vm-20k.md`): about 28,000 per second (3.6–4.5 cores, about 7,000 per core) while
  draining a backlog for about 3 minutes (16:26–16:29 UTC), about 70 minutes after the start, well before state could plateau. The synchronous phase of a checkpoint stalled about 2.2 s each time, so
  the interval was set to 60 s (at 10 s it took about 20% of the time and did not reach 20,000 per second). RocksDB background threads: 4.
- Measured (VM, parallelism 4, window 1 hour, all stages catching up a backlog at once, `evidence/load/2026-12-16-night-20k.md`): 11,000–16,000 per second.
  The checks got only about 2 cores because ClickHouse merges took 3+ cores; per core it was still about 6,000–7,500. The rate did not fall in the 30 minutes after the window filled.
- Not measured: the checks running at 20,000 per second steadily, with all stages together, after state has plateaued.
- To add: **3–4 cores (6–7 cores with headroom), parallelism 4 or more**. State is split per subscriber, so raising parallelism splits it across
  workers.
- State (estimated): about 25GB with a 1-hour window (about 22GB determined by the window, about 3GB per-subscriber for 50 million subscribers). About 135GB with a 6-hour window.
  About 2× the state on the workers' SSDs, and about the same as the state for checkpoint storage.
- Memory: with 2GB per worker, speed dropped as state grew; even with 10GB it dropped slowly. Memory alone does not decide it, so aim for
  8–10GB per worker and split the state across machines.
- To decide before production: Flink's maximum parallelism (the number of units that state is split into by key; default 128). Changing it after start-up means rebuilding the state.

### store-loader → analytics-store (ClickHouse)

- Measured (VM): about 11,000 per second per process (1 core). Running 4 processes in the same consumer group gave about 45,000
  (`evidence/load/2026-12-15-store-loader-20k.md`). Records read per batch: 20,000 (ClickHouse is slow with many small inserts).
- To add: processes (1 core each, about 11,000). Up to the number of partitions.
- ClickHouse (estimated): keeping 14 days of usage at 20,000 per second is about 24 billion rows. Assuming 30–50 bytes per row compressed, about 1TB of disk.

## Overall estimate (estimated)

| | Normal | With headroom |
|---|---|---|
| Cores | file-collector 1 + Kafka 1 + parse-and-mask 1 + revenue-assurance-checks 3–4 + store-loader/analytics-store 2–3, about 8–10 | About 13–16 |
| Memory | revenue-assurance-checks 10–20GB + ClickHouse/Kafka/other around 16GB, about 32–40GB | Proportional to the number of check machines |
| Disk | revenue-assurance-checks 50GB + Kafka 50GB+ + ClickHouse about 1TB | Same |

On 2026-12-15 the VM was changed from Standard_E4as_v5 (4 cores, 32GB) to Standard_E8s_v5 (8 cores, 64GB). revenue-assurance-checks runs at parallelism 4 with 10GB per worker. By the per-component estimate above, 8 cores are at the lower edge of what 20,000 per second needs; this has not been shown by a steady-state run of all stages together (the longest all-stages run reached 11,000–16,000 per second for the checks while catching up). The catch-up headroom (2×) does not fit in 8 cores (measured: CPU was short while catching up).

## Not yet confirmed

- Whether the checks' throughput stays constant after state plateaus (feed input without gaps until all 50 million subscribers have been seen; several hours).
- The checks' speed when running for many hours after the window (1 hour) has filled. In the 30 minutes after the window filled, the per-core speed did not drop
  (`evidence/load/2026-12-16-night-20k.md`). The sender falls over after 6–30 minutes, so many hours has not been measured yet.
- Old recharges arriving in bulk (operator resends, delayed intake): on 2026-12-15 each one made the checks re-read the subscriber's whole ledger, and the checks fell to 81 records per second
  (`evidence/load/2026-12-16-night-20k.md`). Fixed in `12b44d1` (the ledger is re-read once before the decision instead of on every late recharge; results unchanged in `GeneratedDataIT`). The throughput after the fix has not been re-measured.
- The synchronous phase of a checkpoint (flushing the memtable) is bound by disk speed. On a disk shared with other components it stalls 2–13 s
  (`evidence/load/2026-12-16-checks-rocksdb.md`). Putting RocksDB on a separate disk is expected to reduce this.
- Catching up a backlog in all stages at once leaves 8 cores short of CPU (ClickHouse merges take 3+ cores). For catch-up headroom, move ClickHouse to
  a separate machine or add cores.

---

<a id="japanese"></a>

# 規模と構成(毎秒 2 万件に向けて)

受ける側のコンポーネントごとに、いまの throughput と、利用記録を毎秒 2 万件さばくために増やすものを書く。
**実測**は測った値で、どこで測ったかを項目ごとに書く(手元: 4 コア、15GB。VM: Standard_E8s_v5、8 コア、64GB)。**推定**は計算した値、**未測定**はまだ測っていないもの。
測った記録は `evidence/load/2026-12-15-checks-bottleneck.md`、`evidence/load/2026-12-15-checks-throughput.md`、
`evidence/load/2026-12-15-checks-vm-20k.md`(VM で全段を同時に動かした)、`evidence/load/2026-12-15-store-loader-20k.md`、`evidence/load/2026-12-16-night-20k.md`。
2026-12-16 までの記録による。測り直したら、ここを書き換える。

前提:

- 「余裕込み」は、止まったあとに溜まった分を取り戻すため、ふだんの 2 倍を捌ける量。
- 検査の加入者ごとの状態は、遅れの許容(window、`CHECKS_SUBSCRIBER_WINDOW_MINUTES`)の分だけ持つ(ADR 0011)。
  試作は 1 時間。本番の値は事業者と決める(記録がどれだけ遅れて届きうるか)。状態の量は window × 毎秒の件数で比例して変わる。

## 構成図

毎秒 2 万件が通るのは、file-inbox → file-collector → raw-queue → parse-and-mask → masked-queue → revenue-assurance-checks → store-loader → analytics-store。ほかのコンポーネント(tariff-complaint-ingest、
incident-builder、case-db、document-search、analyst-api、billing-inquiry-agent、revenue-assurance-agent、dispute-triage-agent、remediation-executor)は、記録の件数に比例しては動かない。

図とコンポーネントの名前は `docs/architecture.md`(各コンポーネントに実測の数字を書いてある)。

## コンポーネントごと

### file-collector

- 実測(手元、作っている途中): 1 プロセスで毎秒約 18 万行を Kafka に渡す。`evidence/load/` に日付つきの記録は無いので、目安として扱う。
- 増やすもの: なし。

### Kafka

- 実測(作っている途中。`evidence/load/` に日付つきの記録は無いので、目安として扱う): 毎秒 2.5〜3 万件の出し入れで 0.2〜0.8 コア。この量ならブローカー 1 台で足りる。
- 増やすもの:
  - **パーティションを 4 → 16 以上**。1 つのパーティションは 1 つの読み手しか読めないので、検査や取り込みの読み手を 4 より増やすには
    パーティションを増やす必要がある。運用中に増やすと、加入者がどのパーティションに入るかが変わるので、静かな時間に行う。
  - 保持のディスク: いまの上限(合計約 50GB)は、毎秒 2 万件で生の記録の約 1 時間分。障害から取り戻せる時間に比例して増やす
    (6 時間分なら約 260GB)。

### parse-and-mask

- 実測(手元、`evidence/load/2026-12-15-checks-throughput.md`): 1 コアで毎秒約 2.8 万件(行を読み解く・番号を隠す・形を確かめる)。
- 増やすもの: 1 コア(余裕込み 2 コア)。読み手を増やすには Kafka のパーティションも増やす。

### revenue-assurance-checks ― 最初に詰まる所

- 実測(手元): 加入者ごとの検査が、状態が頭打ちになった後で 1 コアあたり毎秒 6,000〜8,000 件(並列度 2)。ほかの検査(ファイル、ログ、精算、
  退けた行、アラームの足し込み)は軽い。
- 実測(VM、並列度 4、window 6 時間、`evidence/load/2026-12-15-checks-vm-20k.md`): 溜まりを取り戻している約 3 分間(16:26〜16:29 UTC)に毎秒約 2.8 万件
  (3.6〜4.5 コア、1 コアあたり約 7,000 件)。流し始めて約 70 分で、状態が頭打ちになるよりずっと前。チェックポイントの同期の段階で 1 回約 2.2 秒止まったので、
  間隔は 60 秒にした(10 秒では時間の約 2 割を取られ、毎秒 2 万件に届かなかった)。RocksDB の裏の手は 4。
- 実測(VM、並列度 4、window 1 時間、全段で同時に溜まりを取り戻す、`evidence/load/2026-12-16-night-20k.md`): 毎秒 1.1〜1.6 万件。
  ClickHouse のマージが 3 コア以上を取り、検査は約 2 コアしか得られなかった。1 コアあたりは約 6,000〜7,500 件のまま。窓が埋まった後の 30 分で速さは落ちなかった。
- 未測定: 状態が頭打ちになった後に、全段を一緒に動かして、検査が毎秒 2 万件を定常で保つこと。
- 増やすもの: **3〜4 コア(余裕込み 6〜7 コア)、並列度 4 以上**。状態は加入者ごとに分かれているので、並列度を上げれば処理役ごとに
  分かれる。
- 状態(推定): window 1 時間で約 25GB(window で決まる分 約 22GB、加入者ごとの分 5,000 万人で約 3GB)。window 6 時間なら約 135GB。
  処理役の SSD に状態の約 2 倍、チェックポイントの置き場に状態と同じくらい。
- メモリ: 処理役 2GB では状態の増加とともに速さが落ち、10GB でも緩く落ちた。メモリだけでは決まらないので、処理役 1 台あたり
  8〜10GB を目安にし、台数で状態を分ける。
- 本番の前に決めること: Flink の最大並列度(状態をキーで分ける単位の数。既定 128)。動き始めた後に変えると状態の作り直しになる。

### store-loader → analytics-store(ClickHouse)

- 実測(VM): 1 プロセスで毎秒約 1.1 万件(1 コア)。同じ consumer group で 4 プロセス動かし、約 4.5 万件
  (`evidence/load/2026-12-15-store-loader-20k.md`)。1 回に読む件数は 20,000(ClickHouse は小さな insert を何度もすると遅い)。
- 増やすもの: プロセス(1 つで 1 コア、約 1.1 万件)。パーティションの数まで。
- ClickHouse(推定): 利用を 14 日残すと、毎秒 2 万件で約 240 億行。1 行 30〜50 バイトに圧縮できるとして、ディスク約 1TB。

## 全体の目安(推定)

| | ふだん | 余裕込み |
|---|---|---|
| コア | file-collector 1 + Kafka 1 + parse-and-mask 1 + revenue-assurance-checks 3〜4 + store-loader・analytics-store 2〜3 で約 8〜10 | 約 13〜16 |
| メモリ | revenue-assurance-checks 10〜20GB + ClickHouse・Kafka・ほか 16GB 前後で約 32〜40GB | 検査の台数に比例 |
| ディスク | revenue-assurance-checks 50GB + Kafka 50GB〜 + ClickHouse 約 1TB | 同じ |

VM は 2026-12-15 に Standard_E4as_v5(4 コア、32GB)から Standard_E8s_v5(8 コア、64GB)にした。revenue-assurance-checks は並列度 4、処理役 10GB。上の部品ごとの推定では、8 コアは毎秒 2 万件に要る量の下の端。全段を一緒に定常で流して示してはいない(全段の最も長い試験は、取り戻しの最中で、検査が毎秒 1.1〜1.6 万件)。取り戻しの余裕(2 倍)は 8 コアに収まらない(実測: 取り戻しで CPU が足りなかった)。

## まだ確かめていないこと

- 状態が頭打ちになった後、検査の throughput が一定に保たれるか(入力を途切れさせずに、5,000 万人を見終えるまで流す。数時間)。
- window(1 時間)を満たした後、何時間も流し続けたときの検査の速さ。窓が埋まった後の 30 分では、1 コアあたりの速さは落ちなかった
  (`evidence/load/2026-12-16-night-20k.md`)。送り手が 6〜30 分で落ちるので、何時間もはまだ測れていない。
- 古いチャージがまとめて届くとき(事業者の再送、遅れた取り込み): 2026-12-15 には、そのたびに検査が加入者の台帳を丸ごと読み直し、毎秒 81 件まで落ちた
  (`evidence/load/2026-12-16-night-20k.md`)。`12b44d1` で直した(遅れたチャージのたびではなく、判定の前に 1 回だけ読み直す。`GeneratedDataIT` で結果は同じ)。直した後の速さは測り直していない。
- チェックポイントの同期の段階(memtable の書き出し)はディスクの速さで決まる。ほかと同じディスクでは 2〜13 秒止まる
  (`evidence/load/2026-12-16-checks-rocksdb.md`)。RocksDB の置き場をほかと分けたディスクにすると減る見込み。
- 全段で同時に溜まりを取り戻すと、8 コアでは CPU が足りない(ClickHouse のマージが 3 コア以上)。取り戻しの余裕には ClickHouse を
  別の機械にするか、コアを増やす。
