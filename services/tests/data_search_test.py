"""検索の試験。PostgreSQL は実物、意味の検索は qdrant-client のメモリ上のモード。"""
from __future__ import annotations

from datetime import date

import psycopg
import pytest

from racopilot.search import HashingEmbedder, HybridSearch, VectorIndex, open_qdrant, reindex

DOCS = [
    # doc_id, kind, title, body, plan, circle, doc_date, restricted
    ("tariff:PP199:v2:c1", "tariff_clause", "Smart 199 clause 1", "Local voice calls are charged per 60 seconds pulse.",
     "PP199", None, date(2026, 12, 1), False),
    ("tariff:PP199:v2:c2", "tariff_clause", "Smart 199 clause 2", "Social media data is zero rated up to fair usage.",
     "PP199", None, date(2026, 12, 1), False),
    ("tariff:PP499:v1:c1", "tariff_clause", "Max 499 clause 1", "Roaming data is charged per 10 KB in partner networks.",
     "PP499", None, date(2026, 11, 1), False),
    ("complaint:C1", "complaint", "Complaint C1", "I was charged twice for the same data session yesterday.",
     "PP199", "CIRCLE07", date(2026, 12, 9), False),
    ("complaint:C2", "complaint", "Complaint C2", "Double charge on my data pack, please refund the amount.",
     "PP199", "CIRCLE11", date(2026, 12, 10), False),
    ("complaint:C3", "complaint", "Complaint C3", "Roaming charges were applied although I never left my city.",
     "PP499", "CIRCLE07", date(2026, 11, 20), False),
    ("fraud:N1", "fraud_note", "Fraud note N1", "Zero rated social data abused by a tunnelling app on cell cluster C-118.",
     None, "CIRCLE07", date(2026, 12, 10), True),
    ("incident:I1", "incident", "Incident I1", "Zero rated social data charged after tariff release; restricted review.",
     "PP199", None, date(2026, 12, 10), True),
]


@pytest.fixture
def docs(pg_dsn):
    with psycopg.connect(pg_dsn) as conn, conn.cursor() as cur:
        cur.executemany("INSERT INTO document (doc_id, kind, title, body, plan, circle, doc_date, source_ref, restricted) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, 'ref', %s)", DOCS)
    return pg_dsn


@pytest.fixture
def index():
    return VectorIndex(open_qdrant("local:///:memory:"), HashingEmbedder())


def ids(out):
    return [r["doc_id"] for r in out["results"]]


def test_hybrid_ranks_and_reports_mode(docs, index):
    search = HybridSearch(docs, index)
    out = search.search("charged twice for data session")
    assert out["mode"] == "hybrid"
    assert ids(out)[0] == "complaint:C1"
    assert out["results"][0]["matched"] == ["keyword", "semantic"]
    with psycopg.connect(docs) as conn:        # 検索のときに未投入の文書が索引に入る
        assert conn.execute("SELECT count(*) FROM document WHERE indexed_at IS NULL").fetchone()[0] == 0
    assert index.count() == len(DOCS)


def test_metadata_filters(docs, index):
    search = HybridSearch(docs, index)
    assert set(ids(search.search("data charge roaming", kinds=["complaint"]))) <= {"complaint:C1", "complaint:C2", "complaint:C3"}
    plan = search.search("data charge roaming voice", plan="PP499", limit=20)
    assert set(ids(plan)) == {"tariff:PP499:v1:c1", "complaint:C3"}
    circle = search.search("data charge refund roaming", circle="CIRCLE11", kinds=["complaint"], limit=20)
    assert ids(circle) == ["complaint:C2"]
    # circle を指定しても、circle を持たない文書(タリフの条項)は当たる
    assert "tariff:PP199:v2:c2" in ids(search.search("zero rated social data", circle="CIRCLE11", limit=20))
    dated = search.search("data charge roaming", date_from=date(2026, 12, 9), date_to=date(2026, 12, 9), limit=20)
    assert ids(dated) == ["complaint:C1"]


class RecordingIndex(VectorIndex):
    """意味の検索が返したものを、合わせる前に見るための記録。"""
    def query(self, text, filters, limit):
        self.last = super().query(text, filters, limit)
        return self.last


def test_restricted_is_excluded_inside_both_paths(docs):
    from racopilot.search import Filters, keyword_search
    from psycopg.rows import dict_row

    index = RecordingIndex(open_qdrant("local:///:memory:"), HashingEmbedder())
    search = HybridSearch(docs, index)
    query = "zero rated social data abused tunnelling"
    out = search.search(query, limit=20)
    assert "fraud:N1" not in ids(out) and "incident:I1" not in ids(out)
    assert all(d not in ("fraud:N1", "incident:I1") for d, _ in index.last)          # 意味の経路の中で除外
    with psycopg.connect(docs, row_factory=dict_row) as conn:                        # キーワードの経路の中で除外
        rows = keyword_search(conn, query, Filters(), 50)
        assert rows and all(not r["restricted"] and r["kind"] != "fraud_note" for r in rows)
        # 上位1件だけを取っても、見せてよい文書が返る(後から落とす作りなら空になる)
        top = keyword_search(conn, query, Filters(), 1)
        assert [r["doc_id"] for r in top] == ["tariff:PP199:v2:c2"]
    assert [d for d, _ in index.query(query, Filters(), 1)] == ["tariff:PP199:v2:c2"]

    allowed = search.search(query, limit=20, may_see_restricted=True)
    assert ids(allowed)[0] == "fraud:N1" and "incident:I1" in ids(allowed)
    assert {d for d, _ in index.last} >= {"fraud:N1", "incident:I1"}


