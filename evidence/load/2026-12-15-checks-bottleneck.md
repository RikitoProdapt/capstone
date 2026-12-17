# Checks bottleneck, and the decision to drop state that is no longer needed (2026-12-15)

_Japanese version below: [日本語](#japanese)_

A dated record. It stays as the facts at that time and is not rewritten later. `develop` at the time of measurement was `0dbdba9` (the checks code is this version).
The goal is to handle 20,000 usage records per second (`_scratch/plan.md` 15.3, 15.5).

## 1. Starting point: the checks on the VM read only 225 records per second

On the VM (4 cores, 32GB), we measured the rate of each stage (`deploy/azure/vm-rates.sh`).

- The checks read `ra.usage` at 74 records per second and `ra.recharge` at 151 records per second. Unread backlogs of 22.14 million and 2.66 million had built up.
- Inside the checks, only the per-subscriber checks (`subscriber-checks`) were busy (771 ms of every second). The reading in front of them was waiting almost all the time.
- Of 40 samples of the processing thread, 29 were in the middle of a RocksDB read (`RocksDB.get`). There were two places.
  - On every timer, it re-read all recharges waiting for a verdict (14 samples). As the waiting recharges pile up, reads grow with the square of their number.
  - The resend check (whether the same `record_id` already arrived) looked up keys that did not exist (11 samples).
- Reads from disk were 0 (the state was in the OS cache). The slowness was not the disk, but the number of reads and
  the CPU spent fetching and decompressing on each read.

What we fixed (`0dbdba9`): keep the arrival times of waiting recharges in the subscriber's metadata, and read only the ones whose time has come. Enable the RocksDB bloom filter.

## 2. Against the goal, the fix is not enough

Against 20,000 records per second, the checks on the VM fall short by about 90 times. Each record takes about 7–8 milliseconds, which is
abnormally heavy for Flink checks on RocksDB. Trial and error on the VM needs a redeploy each time and is slow, so we decided to **measure and fix locally until we have a realistic outlook**.

## 3. Measuring locally with production volume

For input we used the sender (`opsim-engine` in `simulator`). The sender builds production volume and delivers it the production way (usage records as files to the landing zone,
recharges and logs to Kafka). At first we started building a separate input tool, but the user pointed out that the sender already existed, and we stopped.

- World: 50 million subscribers, 4 devices each, 5,000 records per file, 20,000 records per second at peak (`opsim.generate --phase prepare`, 1 min 47 s; ledger 11GB).
- Receiving side: the same compose components as the VM (Kafka, intake, checks). The Flink jobs are locally built jars plugged into the same Flink image as the VM
  (`dev/compose.bench.yaml`). The collector ran locally.
- The sender ran in history mode (`--phase history --max-backlog 2000`). It waits when more than 2,000 files are queued in the landing zone, so
  it keeps flowing at the highest rate the receiving side can handle.
- The machine has 4 cores and 15GB (the same core count as the VM).

The VM data (`data/generated`) concentrated records on 7,043 subscribers (per subscriber per day: 355 usage records, 82 recharges).
That makes the per-subscriber state larger than reality, so to measure at production density we had to build a 50-million-subscriber world with the sender.

### We fixed the measurement method twice

| Method | What was wrong | Fix |
|---|---|---|
| Derive each consumer's read rate from the growth of the "committed offset" recorded in Kafka | Flink writes this offset only when a checkpoint completes. The value jumps, and gave impossible numbers such as intake reading 460,000 records per second | Take Flink's own counters (per-operator records in/out per second, busy time, backpressure time) from the job's REST API |
| Measure the checks rate while the sender, collector, intake and checks all run at once | All of them compete for the 4 cores, and the checks got only about 1.5 cores. State also keeps growing, so before and after a fix cannot be compared | Build up about 23 million records in `ra.usage`, then stop the sender, collector and intake; empty the checks state for every trial and have it read the same input from the start, the same amount |

## 4. Results

### With everything running at once (Flink counters)

| Stage | Records per second | Busy | CPU |
|---|---|---|---|
| Intake | about 29,000 | 60% in the parse-and-mask part | about 1.05 cores |
| Per-subscriber checks | about 7,200 | 99% (saturated) | about 1.55 cores for the whole checks job |

The per-subscriber checks saturate first. Intake exceeds 20,000 records/s even with this CPU share.

### With only the checks running (parallelism 2, TaskManager memory 2GB = same as the VM)

It processed the first 5.28 million records from empty state in 123 seconds (including startup). **About 43,000 records per second**, with about 3.3 cores of TaskManager CPU.

We then had it read 20 million records and recorded the rate and the state size every 30 seconds.

| State size | Rate (records/s) |
|---|---|
| 0.4–1.3GB | 35,000–54,000 |
| 1.6GB | 29,000 |
| 2.0GB | 22,000 |
| 2.4GB | 16,000 |
| 2.9GB | 12,000 |
| 3.3–3.5GB | 5,000–8,000 |

**Once the state exceeded the memory given to RocksDB (about 0.3GB per slot), the rate kept falling.** With state of only 3.5GB it dropped to about 1/10.
State is about 280 bytes per record (from a measured ~2.3GB at 23 million records).

## 5. The decision to drop state that is no longer needed

### What was wrong

The checks kept the contents of usage records, including normal ones, **uniformly for 7 days (the retention period)**. State size is set by "records per second × retention period";
at 20,000 records/s that is about 12 billion records, **about 3.4TB**. If either the days or the flow grows, it grows with it. As the measurements in 4 show, the larger the state,
the heavier each record becomes, so this is not sustainable in either volume or speed. Changing the store (RocksDB) hits the same problem if it holds the same amount.

### We changed the question

Instead of "which store should hold it", starting from the user's question "can't we just keep discarding the normal ones?", we recounted **for each record, what it is needed for and until when**.
There were three reasons for keeping 7 days, and each needed a different period.

| Reason it was kept | What goes wrong if it is discarded | Period actually needed |
|---|---|---|
| Resend check | A resend of the same record is added twice to the balance ledger and raises a false balance alarm | Until the balance for that interval has been judged |
| Duplicate charge | A duplicate that arrives later is missed | While duplicates can still arrive |
| Re-judging when a tariff arrives late | A backdated price change cannot be re-applied to records that were judged normal | Depends on how far back tariffs can arrive |

Judging the charge itself does not require keeping records. Even if resent, the same record gets the same `finding_id`, so the result stays as one.
All normal records are in ClickHouse anyway, so discarding them causes no problem for audit or re-investigation.

### What we decided (ADR 0011)

- Discard the contents of usage judged normal once judged. Keep only those that produced a finding, for resolution and correction.
- Keep the resend check and the duplicate fingerprints for only 6 hours. Keep them as digests, not contents.
- For re-judging when a tariff arrives late, pull the relevant usage from ClickHouse and feed it back into the checks (new versions are rare).
- 6 hours is a provisional value. The period needed in production depends on the operator's actual delays and resends, which we cannot know here. The period is configurable, and state
  grows only linearly with "period × records per second", so we will set the value and the machine count once it is known (`_scratch/to-confirm.md`).

### Outlook (20,000 records/s, 50 million subscribers. Estimates; to be confirmed with the same method after building)

| | State |
|---|---|
| Before (everything for 7 days) | about 3.4TB |
| Everything for 1 day | about 480GB |
| Tariffs via ClickHouse, fingerprints for 1 day | about 100–160GB |
| Same, with fingerprints and IDs as digests | about 60–80GB |
| **Same, with 6 hours (decided)** | **about 30–60GB** |

State does not grow over days (it plateaus at the window). At this size, a few TaskManagers with large memory can keep most of the state in the RocksDB cache.
We expect it to fall in the fast region of the measurements in 4 (10,000+ records/s per core); as a guide, 2–3 cores for the per-subscriber checks and 6–8 cores for the whole receiving side.

## 6. Not yet confirmed

- State size and rate after changing to the design in 5 (measure with the same procedure).
- The breakdown of the state (what share is usage contents, fingerprints, ledger). The outlook was derived from an estimated breakdown.
- When replaying tariffs from ClickHouse, a mechanism that confirms "all usage judged by the checks before the tariff arrived has landed in ClickHouse" before replaying.
- Records that arrive more than 6 hours late are not reflected in the streaming checks (balance, duplicate, resend). There is no daily reconciliation that picks them up yet.
- Confirmation on the VM.

---

<a id="japanese"></a>

# 検査(checks)のボトルネックと、要らなくなった状態を捨てる判断(2026-12-15)

日付つきの記録。その時点の事実として残し、後から書き換えない。測った時の `develop` は `0dbdba9`(検査のコードはこの版)。
目標は、利用記録を毎秒 2 万件さばくこと(`_scratch/plan.md` 15.3、15.5)。

## 1. 始まり: VM の検査が毎秒 225 件しか読めていなかった

VM(4 コア、32GB)で、各段の速さを測った(`deploy/azure/vm-rates.sh`)。

- 検査は `ra.usage` を毎秒 74 件、`ra.recharge` を毎秒 151 件読み、未読が 2,214 万件と 266 万件たまっていた。
- 検査の中で忙しいのは加入者ごとの検査(`subscriber-checks`)だけ(1秒のうち 771 ms)。その手前の読み込みは、ほぼずっと待たされていた。
- 処理のスレッドの様子を 40 回とると、29 回が RocksDB からの読み出し(`RocksDB.get`)の途中だった。場所は2つ。
  - 判定を待つチャージを、タイマーのたびに全部読み直していた(14 回)。待ちが積もると、読み出しが待ちの数の2乗で増える。
  - 再送の確かめ(同じ `record_id` が来たか)で、無いキーを引いていた(11 回)。
- ディスクからの読み出しは 0 だった(状態は OS のキャッシュに載っていた)。遅いのはディスクではなく、読み出しの回数と、
  そのたびの取り出し・解凍の CPU。

直したこと(`0dbdba9`): 待っているチャージの届いた時刻を加入者の管理情報に持ち、時刻が来たものだけ読む。RocksDB のブルームフィルタを有効にする。

## 2. 目標に照らすと、直しても足りない

毎秒 2 万件に対して、VM の検査は約 90 倍足りない。1件あたり約 7〜8 ミリ秒かかっており、RocksDB を使う Flink の検査としては
異常に重い。VM で試行錯誤すると1回ごとに載せ替えが要って遅いので、**見込みが立つまで手元で測り、直す**ことにした。

## 3. 手元で、本番の量を流して測る

入力には送り手(`simulator` の `opsim-engine`)を使った。送り手は本番の量で作り、本番の届け方(利用記録はファイルで受け口に、
チャージとログは Kafka に)で届けられる。最初に入力の道具を別に作りかけたが、送り手が既にあると本人に指摘されて、やめた。

- 世界: 加入者 5,000 万人、装置は 4 台ずつ、1 ファイル 5,000 件、山で毎秒 2 万件(`opsim.generate --phase prepare`、1 分 47 秒。台帳 11GB)。
- 受ける側: VM と同じ compose の部品(Kafka、取り込み、検査)。Flink のジョブは手元で作った jar を VM と同じ Flink のイメージに差し込む
  (`dev/compose.bench.yaml`)。拾い手(collector)は手元で動かした。
- 送り手は過去づくり(`--phase history --max-backlog 2000`)で流した。受け口に溜まったファイルが 2,000 を超えると待つので、
  受ける側がさばける上限の速さで流れ続ける。
- 機械は 4 コア、15GB(VM と同じコア数)。

VM のデータ(`data/generated`)は加入者 7,043 人に記録が集中していた(1人あたり1日に利用 355 件、チャージ 82 件)。
加入者ごとの状態が現実より大きくなるので、本番の濃さで測るには送り手で 5,000 万人の世界を作る必要があった。

### 測り方を2度直した

| 測り方 | 何がまずかったか | 直し方 |
|---|---|---|
| Kafka に記録された「読み終えた位置」の増えで、係の読む速さを出す | Flink がこの位置を書くのはチェックポイントの完了時だけ。値が跳ねて、取り込みが毎秒 46 万件読んだような、ありえない数字が出た | Flink 自身の数え(各部分の毎秒の受け取り・送り出し、忙しさ、詰まり待ち)を、ジョブの REST から取る |
| 送り手・拾い手・取り込み・検査を同時に動かしたまま、検査の速さを測る | 4 コアを全部で取り合い、検査に 1.5 コアほどしか回っていなかった。状態も増え続けるので、直す前と後を比べられない | `ra.usage` に約 2,300 万件ためてから送り手・拾い手・取り込みを止め、試すたびに検査の状態を空にして、同じ入力を先頭から同じ量読ませる |

## 4. 結果

### 全部を同時に動かしたとき(Flink の数え)

| 段 | 毎秒の件数 | 忙しさ | CPU |
|---|---|---|---|
| 取り込み | 約 29,000 | 解く・マスクする部分が 60% | 約 1.05 コア |
| 加入者ごとの検査 | 約 7,200 | 99%(頭打ち) | 検査全体で約 1.55 コア |

最初に詰まるのは加入者ごとの検査。取り込みはこの CPU の取り分でも 2 万件/秒を超えている。

### 検査だけを動かしたとき(並列度 2、処理役のメモリ 2GB = VM と同じ)

先頭 528 万件を、状態なしから 123 秒(起動込み)で処理した。**毎秒約 4.3 万件**、処理役の CPU は約 3.3 コア。

続けて 2,000 万件を読ませ、30 秒ごとの速さと状態の大きさを記録した。

| 状態の大きさ | 速さ(件/秒) |
|---|---|
| 0.4〜1.3GB | 3.5 万〜5.4 万 |
| 1.6GB | 2.9 万 |
| 2.0GB | 2.2 万 |
| 2.4GB | 1.6 万 |
| 2.9GB | 1.2 万 |
| 3.3〜3.5GB | 0.5 万〜0.8 万 |

**状態が RocksDB に渡したメモリ(1 スロットあたり約 0.3GB)を超えてから、速さが下がり続けた。** 状態がわずか 3.5GB で約 1/10 になった。
状態は 1 件あたり約 280 バイト(2,300 万件の時点で約 2.3GB の実測から)。

## 5. 要らなくなった状態を捨てる判断

### 何がまずかったか

検査は、利用記録の中身を、正常なものも含めて**一律に 7 日(保持期間)持っていた**。状態の大きさは「毎秒の件数 × 保持期間」で決まり、
2 万件/秒では約 120 億件、**約 3.4TB** になる。日数か流量のどちらかが伸びれば、そのまま膨らむ。4 の測定のとおり、状態が大きいほど
1 件あたりが重くなるので、量と速さの両方で持続可能でない。置き場(RocksDB)を替えても、同じ量を持てば同じ問題にぶつかる。

### 問いを変えた

「どの置き場に持つか」ではなく、本人の「正常なものは、どんどん捨てていけないのか」から、**記録ごとに、何のために、いつまで要るのか**を
数え直した。7 日持っていた理由は3つあり、それぞれ要る期間が違った。

| 持っていた理由 | 捨てると困ること | 本当に要る期間 |
|---|---|---|
| 再送の確かめ | 同じ記録の再送を、残高の台帳に二重に足して、誤った残高のアラームを出す | その区間の残高を判定し終えるまで |
| 重複課金 | 後から届いた複製を見逃す | 複製が届きうる間 |
| 料金表が後から届いたときの判定し直し | さかのぼった料金の変更を、正常だった記録に当て直せない | 料金表がどれだけさかのぼって届くか次第 |

料金の判定そのものには、記録を持つ必要がない。再送されても同じ記録には同じ `finding_id` が付くので、結果は1つに収まる。
正常な記録はどのみち ClickHouse に全部入っているので、捨てても監査や調べ直しで困らない。

### 決めたこと(ADR 0011)

- 正常と判定した利用の中身は、判定したら捨てる。finding を出したものだけ、解消・訂正のために残す。
- 再送の確かめと重複の指紋は 6 時間だけ持つ。中身ではなく要約値で持つ。
- 料金表が後から届いたときの判定し直しは、ClickHouse から該当する利用を引いて、検査に流し直す(版が出るのはまれ)。
- 6 時間は仮の値。本番で要る期間は事業者の遅延と再送の実態で決まり、ここでは分からない。期間は設定で変えられ、状態は
  「期間 × 毎秒の件数」でまっすぐ伸びるだけなので、分かった時点で値と台数を合わせる(`_scratch/to-confirm.md`)。

### 見込み(2 万件/秒、5,000 万加入者。推定。作ったあとに同じ方法で確かめる)

| | 状態 |
|---|---|
| これまで(全部を 7 日) | 約 3.4TB |
| 全部を 1 日 | 約 480GB |
| 料金表は ClickHouse、指紋は 1 日 | 約 100〜160GB |
| 同上で、指紋と ID を要約値に | 約 60〜80GB |
| **同上で 6 時間(決めたもの)** | **約 30〜60GB** |

日がたっても状態は増えない(窓の分で頭打ち)。この大きさなら、メモリの大きい処理役の数台で、状態の大半を RocksDB のキャッシュに
載せられる。4 の測定の速い領域(1 コアで 1 万件/秒以上)に入る見込みで、加入者ごとの検査に 2〜3 コア、受ける側の全体で 6〜8 コアが目安。

## 6. まだ確かめていないこと

- 5 の作りに直したあとの、状態の大きさと速さ(同じ手順で測る)。
- 状態の内訳(利用の中身、指紋、台帳が、それぞれ何割か)。見込みは内訳を推定して出した。
- 料金表を ClickHouse から流し直すとき、「料金表が届く前に検査が判定した利用が、全部 ClickHouse に入った」ことを確かめてから流す仕組み。
- 6 時間より遅れて届いた記録は、流れの中の検査(残高、重複、再送)に反映されない。日ごとの突き合わせで拾う作りは、まだ無い。
- VM の上での確かめ。
