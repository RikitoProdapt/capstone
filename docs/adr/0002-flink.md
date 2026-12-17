# ADR 0002: Run the on-arrival checks on Apache Flink

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15). The state described in Context was narrowed by ADR 0011 (2026-12-15).

## Context
The on-arrival checks read and write large state for every record. They hold running balance totals for 50 million subscribers, several days of usage records for duplicate matching, and the previous sequence number for each device. The peak is 20,000 records per second. Records must not be counted twice even when re-read.

(2026-12-15) ADR 0011 changed this: usage contents are no longer kept for days. Resend checking and duplicate matching keep only hashes, for a 1-hour window measured by arrival time, and the balance ledger is collapsed beyond that window.

## Options
1. Apache Flink (Java)
2. Kafka Streams (a Java library)
3. A Python stream processing library (Quix Streams, Bytewax, etc.)

## Decision
We adopt option 1. Ingestion (masking) and checks are separate Flink jobs.

## Rationale
- Per-key state, saving and restoring state, and "exactly-once" output are built in from the start.
- Because state is periodically copied to an external store, recovery is fast even as state grows. Kafka Streams recovers by re-reading the changelog, so recovery takes time when state is large.
- The Python libraries were either maintained by a single company or came from a developer that has since disbanded. We could not confirm a track record at this scale.

## Trade-offs
- The check code is in Java. The other services are in Python, so there are two languages.
- The burden of operating a Flink cluster increases.
- The comparison of candidates is based on secondary sources (explanatory articles, vendor comparisons). We have not verified against the body of the official documentation.

---

<a id="japanese"></a>

# ADR 0002: 到着時の検査は Apache Flink で動かす

状態: 採用(2026-12-15)。背景に書いた状態は ADR 0011(2026-12-15)で絞った。

## 背景
到着時の検査は、1件ごとに大きな状態を読み書きする。加入者 5,000 万人分の残高の累計、重複照合のための数日分の利用記録、装置ごとの直前の連番を持つ。ピークは毎秒 2 万件である。読み直しても二重に数えてはならない。

(2026-12-15)ADR 0011 で変えた。利用の中身を数日分持つことはやめた。再送の確かめと重複の照合は、hash だけを、届いた時刻で測る 1 時間の窓の間だけ持ち、残高の台帳は窓より前を畳む。

## 選択肢
1. Apache Flink(Java)
2. Kafka Streams(Java のライブラリ)
3. Python のストリーム処理ライブラリ(Quix Streams、Bytewax など)

## 決定
1 を採る。取り込み(マスク)と検査を、別々の Flink ジョブにする。

## 理由
- キーごとの状態、状態の保存と復元、「ちょうど1回」の書き出しが、最初から組み込まれている。
- 状態を定期的に外部の保存先へ写す方式なので、状態が大きくなっても復元が速い。Kafka Streams は変更履歴の読み直しで復元するため、状態が大きいと復元に時間がかかる。
- Python のライブラリは、1社が保守するものか、開発元が解散したものだった。この規模での実績を確認できなかった。

## 引き換え
- 検査のコードが Java になる。ほかのサービスは Python なので、言語が2つになる。
- Flink のクラスタを運用する負担が増える。
- 候補の比較は二次情報(解説記事、ベンダーの比較)に基づく。公式文書の本文までは確かめていない。
