"""意味の検索の索引(Qdrant)。入れるのはマスク済みの文のベクトルと、絞り込みに使う項目だけ。

本文は索引に置かない。検索で当たった文書の本文は、業務のストア(`document`)から読む。
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Sequence

import psycopg
from psycopg.rows import dict_row

from .embedder import Embedder

log = logging.getLogger(__name__)
_NAMESPACE = uuid.UUID("6f0f3c0e-4f0a-4a55-9d0e-0c5a2b7e9d11")
RESTRICTED_KINDS = ("fraud_note",)


@dataclass(frozen=True)
class Filters:
    """絞り込み。plan と circle は「その値、または値なし(全体向けの文書)」に当たる。"""
    kinds: tuple[str, ...] | None = None
    plan: str | None = None
    circle: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    may_see_restricted: bool = False


def _day(d: date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def open_qdrant(url: str):
    """`http(s)://…` はサーバ。`local:///:memory:` はメモリ上(テスト用)。"""
    from qdrant_client import QdrantClient

    if url == "local:///:memory:":
        return QdrantClient(":memory:")
    return QdrantClient(url=url, timeout=5)


class VectorIndex:
    def __init__(self, client: Any, embedder: Embedder, collection: str = "ra_documents"):
        self._client = client
        self._embedder = embedder
        self.collection = collection

    @staticmethod
    def point_id(doc_id: str) -> str:
        return str(uuid.uuid5(_NAMESPACE, doc_id))

    def ensure_collection(self) -> bool:
        """無ければ作る。作った(=中身が空になった)とき True。次元が違うときは作り直す。"""
        from qdrant_client import models

        if self._client.collection_exists(self.collection):
            size = self._client.get_collection(self.collection).config.params.vectors.size
            if size == self._embedder.dim:
                return False
            self._client.delete_collection(self.collection)
        self._client.create_collection(
            self.collection,
            vectors_config=models.VectorParams(size=self._embedder.dim, distance=models.Distance.COSINE))
        return True

    def count(self) -> int:
        return int(self._client.count(self.collection, exact=True).count)

    def upsert(self, docs: Sequence[dict[str, Any]]) -> None:
        """docs: `document` の行(マスク済み)。"""
        from qdrant_client import models

        if not docs:
            return
        vectors = self._embedder.embed([f"{d['title']}\n{d['body']}" for d in docs])
        points = [models.PointStruct(id=self.point_id(d["doc_id"]), vector=v, payload={
            "doc_id": d["doc_id"], "kind": d["kind"], "plan": d.get("plan") or "", "circle": d.get("circle") or "",
            "day": _day(d["doc_date"]) if d.get("doc_date") else None,
            "restricted": bool(d.get("restricted")) or d["kind"] in RESTRICTED_KINDS,
        }) for d, v in zip(docs, vectors)]
        self._client.upsert(self.collection, points=points, wait=True)

    def query(self, text: str, filters: Filters, limit: int) -> list[tuple[str, float]]:
        """[(doc_id, 近さ)]。絞り込みと restricted の除外は、Qdrant の検索の条件として渡す(後から落とさない)。"""
        from qdrant_client import models

        must: list[Any] = []
        if not filters.may_see_restricted:
            must.append(models.FieldCondition(key="restricted", match=models.MatchValue(value=False)))
        if filters.kinds:
            must.append(models.FieldCondition(key="kind", match=models.MatchAny(any=list(filters.kinds))))
        if filters.plan:
            must.append(models.FieldCondition(key="plan", match=models.MatchAny(any=[filters.plan, ""])))
        if filters.circle:
            must.append(models.FieldCondition(key="circle", match=models.MatchAny(any=[filters.circle, ""])))
        if filters.date_from or filters.date_to:
            must.append(models.FieldCondition(key="day", range=models.Range(
                gte=_day(filters.date_from) if filters.date_from else None,
                lte=_day(filters.date_to) if filters.date_to else None)))
        vector = self._embedder.embed([text])[0]
        result = self._client.query_points(self.collection, query=vector, query_filter=models.Filter(must=must),
                                           limit=limit, with_payload=["doc_id"])
        return [(p.payload["doc_id"], float(p.score)) for p in result.points]


def backlog(pg_dsn: str, index: VectorIndex) -> int:
    """索引に入れるべき文書の数(`indexed_at IS NULL`)。

    索引が中身を失っていたら(Qdrant のデータが消えた後の復旧)、全文書を「未投入」に戻してから数える。失ったかは、索引の中の
    点の数が「入れた」と記録した文書の数より少ないかで決める(入れ物を作ったかどうかの合図は、ほかの呼び出しが先に作ると
    消えるので使わない。一部だけ失ったときも入れ直す)。
    """
    index.ensure_collection()
    with psycopg.connect(pg_dsn, row_factory=dict_row, autocommit=True) as conn:
        recorded = conn.execute("SELECT count(*) AS n FROM document WHERE indexed_at IS NOT NULL").fetchone()["n"]
        if recorded and index.count() < recorded:
            log.warning("search index: holds fewer documents than recorded (%d); indexing everything again", recorded)
            conn.execute("UPDATE document SET indexed_at = NULL WHERE indexed_at IS NOT NULL")
        return conn.execute("SELECT count(*) AS n FROM document WHERE indexed_at IS NULL").fetchone()["n"]


def reindex(pg_dsn: str, index: VectorIndex, batch: int = 64) -> int:
    """`indexed_at IS NULL` の文書を索引に入れ、入れた時刻を書く。入れた件数を返す(失った索引は `backlog` が戻す)。

    途中で索引が落ちたら例外が出る。入れ終わった分だけ `indexed_at` が付き、残りは次の呼び出しで入る。
    """
    done = 0
    backlog(pg_dsn, index)
    with psycopg.connect(pg_dsn, row_factory=dict_row, autocommit=True) as conn:
        while True:
            rows = conn.execute(
                "SELECT doc_id, kind, title, body, plan, circle, doc_date, restricted FROM document "
                "WHERE indexed_at IS NULL ORDER BY doc_id LIMIT %s", (batch,)).fetchall()
            if not rows:
                break
            index.upsert(rows)
            conn.execute("UPDATE document SET indexed_at = now() WHERE doc_id = ANY(%s)",
                         ([r["doc_id"] for r in rows],))
            done += len(rows)
    if done:
        log.info("search index: %d documents indexed", done)
    return done
