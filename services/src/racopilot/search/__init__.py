"""文書の検索(キーワード + 意味)。索引に入れるのはマスク済みの文だけ。"""
from __future__ import annotations

from .embedder import Embedder, FastEmbedEmbedder, HashingEmbedder, default_embedder
from .index import Filters, VectorIndex, open_qdrant, reindex
from .query import HybridSearch, keyword_search

__all__ = ["Embedder", "FastEmbedEmbedder", "HashingEmbedder", "default_embedder", "Filters", "VectorIndex",
           "open_qdrant", "reindex", "HybridSearch", "keyword_search", "open_search"]


def open_search(pg_dsn: str, qdrant_url: str | None, embedder: Embedder | None = None) -> HybridSearch:
    """設定から検索を組み立てる。Qdrant につながらなくても作れる(その間はキーワードだけで答える)。"""
    if not qdrant_url:
        return HybridSearch(pg_dsn, None)
    return HybridSearch(pg_dsn, VectorIndex(open_qdrant(qdrant_url), embedder or default_embedder()))
