# Checks throughput after capping state with the window (2026-12-15, afternoon)

_Japanese version below: [日本語](#japanese)_

> **Superseded** by [`evidence/load/2026-12-15-checks-vm-20k.md`](../load/2026-12-15-checks-vm-20k.md) and [`evidence/load/2026-12-16-checks-rocksdb.md`](../load/2026-12-16-checks-rocksdb.md); kept as a dated record, not relied on.

A dated record. It stays as the facts at that time and is not rewritten later. The previous record is `2026-12-15-checks-bottleneck.md`.
`develop` at the time of measurement was `848ec8f` (the ADR 0011 design and the fixes in chapter 3 of this record).

## 1. Method

- Locally (4 cores, 15GB), we brought up the receiving side (Kafka, intake, checks) with compose (`dev/compose.bench.yaml`), ran a world of
  50 million subscribers at 20,000 records per second at peak from the sender for about 25 minutes, and built up 21.4 million `ra.usage` and 4.1 million `ra.recharge` records.
- We stopped the sender, collector and intake, restarted only the checks from empty state, and had it read the accumulated `ra.*` from the start (to give the CPU to the checks).
- The window was temporarily 5 minutes (`CHECKS_SUBSCRIBER_WINDOW_MINUTES=5`). The production value is unknown, so a short window lets us see "whether state plateaus"
  in a short time. State size scales proportionally with window × records per second.
- TaskManager memory 10GB, with a 0.7 share given to RocksDB (about 6GB).
- Throughput is the difference every 30 seconds in Flink's counter (records received by the per-subscriber checks). State is the sum of RocksDB's
  `estimate-live-data-size` over each kind of state.

### Caveats on the method

- The input changes partway through. The recharges (4.1 million) are read in the first ~3 minutes, after which there is only usage. Do not compare the rate in the first
  few minutes, when recharges and usage are mixed, with the usage-only rate.
- The input is fully read in about 17 minutes. Of the 50 million subscribers, not-yet-seen subscribers keep appearing until the end (still warming up).

## 2. Findings

### Memory was not the cause

With 2GB per TaskManager (about 0.6GB for RocksDB), the rate fell as state grew, so we suspected a memory shortage. Even with 10GB (about 6GB), it fell the same way
at 1.5GB of state (which fits in the cache).

### Cause 1: pruning scanned the whole subscriber state on almost every record

About half of the processing thread was inside `prune`, reading the per-subscriber state with a RocksDB iterator. `prune` runs on that subscriber's next record
every time 1/8 of the window has passed. With records spread over 50 million subscribers, it runs on almost every record and creates an iterator each time.

- Fixed (`d53ba88`): keep the arrival and processing times of recharge points in the same order as the key list in the metadata, and decide the foldable range from there.
  Recharge dedup IDs and fingerprints are not discarded by pruning; they are left to per-entry TTL.
- Fixed (`848ec8f`): if there are no rows or recharges that arrived before the window, do not read the ledger. If nothing is folded, do not rewrite the recharge points.

### Effect (same conditions, same elapsed time)

| Elapsed | Before the fix | After stopping full scans | After also not reading the ledger |
|---|---|---|---|
| about 1 min | — | 54,000 records/s | 61,000 records/s |
| about 2.3 min | — | 37,000 records/s | 52,000 records/s |
| about 5 min | 23,000 records/s | 31,000 records/s | 31,000 records/s |
| about 7 min | 14,000 records/s | 20,000 records/s | 25,000 records/s |

### State plateaued

With a 5-minute window, it stopped at 2.4–2.8GB from about 8–11 minutes. The ledger is folded by the window and shrinks (e.g. 554MB → 326MB).
The per-subscriber metadata grows only as not-yet-seen subscribers appear (expected to stop at about 3GB once all 50 million have been seen).

### Throughput keeps declining slowly after the plateau

After the plateau, it declined slowly from 22,000 to 15,000–17,000 records per second. The 30-second values swing widely, between 10,000 and 20,000 records per second.
With this method we cannot tell whether this is due to warming up (new subscribers keep appearing) or a real continuing decline.

### Expired entries remain in RocksDB

- All 4.06 million recharge dedup IDs remained even 10 minutes (the TTL) after the recharges were fully read. In a column family with no writes,
  compaction does not run, and expired entries are not removed. For fingerprints too, about 1.5–1.6 times the number that should be live (the number written in the last 10 minutes) remained.
- They are not visible on read, so results do not change. Most fingerprint reads are "not found" answered immediately by the bloom filter, so
  we believe the impact on speed is small (not measured). It does affect volume (disk, memory).
- We tried the TTL setting that runs compaction at the same interval as the TTL (periodic compaction), but it did not shrink within 16 minutes
  (local branch `ttl-compaction`, not merged into develop).

### Tried and did not help

- Merging the metadata and the fingerprint into one value (to reduce reads and writes per record): a few % faster at first, slower in the second half. The metadata value
  grew (about 0.5GB → 1.2GB), and rebuilding it each time cancelled out the saved reads. Discarded.

## 3. Outlook (estimates)

- After the plateau, the per-subscriber checks do 6,000–8,000 records per second per core. 20,000 records per second needs 3–4 cores. Adding intake (about 28,000 records per core),
  Kafka, the collector and the loader, the whole receiving side needs 7–8 cores.
- State for a 1-hour window at 20,000 records per second: the window-bound part (about 1.8GB for 5 minutes) × 12, plus the per-subscriber part (about 3GB for 50 million subscribers), about 25GB.

## 4. Not yet confirmed

- Whether throughput holds steady when input runs without interruption until all 50 million subscribers have been seen (several hours at 20,000 records per second) (the overnight test).
- A reliable way to remove expired entries (e.g. keeping recharge dedup IDs inside the metadata).
- 20,000 records/s with all stages of the receiving side (collector, intake, loader, ClickHouse) running at once. The loader has never been measured yet.

---

<a id="japanese"></a>

# 検査(checks)の状態を window で頭打ちにした後の throughput(2026-12-15 午後)

> **置き換わった記録。** 今は [`evidence/load/2026-12-15-checks-vm-20k.md`](../load/2026-12-15-checks-vm-20k.md)、[`evidence/load/2026-12-16-checks-rocksdb.md`](../load/2026-12-16-checks-rocksdb.md) を見る。日付つきの記録として残すだけで、根拠にしない。

日付つきの記録。その時点の事実として残し、後から書き換えない。前の記録は `2026-12-15-checks-bottleneck.md`。
測った時の `develop` は `848ec8f`(ADR 0011 の作りと、この記録の 3 章の直し)。

## 1. 測り方

- 手元(4 コア、15GB)に受ける側(Kafka、取り込み、検査)を compose で起こし(`dev/compose.bench.yaml`)、送り手から
  5,000 万加入者・山で毎秒 2 万件の世界を約 25 分流して、`ra.usage` 2,140 万件と `ra.recharge` 410 万件をためた。
- 送り手・拾い手・取り込みを止め、検査だけを状態なしで起こし直して、たまった `ra.*` を先頭から読ませた(CPU を検査に渡すため)。
- window は一時的に 5 分(`CHECKS_SUBSCRIBER_WINDOW_MINUTES=5`)。本番の値は分からないので、短い window で「状態が頭打ちになるか」を
  短時間で見る。状態の大きさは window × 毎秒の件数で比例して直せる。
- 処理役のメモリは 10GB、RocksDB に回す割合 0.7(約 6GB)。
- throughput は Flink の数え(加入者ごとの検査が受けた数)を 30 秒ごとに差し引いた値。状態は RocksDB の
  `estimate-live-data-size` を状態の種類ごとに足した値。

### 測り方の注意

- 入力の中身が途中で変わる。チャージ(410 万件)は最初の約 3 分で読み終わり、その後は利用だけになる。チャージと利用が混ざった
  最初の数分の速さと、利用だけの速さを比べないこと。
- 入力は約 17 分で読み切る。5,000 万人のうち、まだ見ていない加入者が最後まで現れ続ける(暖まり途中)。

## 2. 分かったこと

### メモリは原因ではなかった

処理役 2GB(RocksDB に約 0.6GB)のときに速さが状態の増加とともに落ちたので、メモリ不足を疑った。10GB(約 6GB)に増やしても、
状態 1.5GB(キャッシュに収まる)で同じように落ちた。

### 原因 1: 掃除(prune)が、ほぼ毎回の記録で加入者の状態を総なめしていた

処理スレッドの約半分が `prune` の中で、加入者ごとの状態を RocksDB の iterator で読んでいた。`prune` は window の 1/8 が進むたびに、
その加入者の次の記録で動く。5,000 万人に記録が散ると、ほぼ毎回の記録で動き、そのたびに iterator を作る。

- 直した(`d53ba88`): チャージの点の届いた時刻と処理した時刻を管理情報のキーの一覧と同じ並びに持ち、そこから畳める範囲を決める。
  チャージの dedup の ID と fingerprint は、掃除では捨てずに項目ごとの TTL に任せる。
- 直した(`848ec8f`): window より前に届いた行もチャージも無ければ、ledger を読まない。何も畳まなければチャージの点を書き直さない。

### 効き目(同じ条件、同じ経過時間)

| 経過 | 直す前 | 総なめをやめた後 | ledger も読まない後 |
|---|---|---|---|
| 約 1 分 | — | 5.4 万件/秒 | 6.1 万件/秒 |
| 約 2.3 分 | — | 3.7 万件/秒 | 5.2 万件/秒 |
| 約 5 分 | 2.3 万件/秒 | 3.1 万件/秒 | 3.1 万件/秒 |
| 約 7 分 | 1.4 万件/秒 | 2.0 万件/秒 | 2.5 万件/秒 |

### 状態は頭打ちになった

window 5 分で、約 8〜11 分から 2.4〜2.8GB で止まった。ledger は window で畳まれて減る(例: 554MB → 326MB)。
加入者ごとの管理情報は、まだ見ていない加入者が現れる分だけ増える(5,000 万人を見終えれば約 3GB で止まる見込み)。

### throughput は、頭打ちの後も緩く下がる

頭打ちの後、毎秒 2.2 万件から 1.5〜1.7 万件へ緩く下がった。30 秒ごとの値は毎秒 1〜2 万件と大きく揺れる。
この測り方では、暖まり途中(新しい加入者が現れ続ける)によるものか、本当に下がり続けるのかを区別できない。

### 切れた項目が RocksDB に残る

- チャージの dedup の ID は、チャージを読み終えて 10 分(TTL)たっても 406 万件が全部残った。書き込みの無い column family では
  compaction が走らず、切れた項目が消えない。fingerprint も、生きているはずの数(直近 10 分に書いた数)の約 1.5〜1.6 倍が残った。
- 読むときには見えないので結果は変わらない。fingerprint の読み出しのほとんどは「無い」でブルームフィルタが即答するので、
  速さへの影響は小さいとみている(測っていない)。量(ディスク、メモリ)には効く。
- TTL の設定で compaction を TTL と同じ間隔で走らせる指定(periodic compaction)を試したが、16 分の間に減らなかった
  (手元の枝 `ttl-compaction`、develop には入れていない)。

### 試して効かなかったもの

- 管理情報と fingerprint を1つの値にまとめる(1件ごとの読み書きを減らす): 最初は数% 速く、後半は遅くなった。管理情報の値が
  大きくなり(約 0.5GB → 1.2GB)、毎回の組み直しが減った読み出しを打ち消した。捨てた。

## 3. 見込み(推定)

- 加入者ごとの検査は、頭打ちの後で 1 コアあたり毎秒 6,000〜8,000 件。毎秒 2 万件には 3〜4 コア。取り込み(1 コアで約 2.8 万件)、
  Kafka、拾い手、入れ手を合わせて、受ける側の全体で 7〜8 コア。
- window 1 時間・毎秒 2 万件の状態は、窓で決まる部分(5 分で約 1.8GB)× 12 と、加入者ごとの分(5,000 万人で約 3GB)で約 25GB。

## 4. まだ確かめていないこと

- 入力を途切れさせずに、5,000 万人を見終えるまで(毎秒 2 万件で数時間)流したときに、throughput が一定に保たれるか(夜間の試験)。
- 切れた項目を確実に消す方法(チャージの dedup の ID を管理情報の中に持つ、など)。
- 受ける側の全段(拾い手、取り込み、入れ手、ClickHouse)を同時に動かした 2 万件/秒。入れ手はまだ一度も測っていない。
