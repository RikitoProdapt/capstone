# ADR 0009: The prototype runs one instance per function

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
In production, each component runs on multiple machines, because the system must keep running when one machine goes down and must be able to scale with the volume of records. For this stage, the agreed scope is to show every function working on one machine (Docker Compose locally, and the same compose file on one Azure VM).

## Options
1. Build the same multi-machine configuration as production on a small machine (Kubernetes).
2. Run one container per function.
3. Combine everything into a single program.

## Decision
We adopt option 2. The way components are divided and connected, and the partitioning around where plaintext is handled, are the same as in production. Only replication and load distribution are omitted.

## Rationale
- 1 takes significant effort to assemble and to troubleshoot.
- 3 erases the boundaries between components, so the production shape cannot be verified.
- 2 lets us verify that "when processing is stopped and brought back, it resumes where it left off and does not double count."

## Trade-offs
- We cannot verify that "detection continues while one machine is down." This is stated explicitly as unverified.
- Replication lag and defects that appear only across machines do not show up in the prototype.

---

<a id="japanese"></a>

# ADR 0009: 試作は機能ごとに1つずつ動かす

状態: 採用(2026-12-15)

## 背景
本番は、コンポーネントごとに複数台で動かす。1台が落ちても止まらないことと、記録の量に合わせて増やせることが要るからである。この段階で合意した範囲は、すべての機能を1台の機械の上で動かして見せることである(手元の Docker Compose と、同じ compose の定義を Azure の VM 1台で)。

## 選択肢
1. 本番と同じ台数構成を、小さな機械で組む(Kubernetes)。
2. 機能ごとに1つずつ、コンテナで動かす。
3. 全部を1つのプログラムにまとめる。

## 決定
2 を採る。コンポーネントの分け方、つなぎ方、平文を扱う場所の仕切りは本番と同じにする。複製と振り分けだけを省く。

## 理由
- 1 は組み立てと切り分けの手間が大きい。
- 3 はコンポーネントの境目が消え、本番の形を確かめられない。
- 2 は「処理を止めて戻すと続きから再開し、二重に数えない」を確かめられる。

## 引き換え
- 「1台が落ちている間も検知が続く」ことは確かめられない。未検証として明記する。
- 複製の遅れや、台をまたぐ時だけ出る不具合は、試作では出ない。
