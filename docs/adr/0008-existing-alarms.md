# ADR 0008: Replace the existing 150+ alarm types with on-arrival checks, migrated one by one (assumption)

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15). Rests on an assumption to be confirmed with the operator.

## Context
The operator's revenue assurance team "monitors more than 150 types of alarms"; the brief gives five examples. The breakdown of the rest is not given and is being confirmed with the operator.

## Options
1. Build an intake that receives alarms from the existing monitoring tools, and group and explain them in this system.
2. Guess the remaining types from the five examples and build them all now.
3. Build new checks that watch the specified data flows directly, and migrate the existing types to them one by one once their breakdown is known.

## Decision
We adopt option 3, on the following assumptions.
- The existing monitoring is slow to detect, and investigation is manual. To replace it, we build new monitoring that watches the specified data flows directly.
- We do not build an intake for receiving alarms from the existing monitoring tools.
- The existing 150 types will be migrated to this system's checks one by one. In the prototype, we built 11 types of checks.

## Rationale
- We do not build things by guesswork when their breakdown is unknown (rules out 2).
- Ingesting the existing alarms would carry over the "slow detection" as it is (rules out 1).

## Trade-offs
- Migrating the remaining types requires confirming the breakdown with the operator.
- Adding a check means adding one more to the on-arrival checks. The load at 150 types has not been measured.
- Until migration is complete, the existing monitoring has to keep running alongside this system.

---

<a id="japanese"></a>

# ADR 0008: 既存の 150 種類以上のアラームは、到着時の検査に1つずつ移して置き換える(仮定)

状態: 採用(2026-12-15)。事業者に確かめる仮定の上に立つ。

## 背景
事業者の収益保証の担当は「150 種類以上のアラームを監視している」。課題文は例を5つ挙げている。残りの内訳は書かれておらず、事業者に確かめているところである。

## 選択肢
1. 既存の監視ツールからアラームを受け取る口を作り、本システムでまとめて説明する。
2. 5つの例から残りの種類を推測し、いま全部作る。
3. 指定されたデータの流れを直接見る検査を新しく作り、既存の種類は内訳が分かったものから順に移す。

## 決定
3 を採る。次の仮定を置く。
- 既存の監視は検知が遅く、調査が人手である。それを置き換えるために、指定されたデータの流れを直接見る監視を新しく作る。
- 既存の監視ツールからアラームを受け取る口は作らない。
- 既存の 150 種類は、本システムの検査へ順に移す。試作では 11 種類の検査を作った。

## 理由
- 内訳が分からないものを推測で作らない(2 を採らない)。
- 既存のアラームを取り込むと、「遅い検知」をそのまま引き継ぐことになる(1 を採らない)。

## 引き換え
- 残りの種類を移すには、内訳を事業者に確かめる必要がある。
- 検査を足す時は、到着時の検査に1つ足す形になる。150 種類に増やした時の負荷は測っていない。
- 移し終えるまでは、既存の監視を本システムと並べて動かし続ける必要がある。
