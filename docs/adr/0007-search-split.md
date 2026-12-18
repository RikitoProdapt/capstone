# ADR 0007: Put keyword search and semantic search in separate components

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
Tariff clauses, past incidents and complaints must be searchable by keyword and by meaning, filtered by plan, circle and date. Keyword search must keep working if semantic search is down. Only masked text may be embedded or indexed.

## Options
Placement:
1. Both in one OpenSearch.
2. Both in PostgreSQL with pgvector.
3. Keyword in PostgreSQL, semantic in Qdrant.

Embeddings:
- a. A small English model in-process: `BAAI/bge-small-en-v1.5` (384 dim) via fastembed (ONNX Runtime).
- b. A multilingual model in-process (e.g. multilingual-e5).
- c. An external embedding API.

## Decision
Option 3 with embedding a.
- Keyword: PostgreSQL full-text search over `to_tsvector('simple', title || ' ' || body)`, queried with `plainto_tsquery('simple', …)`.
- Semantic: Qdrant, vectors computed in-process (`services/src/racopilot/search/embedder.py`); the model is baked into the image (`deploy/docker/services.Dockerfile`), so no text leaves at query time.
- Results merged by reciprocal rank fusion (`RRF_K = 60` in `search/query.py`). No reranker.

Why: with 1 or 2, one outage stops both searches; with 3 the other remains (`mode = "keyword"`). Visibility filtering for fraud notes runs inside both searches, so counts and rankings cannot reveal hidden notes. In-process embedding keeps text in the operator's environment with no extra key; b is slower on CPU, and our tariffs and test complaints are English. RRF needs no tuned weights.

## Trade-offs
- Documents live in two places; ones not yet in Qdrant are marked (`indexed_at`) and re-loaded after recovery.
- English-only model: Hindi, Hinglish and regional-language complaints are poorly served by semantic search (keyword search still finds exact words), and accuracy on them is not measured. Production should switch to a multilingual model and re-evaluate first.
- No reranker; search quality is measured only through the copilot evaluation.

---

<a id="japanese"></a>

# ADR 0007: 言葉の検索と意味の検索を、別のコンポーネントに置く

状態: 採用(2026-12-15)

## 背景
料金の条項、過去のインシデント、苦情を、言葉でも意味でも、プラン・circle・日付で絞って探したい。意味の検索が止まっても、言葉の検索は続けられなければならない。埋め込みや索引に入れてよいのはマスク済みの文だけである。

## 選択肢
置き場所:
1. 両方を1つの OpenSearch で行う。
2. PostgreSQL に pgvector を足し、両方をそこで行う。
3. 言葉は PostgreSQL、意味は Qdrant に分ける。

埋め込み:
- a. 小さな英語のモデルをサービスの中で動かす:`BAAI/bge-small-en-v1.5`(384 次元)を fastembed(ONNX Runtime)で。
- b. 多言語のモデルをサービスの中で動かす(multilingual-e5 など)。
- c. 外部の埋め込み API。

## 決定
3 と埋め込みの a を採る。
- 言葉:PostgreSQL の全文検索。`to_tsvector('simple', title || ' ' || body)` を `plainto_tsquery('simple', …)` で引く。
- 意味:Qdrant。ベクトルはサービスの中で作る(`services/src/racopilot/search/embedder.py`)。モデルはイメージに入れておく(`deploy/docker/services.Dockerfile`)ので、問い合わせの時に文は外に出ない。
- 2つの結果は reciprocal rank fusion で合わせる(`search/query.py` の `RRF_K = 60`)。並べ直しのモデルは無い。

理由:1 と 2 は、1つが止まると両方の検索が止まる。3 なら片方が残る(`mode = "keyword"`)。不正調査のメモを見せてよいかの絞り込みは両方の検索の中で行うので、件数や順位から隠したメモを推し量れない。サービスの中で埋め込めば、文は事業者の環境の中にとどまり、鍵も増えない。b は CPU で遅く、料金表と試験の苦情は英語である。RRF は重みの調整が要らない。

## 引き換え
- 文書が2か所にある。Qdrant にまだ入っていないものは印(`indexed_at`)で分かり、戻った後に入れ直す。
- モデルは英語だけ。ヒンディー語、ヒングリッシュ、地方の言語の苦情は意味の検索でうまく引けない(言葉の検索なら同じ語は見つかる)。その精度は測っていない。本番では多言語のモデルに替え、先に検索の質を測り直す。
- 並べ直しのモデルは無い。検索の質は copilot の評価を通してしか測っていない。
