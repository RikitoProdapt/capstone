# ADR 0005: Separate the analytics store (ClickHouse) from the operational store (PostgreSQL)

_Japanese version below: [日本語](#japanese)_

## Context
There are two kinds of requirements for storage.
- Detail records and aggregates: 1.5 billion records are appended per day. They are not rewritten. They are counted by slicing on arbitrary columns.
- Alarms, incidents, approvals and audit records: the volume is small. State is updated. Consistency and immutable records are required.

## Options
1. Put both in one database.
2. Use a columnar database for analytics and PostgreSQL for operations.

## Decision
We adopt option 2. The analytics store is ClickHouse.

## Rationale
- Detail records are append-only, and the workload centers on aggregation over arbitrary columns. Columnar storage suits this.
- Pinot, Doris and StarRocks are strong at overwriting arrived records and at complex joins. We need neither this time.
- The approval flow updates multiple tables in a single transaction. PostgreSQL suits this.

## Trade-offs
- The figures for the same incident can drift between the two stores. The impact amount is recounted from the analytics store when it is shown on screen.
- In the prototype, loading is done by a Python loader. It is not enough for 20,000 records per second. In production it will be replaced with an official connector that loads from Kafka.

---

<a id="japanese"></a>

# ADR 0005: 分析用のストア(ClickHouse)と業務のストア(PostgreSQL)を分ける

## 背景
ストアに求めるものが2種類ある。
- 明細と集計: 1日 15 億件が追記される。書き換えない。任意のカラムで切って数える。
- アラーム、インシデント、承認、監査記録: 件数は少ない。状態を更新する。整合性と、消せない記録が要る。

## 選択肢
1. 1つのデータベースに両方を置く。
2. 分析用に列指向のデータベース、業務用に PostgreSQL を置く。

## 決定
2 を採る。分析用は ClickHouse にする。

## 理由
- 明細は追記だけで、任意のカラムでの集計が中心である。これは列指向が向く。
- Pinot、Doris、StarRocks は、届いた記録の上書きと複雑な結合が強みである。今回はどちらも要らない。
- 承認の流れは、複数の表を1つのトランザクションで更新する。これは PostgreSQL が向く。

## 引き換え
- 2つのストアの間で、同じインシデントの数字がずれうる。影響額は、画面に出す時に分析用のストアから数え直す。
- 取り込みは試作では Python の loader が行う。毎秒 2 万件には足りない。本番は Kafka からの公式コネクタに替える。
