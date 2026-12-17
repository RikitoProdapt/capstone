# ADR 0008: Do not ingest the existing 150 alarm types (assumption)

_Japanese version below: [日本語](#japanese)_

## Context
The problem statement says "revenue assurance monitors more than 150 types of alarms" and gives five examples. The breakdown of the rest is not given. We cannot interview the customer.

## Decision
We make the following assumptions.
- The existing monitoring is slow to detect, and investigation is manual. To replace it, we build new monitoring that watches the specified data flows directly.
- We do not build an intake for receiving alarms from the existing monitoring tools.
- The existing 150 types will be migrated to this system's checks one by one. In the prototype, we built 11 types of checks.

## Rationale
- We do not build things by guesswork when their breakdown is unknown.
- Ingesting the existing alarms would carry over the "slow detection" as it is.

## Trade-offs
- Migrating the remaining types requires confirming the breakdown with the customer.
- Adding a check means adding one more to the on-arrival checks. The load at 150 types has not been measured.

---

<a id="japanese"></a>

# ADR 0008: 既存の 150 種類のアラームは取り込まない(仮定)

## 背景
課題文は「収益保証は 150 種類以上のアラームを監視している」と書き、例を5つ挙げている。残りの内訳は書かれていない。顧客への聞き取りはできない。

## 決定
次の仮定を置く。
- 既存の監視は検知が遅く、調査が人手である。それを置き換えるために、指定されたデータの流れを直接見る監視を新しく作る。
- 既存の監視ツールからアラームを受け取る口は作らない。
- 既存の 150 種類は、本システムの検査へ順に移す。試作では 11 種類の検査を作った。

## 理由
- 内訳が分からないものを推測で作らない。
- 既存のアラームを取り込むと、「遅い検知」をそのまま引き継ぐことになる。

## 引き換え
- 残りの種類を移すには、内訳を顧客に確かめる必要がある。
- 検査を足す時は、到着時の検査に1つ足す形になる。150 種類に増やした時の負荷は測っていない。
