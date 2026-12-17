# ADR 0005: Separate the analytics store (ClickHouse) from the operational store (PostgreSQL)

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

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
- In the prototype, loading is done by a Python loader (`store-loader`, 4 processes in one consumer group). On the VM, the 4 processes reached about 45,000 records per second together while draining a backlog (`evidence/load/2026-12-15-store-loader-20k.md`). Whether it keeps up with a steady 20,000 records per second while every other stage shares the same 8-core VM has not been confirmed; in the overnight test the stages competed for CPU when catching up (`evidence/load/2026-12-16-night-20k.md`). Each process uses about one core, so loading costs CPU in proportion to the flow. For production, ClickHouse's own Kafka ingestion is an option to evaluate.

---

<a id="japanese"></a>

# ADR 0005: 分析用のストア(ClickHouse)と業務のストア(PostgreSQL)を分ける

状態: 採用(2026-12-15)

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
- 取り込みは試作では Python の loader(`store-loader`、同じ consumer group の 4 プロセス)が行う。VM では、溜まった分を読み進める間、4 プロセスで合わせて毎秒約 4 万 5 千件出た(`evidence/load/2026-12-15-store-loader-20k.md`)。ほかの段がすべて同じ 8 コアの VM に載った状態で、毎秒 2 万件に定常的に付いていけるかは確かめていない。夜間の試験では、溜まりを取り戻す時に段どうしが CPU を取り合った(`evidence/load/2026-12-16-night-20k.md`)。1 プロセスで約 1 コアを使うので、取り込みの CPU は流量に比例する。本番では、ClickHouse 自身の Kafka からの取り込みを比べる候補にする。
