# ADR 0008: Replace the existing 150+ alarm types with on-arrival checks, migrated one by one (assumption)

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15). Rests on an assumption to be confirmed with the operator.

## Context
The revenue assurance team "monitors more than 150 types of alarms"; the brief gives five examples. The breakdown of the rest is unknown and is being confirmed with the operator. The existing monitoring detects slowly and investigation is manual.

## Options
1. Ingest alarms from the existing monitoring tools, then group and explain them here.
2. Guess the remaining types from the five examples and build them all now.
3. Build checks that watch the specified data flows directly; migrate existing types one by one once their breakdown is known.

## Decision
Option 3. No intake for existing alarms. The prototype has 11 check types.

Why: option 1 would carry over the slow detection; option 2 builds on guesswork.

## Trade-offs
- Migrating the remaining types needs the breakdown from the operator.
- Each type adds an on-arrival check; load at 150 types is not measured.
- The existing monitoring must run alongside until migration is complete.

---

<a id="japanese"></a>

# ADR 0008: 既存の 150 種類以上のアラームは、到着時の検査に1つずつ移して置き換える(仮定)

状態: 採用(2026-12-15)。事業者に確かめる仮定の上に立つ。

## 背景
収益保証のチームは「150 種類以上のアラームを見ている」。課題文の例は5つで、残りの内訳は分からず、事業者に確かめている。既存の監視は検知が遅く、調査は人手である。

## 選択肢
1. 既存の監視ツールからアラームを受け取り、このシステムでまとめて説明する。
2. 5つの例から残りの種類を推し量り、今すべて作る。
3. 指定されたデータの流れを直接見る検査を作り、既存の種類は内訳が分かったものから1つずつ移す。

## 決定
3 を採る。既存のアラームの受け口は作らない。試作の検査は 11 種類。

理由:1 は「検知が遅い」をそのまま引き継ぐ。2 は当て推量で作ることになる。

## 引き換え
- 残りの種類を移すには、事業者から内訳を聞く必要がある。
- 種類を足すたびに到着時の検査が1つ増える。150 種類での負荷は測っていない。
- 移し終えるまでは、既存の監視を並べて動かし続ける。
