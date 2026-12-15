"""文書の検索。キーワード(PostgreSQL の全文検索)と意味(Qdrant)を合わせる。

- 絞り込み(kind、plan、circle、日付)と restricted の除外は、2つの経路それぞれの検索条件に入れる。
  検索した後で落とすやり方はしない(上位 N 件を取った後で落とすと、見せてよい文書が押し出されるため)。
- 2つの結果は順位で合わせる(reciprocal rank fusion。点数 = Σ 1 / (60 + 順位))。
- 意味の検索が落ちているときは、キーワードだけで答える(`mode = "keyword"`)。
- 索引に入っていない文書(`indexed_at IS NULL`)があれば、意味の検索が使えるときに入れる。少なければ(`INLINE_LIMIT` 件まで)
  その検索の中で入れる。多いとき(索引がデータを失って戻った後など)は裏で入れ直し、終わるまではキーワードだけで答える
  (検索の要求の中で何千件も埋め込むと、利用者の検索が時間切れになる)。
"""
from __future__ import annotations

import logging
import re
import threading
from datetime import date
from typing import Any

import psycopg
from psycopg.rows import dict_row

from .index import RESTRICTED_KINDS, Filters, VectorIndex, backlog, reindex

log = logging.getLogger(__name__)
RRF_K = 60
INLINE_LIMIT = 64          # これ以下の未投入なら、検索の中で入れる(数十ミリ秒)
_COLUMNS = "doc_id, kind, title, body, plan, circle, doc_date, sub_token, source_ref, restricted"


def _where(filters: Filters) -> tuple[str, dict[str, Any]]:
    clauses, args = ["true"], {}
    if not filters.may_see_restricted:
        clauses.append("NOT restricted AND kind <> ALL(%(restricted_kinds)s)")
        args["restricted_kinds"] = list(RESTRICTED_KINDS)
    if filters.kinds:
        clauses.append("kind = ANY(%(kinds)s)")
        args["kinds"] = list(filters.kinds)
    if filters.plan:
        clauses.append("(plan = %(plan)s OR plan IS NULL)")
        args["plan"] = filters.plan
    if filters.circle:
        clauses.append("(circle = %(circle)s OR circle IS NULL)")
        args["circle"] = filters.circle
    if filters.date_from:
        clauses.append("doc_date >= %(date_from)s")
        args["date_from"] = filters.date_from
    if filters.date_to:
        clauses.append("doc_date <= %(date_to)s")
        args["date_to"] = filters.date_to
    return " AND ".join(clauses), args


def keyword_search(conn: psycopg.Connection, query: str, filters: Filters, limit: int) -> list[dict[str, Any]]:
    """語のどれかを含む文書を、当たりの強さの順に返す。"""
    terms = list(dict.fromkeys(re.findall(r"\w+", query.lower())))[:32]
    if not terms:
        return []
    where, args = _where(filters)
    tsquery = " || ".join(f"plainto_tsquery('simple', %(t{i})s)" for i in range(len(terms)))
    args.update({f"t{i}": t for i, t in enumerate(terms)})
    args["limit"] = limit
    sql = (f"SELECT {_COLUMNS}, ts_rank(tsv, q) AS score FROM document, (SELECT {tsquery} AS q) q "
           f"WHERE tsv @@ q AND {where} ORDER BY score DESC, doc_id LIMIT %(limit)s")
    return conn.execute(sql, args).fetchall()


def fetch_documents(conn: psycopg.Connection, doc_ids: list[str], filters: Filters) -> dict[str, dict[str, Any]]:
    """索引で当たった文書の本文を読む。索引が古い場合に備えて、ここでも同じ条件を付ける。"""
    if not doc_ids:
        return {}
    where, args = _where(filters)
    args["ids"] = doc_ids
    rows = conn.execute(f"SELECT {_COLUMNS} FROM document WHERE doc_id = ANY(%(ids)s) AND {where}", args).fetchall()
    return {r["doc_id"]: r for r in rows}


