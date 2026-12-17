# ADR 0007: Put keyword search and semantic search in separate components

_Japanese version below: [日本語](#japanese)_

## Context
We want to search tariff clauses, past incidents, and complaints both by keyword and by meaning, filtering by plan, circle, and date. Even if semantic search goes down, we need to be able to keep searching with keyword search.

## Options
1. Do both with a single OpenSearch.
2. Add pgvector to PostgreSQL and do both there.
3. Split them: keyword search in PostgreSQL, semantic search in Qdrant.

## Decision
We adopt option 3. The two result sets are merged with reciprocal rank fusion (RRF).

## Rationale
- With 1 and 2, if that component goes down, both searches stop. With 3, if one goes down, the other remains.
- Filtering on whether fraud investigation notes may be shown is done inside both searches. If they were removed after the results were produced, their existence could be inferred from counts and rankings.

## Trade-offs
- Documents are stored in two places. Documents that have not yet been loaded into semantic search are made identifiable by a marker (`indexed_at`) and are re-loaded after recovery.
- Embeddings are computed inside the service rather than being sent externally. A small model (384 dimensions) is used. Accuracy on Japanese and Hindi complaints has not been measured.

---

<a id="japanese"></a>

# ADR 0007: 言葉の検索と意味の検索を、別のコンポーネントに置く

## 背景
タリフの条項、過去のインシデント、苦情を、言葉でも意味でも探したい。プラン、circle、日付で絞る。意味の検索が止まっても、言葉の検索で探し続けられることが要る。

## 選択肢
1. OpenSearch 1つで両方を行う。
2. PostgreSQL に pgvector を入れて両方を行う。
3. 言葉の検索は PostgreSQL、意味の検索は Qdrant に分ける。

## 決定
3 を採る。2つの結果は順位の逆数で合わせる(RRF)。

## 理由
- 1 と 2 は、そのコンポーネントが止まると両方の検索が止まる。3 は、片方が止まってももう片方が残る。
- 不正調査のメモを見せてよいかの絞り込みは、両方の検索の中で行う。結果を出してから除くのでは、件数や順位から存在が分かってしまう。

## 引き換え
- 文書が2か所に入る。意味の検索への投入が済んでいない文書は、マーカー(`indexed_at`)で分かるようにし、復旧後に入れ直す。
- 埋め込みの計算は、外部に送らずサービスの中で行う。モデルは小さいもの(384 次元)を使う。日本語とヒンディー語の苦情に対する精度は測っていない。
