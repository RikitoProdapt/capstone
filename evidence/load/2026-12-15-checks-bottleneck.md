# Checks bottleneck at production density (2026-12-15)

_Japanese version below: [日本語](#japanese)_

Requirement: "Report throughput, P50 and P95 latency and error rate, identify the first bottleneck, and explain why." Result: the first bottleneck is the per-subscriber checks, slowed by their own state size. The fix is [ADR 0011](../../docs/adr/0011-bounded-subscriber-state.md).

## Conditions
- Commit `0dbdba9`; local machine, 4 cores, 15GB; the VM's compose components with locally built Flink jobs (`dev/compose.bench.yaml`).
- Input: the sender (`opsim-engine`), 50 million subscribers, 4 devices each, peak 20,000/s, run as `--phase history --max-backlog 2000` (flows as fast as the receiver absorbs). Not the VM data set (7,043 subscribers, far denser per subscriber than production).
- Rates from Flink's REST counters.
- Checks-only runs: about 23 million records queued in `ra.usage`, other stages stopped, state emptied before each trial; parallelism 2, TaskManager 2GB (as on the VM).
- Throughput only; latency and error rate were not measured here.

## Results
### Everything running at once

| Stage | Records per second | Busy | CPU |
|---|---|---|---|
| Intake | about 29,000 | 60% in parse-and-mask | about 1.05 cores |
| Per-subscriber checks | about 7,200 | 99% (saturated) | about 1.55 cores for the whole checks job |

### Checks only
From empty state: about 43,000/s on about 3.3 cores (5.28 million records in 123 s with start-up). Then 20 million records, sampled every 30 s:

| State size | Rate (records/s) |
|---|---|
| 0.4–1.3GB | 35,000–54,000 |
| 1.6GB | 29,000 |
| 2.0GB | 22,000 |
| 2.4GB | 16,000 |
| 2.9GB | 12,000 |
| 3.3–3.5GB | 5,000–8,000 |

## Reading
- The per-subscriber checks saturate first; intake exceeds 20,000/s.
- Why: once state exceeds RocksDB's memory (about 0.3GB per slot), the rate keeps falling, to about 1/10 at 3.5GB. State is about 280 bytes per record.
- The checks kept every usage record for 7 days: about 3.4TB at 20,000/s, growing with flow and days, in any store.
- Strategy (ADR 0011): drop normal records once judged, keep resend and duplicate fingerprints as digests for a short window, re-feed from ClickHouse when a tariff arrives late. Estimated state at 20,000/s and 50 million subscribers:

| Design | State (estimate) |
|---|---|
| Everything for 7 days (before) | about 3.4TB |
| Everything for 1 day | about 480GB |
| Normal records dropped, digests, 6-hour window | about 30–60GB |

At that size a few TaskManagers keep most state in the RocksDB cache, in the fast region above: about 2–3 cores for the per-subscriber checks, 6–8 for the receiving side.

## Notes
- Before this run the VM checks read only 225 records/s. `0dbdba9` removed two RocksDB read hot spots (re-reading waiting recharges on every timer; resend lookups of missing keys), which still left them about 90× short.
- The window here was 6 hours; ADR 0011 later set the default to 1 hour (about 25GB estimated).
- Later VM measurements of this design: [checks at 20,000/s](2026-12-15-checks-vm-20k.md), [overnight run](2026-12-16-night-20k.md), [state breakdown](2026-12-16-checks-rocksdb.md).

---

<a id="japanese"></a>

# 本番の濃さでの検査(checks)のボトルネック(2026-12-15)

要求:「スループット、P50 と P95 の待ち時間、エラー率を報告し、最初のボトルネックを特定して理由を説明する」。結果: 最初のボトルネックは加入者ごとの検査で、遅くするのは自分の状態の大きさ。直し方は [ADR 0011](../../docs/adr/0011-bounded-subscriber-state.md)。

## 条件
- コミット `0dbdba9`。手元の機械、4 コア、15GB。VM と同じ compose の部品に、手元で作った Flink のジョブを差し込んだ(`dev/compose.bench.yaml`)。
- 入力: 送り手(`opsim-engine`)。加入者 5,000 万人、装置は 4 台ずつ、山で毎秒 2 万件。`--phase history --max-backlog 2000` で流した(受ける側がさばける速さで流れる)。VM のデータ(加入者 7,043 人。1人あたりが本番よりずっと濃い)は使っていない。
- 速さは Flink の REST の数えから取った。
- 検査だけの回: `ra.usage` に約 2,300 万件ためて、ほかの段は止め、試すたびに状態を空にした。並列度 2、処理役のメモリ 2GB(VM と同じ)。
- 測ったのはスループットだけ。待ち時間とエラー率はここでは測っていない。

## 結果
### 全部を同時に動かしたとき

| 段 | 毎秒の件数 | 忙しさ | CPU |
|---|---|---|---|
| 取り込み | 約 29,000 | 解く・マスクする部分が 60% | 約 1.05 コア |
| 加入者ごとの検査 | 約 7,200 | 99%(頭打ち) | 検査全体で約 1.55 コア |

### 検査だけ
状態なしから、約 3.3 コアで毎秒約 4.3 万件(528 万件を起動込み 123 秒)。続けて 2,000 万件を読ませ、30 秒ごとに見た:

| 状態の大きさ | 速さ(件/秒) |
|---|---|
| 0.4〜1.3GB | 35,000〜54,000 |
| 1.6GB | 29,000 |
| 2.0GB | 22,000 |
| 2.4GB | 16,000 |
| 2.9GB | 12,000 |
| 3.3〜3.5GB | 5,000〜8,000 |

## 読み方
- 最初に頭打ちになるのは加入者ごとの検査。取り込みは毎秒 2 万件を超える。
- 理由: 状態が RocksDB に渡したメモリ(1 スロットあたり約 0.3GB)を超えると速さが下がり続け、3.5GB で約 1/10 になる。状態は 1 件あたり約 280 バイト。
- 検査は利用記録を全部 7 日持っていた。毎秒 2 万件で約 3.4TB になり、流量と日数に合わせて膨らむ。どの置き場でも同じ。
- 方針(ADR 0011): 正常と判定した記録は捨て、再送と重複の指紋は要約値で短い窓の間だけ持ち、料金表が後から届いたら ClickHouse から流し直す。毎秒 2 万件、加入者 5,000 万人での状態の推定:

| 作り | 状態(推定) |
|---|---|
| 全部を 7 日(これまで) | 約 3.4TB |
| 全部を 1 日 | 約 480GB |
| 正常な記録は捨て、要約値、窓 6 時間 | 約 30〜60GB |

この大きさなら、処理役の数台で状態の大半を RocksDB のキャッシュに載せられ、上の速い領域に入る。目安は加入者ごとの検査に 2〜3 コア、受ける側の全体で 6〜8 コア。

## 注
- この回の前、VM の検査は毎秒 225 件しか読めていなかった。`0dbdba9` で RocksDB の読み出しの多い所を2つ取り除いた(タイマーのたびに待っているチャージを読み直す、再送の確かめで無いキーを引く)が、まだ約 90 倍足りなかった。
- ここでの窓は 6 時間。のちに ADR 0011 で既定を 1 時間にした(推定で約 25GB)。
- この作りを、その後 VM で測った記録: [毎秒 2 万件での検査](2026-12-15-checks-vm-20k.md)、[夜通しの試験](2026-12-16-night-20k.md)、[状態の内訳](2026-12-16-checks-rocksdb.md)。
