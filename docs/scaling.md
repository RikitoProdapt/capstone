# Scaling to 20,000 events per second

_Japanese version below: [日本語](#japanese)_

**Conclusion.** Measured per-core rates put 20,000 records/s at about 8–10 cores; the measurement VM has 8. The first bottleneck is `revenue-assurance-checks`. A steady run of all stages together at 20,000/s has **not** been done. Charging decisions under 50 ms are design only (last section).

## Strategy

- **Only the record path scales with volume:** `file-inbox` → … → `analytics-store` (components in `docs/architecture.md`).
- **Scale out by Kafka partition:** one reader per partition, so raise partitions from 4 to 16+ (at a quiet time; subscribers move), then add checks parallelism and `store-loader` processes up to that count.
- **Bound the checks' state by a window** (ADR 0011): state grows with window × rate. Prototype 1 hour; production value to agree with the operator.
- **Size for 2×** ("headroom") to catch up after a stop.
- **Give the checks their own disk and CPU:** on the shared VM, ClickHouse merges took their CPU and disk contention stalled checkpoints.

## Measured (to 2026-12-16)

| Component | Result | Conditions | Record |
|---|---|---|---|
| `file-collector` | ~180,000 lines/s, 1 process | Local, indicative | No dated record |
| Kafka | 0.2–0.8 cores at 25,000–30,000/s in and out; one broker | Indicative | No dated record |
| `parse-and-mask` | ~29,000/s on ~1.05 cores | Local 4 cores, all stages running | `evidence/load/2026-12-15-checks-bottleneck.md` |
| `revenue-assurance-checks` | ~28,000/s for 3 min (3.6–4.5 cores, ~7,000/core) | VM, window 6 h, backlog, before state plateau | `evidence/load/2026-12-15-checks-vm-20k.md` |
| `revenue-assurance-checks` | 11,000–16,000/s on ~2 cores (6,000–7,500/core); no slowdown in 30 min after the window filled | VM, window 1 h, all stages catching up (ClickHouse took 3+ cores) | `evidence/load/2026-12-16-night-20k.md` |
| Checks checkpoint | Sync phase 2.2 s on a quiet disk, 8–13 s on a busy shared one; interval 60 s | VM, one shared disk | `evidence/load/2026-12-16-checks-rocksdb.md` |
| `store-loader` | ~11,000/s per process; 4 processes ~45,000/s | VM, batch 20,000 | `evidence/load/2026-12-15-store-loader-20k.md` |

## Not confirmed

- Checks holding 20,000/s steadily with all stages, after state plateaus (needs several hours until all 50 million subscribers are seen) or for many hours after the window fills (the sender falls over after 6–30 min).
- Throughput after fix `12b44d1`: bulk late recharges had dropped the checks to 81/s (`evidence/load/2026-12-16-night-20k.md`); results are unchanged in `GeneratedDataIT`, speed not re-measured.
- Catch-up at 2× on 8 cores: CPU ran short.

## Sizing for 20,000/s (estimated)

| Component | Normal | Notes |
|---|---|---|
| `file-collector` | 1 core | — |
| Kafka | 1 core | 16+ partitions; retention ~50 GB is ~1 h of raw records, ~260 GB for 6 h |
| `parse-and-mask` | 1 core (2 with headroom) | — |
| `revenue-assurance-checks` | 3–4 cores (6–7 with headroom), parallelism ≥4 | State ~25 GB at a 1 h window (~135 GB at 6 h); SSD 2× state; 8–10 GB memory per worker; fix Flink max parallelism (default 128) before production |
| `store-loader`, ClickHouse | 2–3 cores | 14 days ≈ 24 billion rows ≈ 1 TB at 30–50 bytes/row |
| **Total** | **~8–10 cores, 32–40 GB, ~1 TB disk** | ~13–16 cores with headroom |

The VM (Standard_E8s_v5, 8 cores, 64 GB) sits at the lower edge of normal load and cannot hold 2× catch-up.

## Charging decisions under 50 ms (design)

> **Design only: not built, not measured.** The prototype has no online charging system (OCS); `billing-system-stub` (`simulator/src/opsim/ocs.py`) only holds balances and tariff versions for remediation. The operator's OCS makes every charging decision; this section states what its hot path needs and how this system stays off it. All numbers are estimates.

Targets: 1.5 billion events/day, P99 ≤ 50 ms, 99.99% availability, no LLM dependency.

### Hot path

- **Shard by subscriber, one writer per shard:** balances, reservations and tariff version in the leader's memory; no locks or cross-shard calls.
- **Tariffs in memory on every shard** (500 plans with versions, well under 1 GB).
- **No synchronous call outside the shard:** not Kafka, this system's stores, or the LLM.
- **Reservations bound the risk** (Diameter Gy / 5G Nchf quotas): a decision lost in failover costs at most the granted quota.

### Links to this system (asynchronous only)

If this system is down, charging is unaffected on every path.

| Direction | Path |
|---|---|
| OCS → this system | CDRs from the shard log via an outbox (≥ 24 h) to mediation, then `file-inbox` / `raw-queue` |
| Credits, settlement holds | `remediation-executor` after approval (ADR 0017), via the provisioning API; idempotent, rate-limited |
| Tariff rollback | Catalogue reactivates an earlier `config_version` under a higher `activation_seq`; shards apply only higher sequences between decisions and ack; unacked shards alarm. CDRs carry `config_version` (extends `docs/reference/contracts.md` 5) |
| LLM | None; its output reaches charging only through a person (ADR 0014) |

### Latency budget (P99, one region)

| Step | Budget |
|---|---|
| Network element → OCS front end | 5 ms |
| Front end → shard leader | 1 ms |
| Read state and tariff (memory) | < 1 ms |
| Rate and size the quota | 1–2 ms |
| Reserve; log on leader + one follower in another zone (group commit ≤ 2 ms) | 5–8 ms |
| Answer back | 5 ms |
| **Total** | **~17–22 ms**; ~28 ms left for queueing, pauses, one retry |

An overloaded shard refuses new sessions rather than queue past 50 ms.

### Durability

Answer only after the log entry is on 2 of 3 replicas (Raft-style); restore from snapshot plus log replay. CDRs are in the log, so none is lost once answered; resends are dropped by `record_id`.

### Capacity

| Quantity | Arithmetic | Result |
|---|---|---|
| Average rate | 1.5 billion ÷ 86,400 s | ~17,400/s |
| Peak requests | 20,000/s × up to 3 credit-control requests (start, update, end) | 60,000/s |
| Design rate | × 2 headroom | 120,000/s |
| Shards | 64 | ~1,900 requests/s and ~780,000 subscribers per leader |
| Subscriber state | 50 million × ~300 bytes | ~15 GB (~45 GB with 3 replicas) |
| Log writes | 120,000/s × ~200 bytes | ~24 MB/s (~375 KB/s per shard) |
| CDRs | 1.5 billion × ~500 bytes | ~750 GB/day; same for the 24 h outbox per region |

Machine count follows from a one-shard benchmark, not yet run.

### Availability 99.99% (~52.6 min/year)

- **In a region:** 3 replicas in 3 zones; leader failover in seconds affects one shard (1/64); a zone loss keeps every majority.
- **Across regions:** active-active, asynchronous replication; RPO seconds, bounded by quotas.
- **OCS unreachable:** network elements apply configured failure handling (default quota or refuse), an operator decision.
- **Changes:** shard by shard; tariff changes need no deploy.
- **The LLM and this system are outside the chain**; the copilot has its own 99.9% target.

### Before relying on this

Benchmark one shard at the design rate; drill leader, zone and region failover; agree with the operator's charging vendor what the existing OCS already does and the failure handling.

---

<a id="japanese"></a>

# 毎秒 2 万件への拡張

**結論。** 測った1コアあたりの処理量から、毎秒 2 万件には約 8〜10 コアが要る。計測の VM は 8 コア。最初に詰まるのは `revenue-assurance-checks`。全段を一緒に毎秒 2 万件で定常に流す試験は **していない**。50 ms 以内の課金判定は設計だけ(最後の節)。

## 方針

- **量に比例するのは記録の道だけ:** `file-inbox` → … → `analytics-store`(コンポーネントは `docs/architecture.md`)。
- **Kafka のパーティションで横に広げる:** 1つのパーティションの読み手は1つなので、パーティションを 4 から 16 以上にする(加入者の行き先が変わるので静かな時間に)。そのうえで検査の並列度と `store-loader` のプロセスを、その数まで足す。
- **検査の状態を window で限る**(ADR 0011):状態は window × 件数で増える。試作は 1 時間。本番の値は事業者と決める。
- **2 倍で見積もる**(「余裕」):止まったあとに取り戻すため。
- **検査に専用のディスクと CPU を持たせる:** 共用の VM では、ClickHouse のマージが検査の CPU を取り、ディスクの取り合いでチェックポイントが止まった。

## 測った値(2026-12-16 まで)

| コンポーネント | 結果 | 条件 | 記録 |
|---|---|---|---|
| `file-collector` | 1 プロセスで毎秒 約 18 万行 | 手元、目安 | 日付つきの記録なし |
| Kafka | 毎秒 2.5〜3 万件の出し入れで 0.2〜0.8 コア。ブローカー1台 | 目安 | 日付つきの記録なし |
| `parse-and-mask` | 約 1.05 コアで毎秒 約 2.9 万件 | 手元 4 コア、全段が動いている | `evidence/load/2026-12-15-checks-bottleneck.md` |
| `revenue-assurance-checks` | 3 分間 毎秒 約 2.8 万件(3.6〜4.5 コア、1 コア 約 7,000) | VM、window 6 時間、溜まりの取り戻し、状態が頭打ちになる前 | `evidence/load/2026-12-15-checks-vm-20k.md` |
| `revenue-assurance-checks` | 約 2 コアで毎秒 1.1〜1.6 万件(1 コア 6,000〜7,500)。window が埋まった後の 30 分で落ちない | VM、window 1 時間、全段で取り戻す(ClickHouse が 3 コア以上を取った) | `evidence/load/2026-12-16-night-20k.md` |
| 検査のチェックポイント | 同期の段階が、静かなディスクで 2.2 秒、混んだ共用のディスクで 8〜13 秒。間隔 60 秒 | VM、共用のディスク1本 | `evidence/load/2026-12-16-checks-rocksdb.md` |
| `store-loader` | 1 プロセス 毎秒 約 1.1 万件。4 プロセスで 約 4.5 万件 | VM、1回に 20,000 件 | `evidence/load/2026-12-15-store-loader-20k.md` |

## 確かめていないこと

- 全段を一緒に動かして、検査が毎秒 2 万件を定常で保つか。状態が頭打ちになった後(5,000 万人を見終えるまで数時間)も、window が埋まってから何時間も(送り手が 6〜30 分で落ちる)測れていない。
- `12b44d1` の直しの後の速さ:古いチャージがまとめて届くと検査が毎秒 81 件まで落ちていた(`evidence/load/2026-12-16-night-20k.md`)。`GeneratedDataIT` で結果は同じ。速さは測り直していない。
- 8 コアでの 2 倍の取り戻し:CPU が足りなかった。

## 毎秒 2 万件の見積もり(推定)

| コンポーネント | ふだん | 補足 |
|---|---|---|
| `file-collector` | 1 コア | — |
| Kafka | 1 コア | パーティション 16 以上。保持 約 50GB は生の記録の約 1 時間分、6 時間分なら約 260GB |
| `parse-and-mask` | 1 コア(余裕込み 2) | — |
| `revenue-assurance-checks` | 3〜4 コア(余裕込み 6〜7)、並列度 4 以上 | 状態は window 1 時間で約 25GB(6 時間で約 135GB)。SSD は状態の 2 倍。処理役ごとにメモリ 8〜10GB。Flink の最大並列度(既定 128)は本番の前に決める |
| `store-loader`、ClickHouse | 2〜3 コア | 14 日で約 240 億行、1 行 30〜50 バイトで約 1TB |
| **合計** | **約 8〜10 コア、32〜40GB、ディスク 約 1TB** | 余裕込みで約 13〜16 コア |

VM(Standard_E8s_v5、8 コア、64GB)は、ふだんの量の下の端で、2 倍の取り戻しは収まらない。

## 50 ms 以内の課金判定(設計)

> **設計だけ。作っていないし、測っていない。** 試作に課金システム(OCS)は無い。`billing-system-stub`(`simulator/src/opsim/ocs.py`)は是正のために残高と料金の版を持つだけ。事業者の課金システムがすべての課金判定をする。この節は、その速い道に何が要るかと、このシステムがその道に入らないことを書く。数字はすべて見積もり。

目標:1日 15 億件、P99 で 50 ms 以内、可用性 99.99%、LLM に依存しない。

### 速い道

- **加入者でシャードに分け、書き手は1つ:** 残高・予約・料金の版をリーダーのメモリに持つ。鍵も、ほかのシャードへの呼び出しも無い。
- **料金はすべてのシャードのメモリに**(料金プラン 500 とその版。1GB よりずっと小さい)。
- **シャードの外を同期で呼ばない:** Kafka も、このシステムのストアも、LLM も呼ばない。
- **予約で損を限る**(Diameter Gy / 5G Nchf の枠):切り替えで失われた判定でも、損は与えた枠まで。

### このシステムとのつながり(非同期だけ)

このシステムが止まっても、どの道でも課金に影響は無い。

| 向き | 道 |
|---|---|
| 課金システム → このシステム | CDR はシャードのログから outbox(24 時間以上)を通って仲介へ、そして `file-inbox` / `raw-queue` へ |
| 補償、精算の保留 | 承認の後に `remediation-executor` が(ADR 0017)、設定の API で送る。冪等で、速さに上限 |
| 料金の巻き戻し | 料金の一覧の管理が、前の `config_version` をより大きい `activation_seq` で有効にし直す。シャードは大きい番号だけを判定と判定のあいだで当てて返事をし、返事の無いシャードはアラームを上げる。CDR に `config_version` を持たせる(`docs/reference/contracts.md` 5章の拡張) |
| LLM | 無い。LLM の出力は人を通してしか課金に届かない(ADR 0014) |

### 遅れの割り当て(P99、1つの地域の中)

| 段 | 割り当て |
|---|---|
| 網の装置 → 課金システムの入り口 | 5 ms |
| 入り口 → シャードのリーダー | 1 ms |
| 状態と料金を読む(メモリ) | 1 ms 未満 |
| 料金を当て、枠の大きさを決める | 1〜2 ms |
| 予約し、リーダーと別のゾーンの従者1つのログに書く(まとめ書きは 2 ms 以内ごと) | 5〜8 ms |
| 答えを返す | 5 ms |
| **合計** | **約 17〜22 ms**。残りの約 28 ms は待ち・止まり・1回のやり直しのため |

詰まったシャードは、50 ms を超えて待たせず、新しいセッションを断る。

### 失わないこと

ログが3つの写しのうち2つに載ってから答える(Raft のような合意)。snapshot とログのやり直しで戻す。CDR はログにあるので、答えた後に失われない。送り直しは `record_id` で落とす。

### 量

| 量 | 計算 | 結果 |
|---|---|---|
| 平均の件数 | 15 億 ÷ 86,400 秒 | 毎秒 約 1.74 万件 |
| 山での要求 | 毎秒 2 万件 × 最大 3 回の課金の要求(始め、途中、終わり) | 毎秒 6 万回 |
| 設計の値 | × 2(余裕) | 毎秒 12 万回 |
| シャード | 64 | リーダー1つあたり毎秒 約 1,900 回、約 78 万加入者 |
| 加入者の状態 | 5,000 万 × 約 300 バイト | 約 15GB(写し3つで約 45GB) |
| ログの書き込み | 毎秒 12 万回 × 約 200 バイト | 毎秒 約 24MB(シャードあたり 約 375KB) |
| CDR | 15 億 × 約 500 バイト | 1日 約 750GB。24 時間分の outbox も地域ごとに同じ |

機械の台数は、シャード1つの試験で決まる。その試験はまだしていない。

### 可用性 99.99%(1年に約 52.6 分)

- **地域の中:** 写し3つを3つのゾーンに置く。リーダーは数秒で替わり、影響はそのシャード(64 分の 1)だけ。ゾーンを1つ失っても過半数が残る。
- **地域をまたいで:** active-active で、非同期で写す。RPO は数秒で、損は枠まで。
- **課金システムに届かないとき:** 網の装置が、設定した失敗の扱いをする(決まった枠で続けるか、断るか)。事業者が決める。
- **変更:** シャードごとに入れ替える。料金の変更にデプロイは要らない。
- **LLM とこのシステムは、この鎖に入らない。** copilot には別に 99.9% の目標がある。

### 頼る前にすること

シャード1つを設計の値で試す。リーダー・ゾーン・地域の切り替えを訓練する。事業者の課金システムの提供元と、いまの課金システムがすでにしていることと、失敗の扱いを決める。
