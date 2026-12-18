# ADR 0005: Separate the analytics store (ClickHouse) from the operational store (PostgreSQL)

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
Detail records and aggregates are append-only (1.5 billion records a day) and counted by slicing on arbitrary columns. Alarms, incidents, approvals and audit records are small, updated in place, and need transactions and immutable history.

## Options
1. One database for both.
2. A columnar database for analytics, PostgreSQL for operations.

## Decision
Option 2, with ClickHouse for analytics.

Why: append-only aggregation over arbitrary columns suits columnar storage. Pinot, Doris and StarRocks excel at upserts and complex joins, which we do not need. The approval flow updates several tables in one transaction, which suits PostgreSQL.

## Trade-offs
- Figures for one incident can drift between stores; the impact amount is recounted from ClickHouse when shown.
- Loading is a Python loader (`store-loader`, 4 processes, one consumer group). On the VM it reached about 45,000 records/s draining a backlog ([evidence](../../evidence/load/2026-12-15-store-loader-20k.md)). A steady 20,000/s with all stages sharing the 8-core VM is not confirmed; overnight, stages competed for CPU while catching up ([evidence](../../evidence/load/2026-12-16-night-20k.md)).
- Each loader process uses about one core, so CPU grows with flow. ClickHouse's own Kafka ingestion is an option to evaluate for production.

---

<a id="japanese"></a>

# ADR 0005: 分析用のストア(ClickHouse)と業務のストア(PostgreSQL)を分ける

状態: 採用(2026-12-15)

## 背景
明細と集計は追記だけ(1 日 15 億件)で、任意の列で切って数える。アラーム、インシデント、承認、監査の記録は量が少なく、状態を書き換え、トランザクションと消えない履歴が要る。

## 選択肢
1. 両方を1つのデータベースに置く。
2. 分析は列指向のデータベース、業務は PostgreSQL にする。

## 決定
2 を採り、分析は ClickHouse にする。

理由:追記だけで任意の列の集計が中心なら、列指向が合う。Pinot、Doris、StarRocks は上書きと複雑な結合に強いが、どちらも要らない。承認の流れは1つのトランザクションで複数の表を書き換えるので、PostgreSQL が合う。

## 引き換え
- 同じインシデントの数字が2つのストアでずれうる。影響額は、画面に出す時に ClickHouse から数え直す。
- 取り込みは Python のローダー(`store-loader`、4 プロセス、1つの consumer group)。VM では、溜まった分を流す時に合わせて毎秒約 45,000 件([証跡](../../evidence/load/2026-12-15-store-loader-20k.md))。8 コアの VM をすべての段が分け合う中で、毎秒 2 万件を続けて捌けるかは確かめていない。夜通しの試験では、追いつく時に段同士が CPU を取り合った([証跡](../../evidence/load/2026-12-16-night-20k.md))。
- ローダーは1プロセスで約1コアを使うので、CPU は流量に比例する。本番では ClickHouse 自身の Kafka 取り込みを検討の候補にする。