class BrokenIndex(VectorIndex):
    down = True

    def query(self, text, filters, limit):
        if self.down:
            raise ConnectionError("qdrant is down")
        return super().query(text, filters, limit)

    def upsert(self, docs):
        if self.down:
            raise ConnectionError("qdrant is down")
        return super().upsert(docs)


def test_falls_back_to_keyword_and_reindexes_after_recovery(docs):
    index = BrokenIndex(open_qdrant("local:///:memory:"), HashingEmbedder())
    search = HybridSearch(docs, index)
    out = search.search("charged twice for data session")
    assert out["mode"] == "keyword" and ids(out)[0] == "complaint:C1"
    assert "fraud:N1" not in ids(search.search("zero rated social data", limit=20))
    with psycopg.connect(docs) as conn:
        assert conn.execute("SELECT count(*) FROM document WHERE indexed_at IS NOT NULL").fetchone()[0] == 0

    index.down = False                                    # 復旧
    out = search.search("charged twice for data session")
    assert out["mode"] == "hybrid"
    assert index.count() == len(DOCS)
    with psycopg.connect(docs) as conn:
        assert conn.execute("SELECT count(*) FROM document WHERE indexed_at IS NULL").fetchone()[0] == 0


def test_reindex_only_pending_and_rebuilds_lost_collection(docs, index):
    assert reindex(docs, index) == len(DOCS)
    assert reindex(docs, index) == 0
    with psycopg.connect(docs) as conn:
        conn.execute("INSERT INTO document (doc_id, kind, title, body, source_ref) "
                     "VALUES ('complaint:C9', 'complaint', 'Complaint C9', 'Balance deducted without usage.', 'C9')")
    assert reindex(docs, index) == 1
    # 索引のデータが消えた(作り直された)ら、全部を入れ直す
    fresh = VectorIndex(open_qdrant("local:///:memory:"), HashingEmbedder())
    assert reindex(docs, fresh) == len(DOCS) + 1
    assert fresh.count() == len(DOCS) + 1


def test_keyword_only_when_no_index(docs):
    out = HybridSearch(docs, None).search("roaming charges", limit=5)
    assert out["mode"] == "keyword" and ids(out)[0] in ("complaint:C3", "tariff:PP499:v1:c1")


def test_search_rebuilds_an_index_that_lost_its_data(docs):
    """Qdrant がデータごと失われて戻った(空の入れ物)。次の検索で全部を入れ直し、意味の検索がまた当たる。
    入れ物を作る呼び出しが先に走っても(作ったかどうかの合図に頼らない)、一部だけ失っても入れ直す。"""
    client = open_qdrant("local:///:memory:")
    search = HybridSearch(docs, VectorIndex(client, HashingEmbedder()))
    assert search.search("charged twice for data session")["mode"] == "hybrid"
    full = VectorIndex(client, HashingEmbedder()).count()
    assert full == len(DOCS)

    client.delete_collection("ra_documents")                  # データごと失った
    VectorIndex(client, HashingEmbedder()).ensure_collection()  # 別の呼び出しが先に空の入れ物を作った
    out = search.search("charged twice for data session")
    assert out["mode"] == "hybrid" and "semantic" in out["results"][0]["matched"]
    assert VectorIndex(client, HashingEmbedder()).count() == full

    from qdrant_client import models                           # 一部だけ失った
    client.delete("ra_documents", points_selector=models.PointIdsList(points=[VectorIndex.point_id("complaint:C1")]))
    search.search("charged twice for data session")
    assert VectorIndex(client, HashingEmbedder()).count() == full


def test_large_reindex_runs_in_the_background_and_search_answers_by_keyword_meanwhile(docs, monkeypatch):
    """索引がデータを失って戻った後の入れ直しが多いと、検索の要求の中では入れない(利用者の検索が時間切れになる)。
    裏で入れ直し、その間はキーワードだけで答える。終われば意味の検索に戻る。"""
    import racopilot.search.query as q

    monkeypatch.setattr(q, "INLINE_LIMIT", 1)          # 試験の文書は少ないので、「多い」の線を下げる
    client = open_qdrant("local:///:memory:")
    search = HybridSearch(docs, VectorIndex(client, HashingEmbedder()))
    first = search.search("charged twice for data session")
    assert first["mode"] == "keyword" and first["results"]           # 待たずに、キーワードで答える
    search._rebuilding.join(timeout=30)
    assert VectorIndex(client, HashingEmbedder()).count() == len(DOCS)
    assert search.search("charged twice for data session")["mode"] == "hybrid"
