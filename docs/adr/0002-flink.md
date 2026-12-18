# ADR 0002: Run the on-arrival checks on Apache Flink

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15). The state in Context was narrowed by [ADR 0011](0011-bounded-subscriber-state.md) (2026-12-15).

## Context
The on-arrival checks read and write per-key state for every record: running balances for 50 million subscribers, recent usage for duplicate matching, and each device's previous sequence number. Peak is 20,000 records per second, and re-reads must not double-count. Since ADR 0011, duplicate and resend checks keep only hashes for a 1-hour arrival window.

## Options
1. Apache Flink (Java)
2. Kafka Streams (Java library)
3. A Python stream library (Quix Streams, Bytewax)

## Decision
Option 1. Ingestion (masking) and checks are separate Flink jobs.

Why: per-key state, checkpoint/restore and exactly-once output are built in. State is copied to an external store, so recovery stays fast as state grows; Kafka Streams replays a changelog. We could not confirm the Python libraries at this scale (one is single-vendor, one's developer has disbanded).

## Trade-offs
- Check code is Java; other services are Python, so two languages.
- Operating a Flink cluster adds burden.
- The comparison rests on secondary sources (articles, vendor comparisons), not the official documentation.

---

<a id="japanese"></a>

# ADR 0002: 到着時の検査は Apache Flink で動かす

状態: 採用(2026-12-15)。背景の状態は [ADR 0011](0011-bounded-subscriber-state.md)(2026-12-15)で絞った。

## 背景
到着時の検査は、1件ごとにキーごとの状態を読み書きする。加入者 5,000 万人分の残高の累計、重複照合のための直近の利用、装置ごとの直前の連番である。ピークは毎秒 2 万件で、読み直しても二重に数えてはならない。ADR 0011 以降、重複と再送の確かめは、届いた時刻で 1 時間の窓の hash だけを持つ。

## 選択肢
1. Apache Flink(Java)
2. Kafka Streams(Java のライブラリ)
3. Python のストリーム処理ライブラリ(Quix Streams、Bytewax)

## 決定
1 を採る。取り込み(マスク)と検査を、別々の Flink ジョブにする。

理由:キーごとの状態、状態の保存と復元、「ちょうど1回」の書き出しが組み込まれている。状態を外部の保存先へ写すので、状態が大きくなっても復元が速い。Kafka Streams は変更履歴の読み直しで復元する。Python のライブラリは、この規模での実績を確認できなかった(1社の保守のもの、開発元が解散したもの)。

## 引き換え
- 検査のコードは Java で、ほかのサービスは Python なので、言語が2つになる。
- Flink のクラスタを運用する負担が増える。
- 比較は二次情報(解説記事、ベンダーの比較)に基づき、公式文書では確かめていない。
