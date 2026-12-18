# ADR 0009: The prototype runs one instance per function

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
In production each component runs on several machines, to survive a machine failure and scale with volume. The agreed scope for this stage is every function working on one machine (Docker Compose locally, the same compose file on one Azure VM).

## Options
1. The production multi-machine layout on a small machine (Kubernetes).
2. One container per function.
3. Everything in a single program.

## Decision
Option 2. Component boundaries, connections and the plaintext partitioning match production; only replication and load distribution are omitted.

Why: option 1 is costly to assemble and debug; option 3 erases the boundaries we need to verify. Option 2 still lets us show that a stopped stage resumes where it left off without double counting.

## Trade-offs
- "Detection continues while one machine is down" is not verified.
- Replication lag and cross-machine defects do not appear in the prototype.

---

<a id="japanese"></a>

# ADR 0009: 試作は機能ごとに1つずつ動かす

状態: 採用(2026-12-15)

## 背景
本番では、機械が1台止まっても動き続け、量に合わせて広げられるよう、各コンポーネントを複数の機械で動かす。この段階で合意した範囲は、すべての機能が1台で動くのを見せること(手元は Docker Compose、Azure の VM 1台でも同じ compose ファイル)である。

## 選択肢
1. 本番と同じ複数台の構成を小さな機械で組む(Kubernetes)。
2. 機能ごとにコンテナを1つ動かす。
3. 全部を1つのプログラムにまとめる。

## 決定
2 を採る。コンポーネントの分け方とつなぎ方、平文を扱う場所の区切りは本番と同じで、複製と負荷の分散だけを省く。

理由:1 は組み立てと問題の切り分けに手間がかかる。3 は確かめたい境目を消してしまう。2 でも、止めた段が戻った時に続きから再開し、二重に数えないことは見せられる。

## 引き換え
- 「1台が止まっても検知が続く」は確かめていない。
- 複製の遅れや、複数台にまたがる時だけ出る不具合は、試作には現れない。
