# ADR 0007: Put keyword search and semantic search in separate components

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
We want to search tariff clauses, past incidents, and complaints both by keyword and by meaning, filtering by plan, circle, and date. Even if semantic search goes down, we need to be able to keep searching with keyword search. Only masked text may be embedded or indexed.

## Options
Where to put the two searches:
1. Do both with a single OpenSearch.
2. Add pgvector to PostgreSQL and do both there.
3. Split them: keyword search in PostgreSQL, semantic search in Qdrant.

How to compute embeddings:
- a. A small English model run inside the service: `BAAI/bge-small-en-v1.5` (384 dimensions) through fastembed (ONNX Runtime).
- b. A multilingual model run inside the service (for example multilingual-e5).
- c. An external embedding API.

## Decision
We adopt option 3 with embedding option a.
- Keyword search is PostgreSQL full-text search over a generated column, `to_tsvector('simple', title || ' ' || body)`, queried with `plainto_tsquery('simple', …)`.
- Semantic search is Qdrant, with vectors from `BAAI/bge-small-en-v1.5` (384 dimensions) computed in-process by fastembed (`services/src/racopilot/search/embedder.py`). The model is downloaded when the services image is built (`deploy/docker/services.Dockerfile`), so no text leaves the service at query time.
- The two result lists are merged with reciprocal rank fusion (RRF, score = Σ 1 / (60 + rank); `RRF_K = 60` in `search/query.py`). There is no reranker.

## Rationale
- With 1 and 2, if that component goes down, both searches stop. With 3, if one goes down, the other remains (`mode = "keyword"`).
- Filtering on whether fraud investigation notes may be shown is done inside both searches. If they were removed after the results were produced, their existence could be inferred from counts and rankings.
- Embedding inside the service (a) keeps complaint text inside the operator's environment and needs no extra key or contract; c would send text out, even though it is masked. The small model runs on CPU on the same VM. b handles more languages but is larger and slower on CPU; we chose a because the tariff documents and the test complaints are in English.
- RRF needs no tuned weights, so no score scale has to be maintained between the two searches.

## Trade-offs
- Documents are stored in two places. Documents that have not yet been loaded into semantic search are made identifiable by a marker (`indexed_at`) and are re-loaded after recovery.
- The model is English only. Complaints written in Hindi, Hinglish or regional languages are not served well by semantic search; keyword search still finds exact words. Search accuracy has not been measured on such complaints. For production, switch to a multilingual model and re-evaluate search quality before doing so.
- Without a reranker, ordering depends only on the two rank lists. Search quality as a whole has not been measured separately; it is covered only through the copilot evaluation.

---

<a id="japanese"></a>

# ADR 0007: 言葉の検索と意味の検索を、別のコンポーネントに置く

状態: 採用(2026-12-15)

## 背景
タリフの条項、過去のインシデント、苦情を、言葉でも意味でも探したい。プラン、circle、日付で絞る。意味の検索が止まっても、言葉の検索で探し続けられることが要る。埋め込みや索引に入れてよいのは、マスク済みの文だけである。

## 選択肢
2つの検索をどこに置くか:
1. OpenSearch 1つで両方を行う。
2. PostgreSQL に pgvector を入れて両方を行う。
3. 言葉の検索は PostgreSQL、意味の検索は Qdrant に分ける。

埋め込みをどう計算するか:
- a. 小さな英語のモデルをサービスの中で動かす。`BAAI/bge-small-en-v1.5`(384 次元)を fastembed(ONNX Runtime)で。
- b. 多言語のモデルをサービスの中で動かす(たとえば multilingual-e5)。
- c. 外部の埋め込みの API を使う。

## 決定
3 と、埋め込みは a を採る。
- 言葉の検索は PostgreSQL の全文検索。生成列 `to_tsvector('simple', title || ' ' || body)` に対し、`plainto_tsquery('simple', …)` で引く。
- 意味の検索は Qdrant。ベクトルは `BAAI/bge-small-en-v1.5`(384 次元)を、fastembed でプロセスの中で計算する(`services/src/racopilot/search/embedder.py`)。モデルは services のイメージを作る時に取り込む(`deploy/docker/services.Dockerfile`)ので、検索の時に文がサービスの外に出ない。
- 2つの結果は順位の逆数で合わせる(RRF。点数 = Σ 1 / (60 + 順位)。`search/query.py` の `RRF_K = 60`)。並べ直し役(reranker)は無い。

## 理由
- 1 と 2 は、そのコンポーネントが止まると両方の検索が止まる。3 は、片方が止まってももう片方が残る(`mode = "keyword"`)。
- 不正調査のメモを見せてよいかの絞り込みは、両方の検索の中で行う。結果を出してから除くのでは、件数や順位から存在が分かってしまう。
- サービスの中で埋め込む(a)と、苦情の文が事業者の環境の外に出ず、鍵や契約も増えない。c は、マスク済みとはいえ文を外に出す。小さなモデルは同じ VM の CPU で動く。b は扱える言語が多いが、大きく、CPU では遅い。タリフの文書と試験の苦情が英語なので a にした。
- RRF は重みを調整しなくてよく、2つの検索の点数の尺度を合わせて保守しなくて済む。

## 引き換え
- 文書が2か所に入る。意味の検索への投入が済んでいない文書は、マーカー(`indexed_at`)で分かるようにし、復旧後に入れ直す。
- モデルは英語だけである。ヒンディー語、ヒングリッシュ、地域の言語で書かれた苦情は、意味の検索ではうまく扱えない。言葉の検索は、同じ語なら見つける。そうした苦情での検索の精度は測っていない。本番では多言語のモデルに替え、替える前に検索の質を測り直す。
- 並べ直し役が無いので、順番は2つの順位だけで決まる。検索の質そのものは別には測っておらず、copilot の評価の中で見ているだけである。
