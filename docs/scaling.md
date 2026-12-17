# Scale and configuration (toward 20,000 per second)

_Japanese version below: [日本語](#japanese)_

For each receiving component, this lists the current throughput and what to add to handle 20,000 usage records per second.
**Measured** means a measured value; each one says where (locally: 4 cores, 15GB; or on the VM: Standard_E8s_v5, 8 cores, 64GB). **Estimated** means calculated values, and **not measured** means not yet measured.
The measurement records are `evidence/load/2026-12-15-checks-bottleneck.md`, `evidence/load/2026-12-15-checks-throughput.md`,
`evidence/load/2026-12-15-checks-vm-20k.md` (all stages running at once on the VM), `evidence/load/2026-12-15-store-loader-20k.md`, `evidence/load/2026-12-16-checks-rocksdb.md` (checks state and checkpoint stalls on the VM), `evidence/load/2026-12-16-night-20k.md`.
Reflects the records up to 2026-12-16. Update this when re-measured.
The last section, "Charging decisions under 50 ms (design)", is design only: the prototype has no online charging system, and nothing in that section is measured.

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

## Charging decisions under 50 ms (design)

> **DESIGN, NOT BUILT, NOT MEASURED.** The prototype does not contain an online charging system (OCS): `billing-system-stub` (`simulator/src/opsim/ocs.py`) only holds balances and tariff versions for remediation. In production the operator's existing OCS makes every charging decision. This section states what that hot path must look like to meet the targets, and how this system stays off it. Every number here is an estimate to confirm by benchmark.

Targets (from the brief): 1.5 billion usage events a day, about 20,000/s at peak; a charging decision within 50 ms at P99; charging available 99.99%; charging never depends on the LLM.

### Hot path: what a charging decision touches

- **Partitioned by subscriber, one writer per shard.** Subscribers are hashed to shards. Each shard holds in memory, for its subscribers, the balance buckets, the open reservations and a reference to the active tariff version. Only the shard leader writes, so a decision needs no lock and no cross-shard call.
- **Tariffs in memory on every shard.** The whole catalogue (500 plans and their versions; well under 1 GB) is replicated to every shard, so a decision never fetches a tariff.
- **Nothing outside the shard is called synchronously.** Not Kafka, not `analytics-store` (ClickHouse), not `case-db`, not any part of the revenue-assurance side, not the LLM. Charging records (CDRs) are written to the shard's log and shipped afterwards (below).
- **Reservations bound the risk.** As in Diameter Gy / 5G Nchf, the network element asks for a quota and reports usage against it. A decision lost in a failover can cost at most the quota granted.

### How the revenue-assurance side connects (asynchronous only)

| Direction | Path | Effect on charging if this system is down |
|---|---|---|
| OCS → this system | CDRs leave from the shard's log through an outbox to mediation, then to `file-inbox` / `raw-queue` as today. The outbox holds at least 24 h | None. CDRs wait in the outbox |
| This system → OCS: credits, settlement holds | `remediation-executor` after approval (ADR 0017), through the OCS's provisioning API, not the charging path; idempotent per subscriber, rate-limited | None |
| This system → OCS: tariff rollback | `remediation-executor` asks the operator's tariff catalogue to reactivate a version; the catalogue pushes it (next subsection) | None |
| LLM | None. The copilot's output reaches charging only as text a person reads before filing a remediation (ADR 0014) | None |

### Tariff changes and rollbacks reaching the OCS

- The tariff catalogue is the source of truth. A change is published as `{tariff_id, config_version, activation_seq, effective_from, rules, checksum}`. `activation_seq` increases on every activation.
- A rollback reactivates an earlier `config_version` under a new, higher `activation_seq`, so every shard orders it the same way. The prototype's `POST /tariff-config/{tariff_id}/rollback {to_version}` maps onto this.
- Each shard applies an activation only if its `activation_seq` is higher than the one it has (a resend is a no-op), swaps the pointer between decisions (one decision uses one version throughout), and acks `{shard, tariff_id, config_version, activation_seq}`. The release is complete when every shard has acked; a shard that has not acked within a set time raises an alarm.
- Each CDR carries the `config_version` it was charged with, so reconciliation can verify a rollback record by record. Today `ra.usage` carries `tariff_id` only, and the version reaches this system through the `TARIFF_RELEASE` log; adding `config_version` to the usage record is an extension of `docs/contracts.md` 5.

### Latency budget (P99 under 50 ms, estimated)

Measured from the network element sending the request to it receiving the answer, inside one region.

| Step | Budget |
|---|---|
| Network element → OCS front end | 5 ms |
| Front end → shard leader (hash routing) | 1 ms |
| Read subscriber state and active tariff (memory) | < 1 ms |
| Charging: apply the tariff rules, size the quota | 1–2 ms |
| Reserve the balance; append to the log on the leader and one follower in another zone (group commit every ≤ 2 ms) | 5–8 ms |
| Answer back to the network element | 5 ms |
| Emit the CDR | 0 ms (after the answer, from the log) |
| **Total** | **about 17–22 ms**, leaving about 28 ms for queueing, pauses and one retry inside the zone |

When a shard cannot answer inside the budget it sheds load (refuses new sessions with the configured answer) rather than queue past 50 ms.

### Durability

- A decision is answered only after its log entry is on the leader and on one follower in another zone (2 of 3 replicas, consensus log such as Raft).
- Each shard writes a snapshot every few minutes; a restart is the snapshot plus a replay of the log after it.
- CDRs are part of the log, so a CDR is never lost once a decision is answered, and the outbox resends by CDR ID (`revenue-assurance-checks` drops a record that arrives again with the same `record_id`).

### Capacity (estimated)

| Quantity | Arithmetic | Result |
|---|---|---|
| Average event rate | 1.5 billion ÷ 86,400 s | about 17,400/s (the brief's peak: 20,000/s) |
| Requests at peak | 20,000 events/s × up to 3 credit-control requests per event (start, update, end of a session) | up to 60,000/s |
| Design rate with headroom | 60,000 × 2 (same "with headroom" rule as the rest of this page) | 120,000/s |
| Shards | 64 shards | about 1,900 requests/s per shard leader at the design rate; about 780,000 subscribers per shard (50 million ÷ 64) |
| Subscriber state | 50 million × about 300 bytes (balance buckets, reservations, tariff reference) | about 15 GB; about 45 GB with 3 replicas |
| Log write | 120,000/s × about 200 bytes | about 24 MB/s across all shards (about 375 KB/s per shard) |
| CDRs out | 1.5 billion × about 500 bytes | about 750 GB a day; the 24-hour outbox needs about 750 GB per region |
| Recharges | 4 million a day ÷ 86,400 s | about 46/s on average; small next to usage |

The number of machines follows from a benchmark of one shard (requests/s per core at P99 under 50 ms), which has not been run.

### Availability 99.99%

- 99.99% allows about 52.6 minutes of unavailability a year (about 4.4 minutes a month).
- **Inside a region:** each shard has 3 replicas in 3 availability zones. If the leader fails, a follower is elected in seconds; only that shard's subscribers (1/64) wait. Losing a zone keeps a majority for every shard.
- **Across regions:** two regions, active-active. Each subscriber is homed to one region (by shard), and each region's shards are replicated asynchronously to the other. If a region is lost, the other promotes its copies; decisions in flight are bounded by the granted quotas (RPO of seconds).
- **If the OCS cannot be reached at all:** the network elements apply their configured credit-control failure handling (continue with a default quota, or refuse). Which one is the operator's commercial decision.
- **Changes without downtime:** software is rolled out shard by shard (followers first, then a leader handover). Tariff changes are data pushes and need no deploy.
- **The LLM and the revenue-assurance side are not in the availability chain** (table above). The copilot has its own target (99.9%) and degraded mode.

### What must be done before relying on this

- Benchmark one shard at the design rate and measure P99 at the front end.
- Drill a leader failover, a zone loss and a region failover, and measure the time each shard could not answer.
- Confirm with the operator's charging vendor which of the above the existing OCS already does, and agree the failure handling.

---

<a id="japanese"></a>

# 規模と構成(毎秒 2 万件に向けて)

受ける側のコンポーネントごとに、いまの throughput と、利用記録を毎秒 2 万件さばくために増やすものを書く。
**実測**は測った値で、どこで測ったかを項目ごとに書く(手元: 4 コア、15GB。VM: Standard_E8s_v5、8 コア、64GB)。**推定**は計算した値、**未測定**はまだ測っていないもの。
測った記録は `evidence/load/2026-12-15-checks-bottleneck.md`、`evidence/load/2026-12-15-checks-throughput.md`、
`evidence/load/2026-12-15-checks-vm-20k.md`(VM で全段を同時に動かした)、`evidence/load/2026-12-15-store-loader-20k.md`、`evidence/load/2026-12-16-checks-rocksdb.md`(VM での検査の状態とチェックポイントの詰まり)、`evidence/load/2026-12-16-night-20k.md`。
2026-12-16 までの記録による。測り直したら、ここを書き換える。
最後の節「50 ms 以内の課金判定(設計)」は設計だけ。試作に課金システムは無く、その節には測ったものは無い。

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

## 50 ms 以内の課金判定(設計)

> **設計だけ。作っていないし、測っていない。** この試作に課金システム(OCS)は無い。`billing-system-stub`(`simulator/src/opsim/ocs.py`)は、是正のために残高と料金の版を持つだけ。本番では、事業者のいまの課金システムがすべての課金判定をする。この節は、目標を満たすためにその速い道がどうあるべきかと、このシステムがその道に入らないことを書く。ここの数字はどれも、試して確かめるための見積もり。

目標(課題文から): 1日 15 億件の利用、山で毎秒 約2万件。課金判定は P99 で 50 ms 以内。課金の可用性 99.99%。課金は LLM に依存しない。

### 速い道: 課金判定が触るもの

- **加入者で分け、分けた単位ごとに書き手は1つ。** 加入者をハッシュで分ける(シャード)。シャードは、その加入者たちの残高の区分、開いている枠の予約、使っている料金の版への参照をメモリに持つ。書くのはシャードのリーダーだけなので、判定に鍵は要らず、ほかのシャードも呼ばない。
- **料金はどのシャードでもメモリに。** 料金の一覧全体(料金プラン 500 とその版。1GB よりずっと小さい)をすべてのシャードに写すので、判定のたびに料金を取りに行かない。
- **シャードの外は同期で呼ばない。** Kafka も、`analytics-store`(ClickHouse)も、`case-db` も、収益保証の側のどこも、LLM も呼ばない。課金の記録(CDR)はシャードのログに書き、あとから送る(下)。
- **予約で損を限る。** Diameter Gy / 5G Nchf と同じく、網の装置は枠を求め、使った分をその枠に対して知らせる。切り替えで失われた判定でも、損は与えた枠までに収まる。

### 収益保証の側とのつながり(非同期だけ)

| 向き | 道 | このシステムが止まったときの課金への影響 |
|---|---|---|
| 課金システム → このシステム | CDR はシャードのログから送り出しの溜まり(outbox)を通って仲介へ出て、いまと同じく `file-inbox` / `raw-queue` に来る。溜まりは少なくとも 24 時間分を持つ | 無い。CDR は溜まりで待つ |
| このシステム → 課金システム: 補償、精算の保留 | 承認の後に `remediation-executor` が(ADR 0017)、課金の道ではなく課金システムの設定の API を通して送る。加入者ごとに冪等、速さに上限 | 無い |
| このシステム → 課金システム: 料金の巻き戻し | `remediation-executor` が、事業者の料金の一覧の管理に版を有効にし直すよう頼み、管理の側が配る(次の小節) | 無い |
| LLM | 無い。copilot の出すものは、人が読んでから是正を出す文としてしか課金に届かない(ADR 0014) | 無い |

### 料金の変更と巻き戻しが課金システムに届く道

- 料金の一覧の管理が正本。変更は `{tariff_id, config_version, activation_seq, effective_from, rules, checksum}` として出す。`activation_seq` は有効にするたびに増える。
- 巻き戻しは、前の `config_version` を、新しい、より大きい `activation_seq` で有効にし直す。どのシャードも同じ順に並べられる。試作の `POST /tariff-config/{tariff_id}/rollback {to_version}` はこれに当たる。
- 各シャードは、持っているものより `activation_seq` が大きいときだけ当てる(送り直しは何もしない)。参照は判定と判定のあいだで差し替える(1つの判定は1つの版だけを使う)。当てたら `{shard, tariff_id, config_version, activation_seq}` を返す。すべてのシャードが返したらリリースは終わり。決めた時間のうちに返さないシャードはアラームを上げる。
- CDR ごとに、課金に使った `config_version` を持たせる。突き合わせで、巻き戻しを記録1件ずつ確かめられる。いまの `ra.usage` は `tariff_id` だけを持ち、版は `TARIFF_RELEASE` のログでこのシステムに届く。利用記録に `config_version` を足すのは `docs/contracts.md` 5章の拡張。

### 遅れの割り当て(P99 で 50 ms 以内、見積もり)

網の装置が要求を出してから答えを受けるまで、1つの地域の中で測る。

| 段 | 割り当て |
|---|---|
| 網の装置 → 課金システムの入り口 | 5 ms |
| 入り口 → シャードのリーダー(ハッシュで振り分け) | 1 ms |
| 加入者の状態と使っている料金を読む(メモリ) | 1 ms 未満 |
| 課金: 料金の決まりを当て、枠の大きさを決める | 1〜2 ms |
| 残高を予約し、リーダーと別のゾーンの従者1つのログに書く(まとめて書くのは 2 ms 以内ごと) | 5〜8 ms |
| 網の装置へ答えを返す | 5 ms |
| CDR を出す | 0 ms(答えの後に、ログから) |
| **合計** | **約 17〜22 ms**。残りの約 28 ms は、待ち、止まり、ゾーンの中での1回のやり直しのため |

割り当てのうちに答えられないシャードは、50 ms を超えて待たせるのではなく、新しいセッションを決めた答えで断って負荷を落とす。

### 失わないこと

- 判定は、そのログがリーダーと別のゾーンの従者1つに載ってから答える(3つの写しのうち2つ。Raft のような合意のログ)。
- 各シャードは数分ごとに写し(snapshot)を書く。立ち上げ直しは、写しとその後のログのやり直し。
- CDR はログの一部なので、判定に答えた後に CDR が失われることは無い。送り出しの溜まりは CDR の ID で送り直す(同じ `record_id` で再び届いた記録は `revenue-assurance-checks` が落とす)。

### 量(見積もり)

| 量 | 計算 | 結果 |
|---|---|---|
| 平均の件数 | 15 億 ÷ 86,400 秒 | 毎秒 約1.74 万件(課題文の山: 毎秒 2 万件) |
| 山での要求 | 毎秒 2 万件 × 1件あたり最大 3 回の課金の要求(セッションの始め、途中、終わり) | 毎秒 最大 6 万回 |
| 余裕込みの設計の値 | 6 万 × 2(このページのほかの所と同じ「余裕込み」の決まり) | 毎秒 12 万回 |
| シャード | 64 | 設計の値で、シャードのリーダー1つあたり毎秒 約1,900 回。シャードあたり約 78 万加入者(5,000 万 ÷ 64) |
| 加入者の状態 | 5,000 万 × 約 300 バイト(残高の区分、予約、料金への参照) | 約 15GB。写し3つで約 45GB |
| ログの書き込み | 毎秒 12 万回 × 約 200 バイト | 全シャードで毎秒 約24MB(シャードあたり毎秒 約375KB) |
| 出ていく CDR | 15 億 × 約 500 バイト | 1日 約750GB。24 時間分の送り出しの溜まりに、地域ごとに約 750GB |
| チャージ | 1日 400 万件 ÷ 86,400 秒 | 平均 毎秒 約46件。利用に比べて小さい |

機械の台数は、シャード1つの試験(P99 50 ms 以内での、1コアあたり毎秒の要求の数)から決まる。その試験はしていない。

### 可用性 99.99%

- 99.99% は、1年に約 52.6 分(1か月に約 4.4 分)止まってよいということ。
- **地域の中:** 各シャードは3つの写しを3つのゾーンに置く。リーダーが落ちたら、従者が数秒で選ばれる。待つのはそのシャードの加入者(64 分の 1)だけ。ゾーンを1つ失っても、どのシャードも過半数が残る。
- **地域をまたいで:** 2つの地域で、両方が動く(active-active)。各加入者は1つの地域に属し(シャードで決まる)、各地域のシャードはもう一方の地域へ非同期で写す。地域を失ったら、もう一方が写しを引き上げる。途中の判定の損は与えた枠までに収まる(RPO は数秒)。
- **課金システムにまったく届かないとき:** 網の装置が、設定した課金の失敗の扱いをする(決まった枠で続けるか、断るか)。どちらにするかは事業者の商売の判断。
- **止めずに変える:** ソフトはシャードごとに入れ替える(従者が先、次にリーダーを渡す)。料金の変更はデータを配るだけで、デプロイは要らない。
- **LLM と収益保証の側は、可用性の鎖に入らない**(上の表)。copilot には別の目標(99.9%)と縮退モードがある。

### 頼る前にすること

- シャード1つを設計の値で試し、入り口で P99 を測る。
- リーダーの切り替え、ゾーンの喪失、地域の切り替えを訓練し、各シャードが答えられなかった時間を測る。
- 事業者の課金システムの提供元と、上のどれをいまの課金システムがすでにしているかを確かめ、失敗の扱いを決める。