class HybridSearch:
    """`api.ports.SearchPort` の実物。`index` が None なら、いつもキーワードだけ。"""

    def __init__(self, pg_dsn: str, index: VectorIndex | None):
        self._dsn = pg_dsn
        self._index = index
        self._rebuild_lock = threading.Lock()
        self._rebuilding: threading.Thread | None = None

    def reindex(self) -> int:
        return reindex(self._dsn, self._index) if self._index is not None else 0

    def _semantic(self, conn: psycopg.Connection, query: str, filters: Filters, limit: int) -> list[str] | None:
        """意味の検索の結果。入れ直しが裏で進んでいる間は None(キーワードだけで答える)。"""
        assert self._index is not None
        if self._rebuilding is not None and self._rebuilding.is_alive():
            return None
        todo = backlog(self._dsn, self._index)
        if todo > INLINE_LIMIT:
            self._rebuild_in_background(todo)
            return None
        if todo:
            reindex(self._dsn, self._index)
        return [doc_id for doc_id, _ in self._index.query(query, filters, limit)]

    def _rebuild_in_background(self, todo: int) -> None:
        with self._rebuild_lock:
            if self._rebuilding is not None and self._rebuilding.is_alive():
                return
            log.warning("search index: %d documents to index; indexing in the background, keyword only until done", todo)
            self._rebuilding = threading.Thread(target=self._rebuild, name="search-reindex", daemon=True)
            self._rebuilding.start()

    def _rebuild(self) -> None:
        try:
            reindex(self._dsn, self._index)
        except Exception as exc:  # noqa: BLE001 索引がまた落ちた。次の検索でもう一度始める
            log.warning("search index: background indexing stopped: %s", type(exc).__name__)

    def search(self, query: str, *, kinds: list[str] | None = None, plan: str | None = None,
               circle: str | None = None, date_from: date | None = None, date_to: date | None = None,
               limit: int = 10, may_see_restricted: bool = False) -> dict[str, Any]:
        """{"mode": "hybrid"|"keyword", "results": [{doc_id, kind, title, body, plan, circle, doc_date,
        sub_token, source_ref, restricted, score, matched: ["keyword","semantic"]}]}"""
        filters = Filters(tuple(kinds) if kinds else None, plan or None, circle or None, date_from, date_to,
                          may_see_restricted)
        depth = max(limit * 3, 20)
        with psycopg.connect(self._dsn, row_factory=dict_row, autocommit=True) as conn:
            keyword = keyword_search(conn, query, filters, depth)
            docs = {r["doc_id"]: r for r in keyword}
            ranked = {"keyword": [r["doc_id"] for r in keyword]}
            mode = "keyword"
            if self._index is not None and query.strip():
                try:
                    ids = self._semantic(conn, query, filters, depth)
                    if ids is not None:
                        found = fetch_documents(conn, [i for i in ids if i not in docs], filters)
                        docs.update(found)
                        ranked["semantic"] = [i for i in ids if i in docs]
                        mode = "hybrid"
                except Exception as exc:  # noqa: BLE001 索引の障害は種類を問わずキーワードに落とす
                    log.warning("semantic search unavailable, keyword only: %s", type(exc).__name__)
        scores: dict[str, float] = {}
        matched: dict[str, list[str]] = {}
        for path, ids in ranked.items():
            for rank, doc_id in enumerate(ids, start=1):
                scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (RRF_K + rank)
                matched.setdefault(doc_id, []).append(path)
        order = sorted(scores, key=lambda d: (-scores[d], d))[:limit]
        results = []
        for doc_id in order:
            row = {k: v for k, v in docs[doc_id].items() if k != "score"}
            results.append({**row, "score": round(scores[doc_id], 6), "matched": matched[doc_id]})
        return {"mode": mode, "results": results}
