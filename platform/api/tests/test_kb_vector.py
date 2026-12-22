from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import AiEvent, KnowledgeChunk, KnowledgeDoc, Organization
from app.services import kb_retrieval, kb_vector

ORG = "org-1"
DIM = 4


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class FakeDB:
    """Records SQL so the Postgres branch can be tested without a Postgres."""

    def __init__(self, rows=None):
        self.calls: list[tuple[str, dict]] = []
        self.rows = rows or []
        self.bind = SimpleNamespace(engine=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")))

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), dict(params or {})))
        return FakeResult(self.rows)

    def commit(self) -> None:
        self.calls.append(("COMMIT", {}))


def pinned_dim():
    """Keep the column width small so a padded literal stays readable in an assertion."""
    return patch.object(kb_vector, "vector_dim", return_value=DIM)


class TestPacking(unittest.TestCase):
    def test_a_short_vector_is_zero_padded_to_the_column_width(self):
        literal = kb_vector.packed([1.0, 0.5], DIM)
        self.assertEqual(json.loads(literal), [1.0, 0.5, 0.0, 0.0])

    def test_padding_does_not_change_cosine(self):
        from app.services.embeddings import cosine

        a, b = [0.9, 0.1, 0.4], [0.2, 0.8, 0.4]
        pad = lambda v: v + [0.0] * (DIM - len(v))  # noqa: E731
        self.assertAlmostEqual(cosine(pad(a), pad(b)), cosine(a, b), places=9)

    def test_a_vector_wider_than_the_column_is_refused(self):
        self.assertEqual(kb_vector.packed([1.0] * (DIM + 1), DIM), "")
        self.assertEqual(kb_vector.packed([], DIM), "")

    def test_the_column_fits_whichever_provider_is_configured(self):
        settings = SimpleNamespace(embedding_dim=384, crm_embedding_dim=1536)
        with patch("app.config.get_settings", return_value=settings):
            self.assertEqual(kb_vector.vector_dim(), 1536)
        with patch(
            "app.config.get_settings",
            return_value=SimpleNamespace(embedding_dim=384, crm_embedding_dim=0),
        ):
            self.assertEqual(kb_vector.vector_dim(), 384)


class TestSql(unittest.TestCase):
    def test_search_sends_a_dim_filter_and_a_padded_literal(self):
        db = FakeDB(rows=[("c1", 0.42), ("c2", 0.10)])
        with pinned_dim():
            out = kb_vector.search(db, ORG, [1.0, 0.0], dim=2, k=5)
        self.assertEqual(out, [("c1", 0.42), ("c2", 0.10)])
        sql, params = db.calls[0]
        self.assertIn("embedding_vec <=> CAST(:q AS vector)", sql)
        self.assertIn("dim = :dim", sql)  # the shape rule, moved into the database
        self.assertIn("org_id = :org", sql)
        self.assertEqual(params["dim"], 2)
        self.assertEqual(params["k"], 5)
        self.assertEqual(json.loads(params["q"]), [1.0, 0.0, 0.0, 0.0])

    def test_counts_separates_stored_from_comparable(self):
        db = FakeDB(rows=[(9, 7, 4)])
        kb_vector.counts(db, ORG, dim=384)
        sql, params = db.calls[0]
        self.assertIn("filter (where embedding_vec is not null and dim = :dim)", sql)
        self.assertEqual(params, {"org": ORG, "dim": 384})

    def test_sync_writes_one_update_per_chunk(self):
        db = FakeDB()
        with pinned_dim():
            written = kb_vector.sync(db, {"a": [1.0], "b": []})
        self.assertEqual(written, 1)
        self.assertEqual(len(db.calls), 1)
        self.assertEqual(json.loads(db.calls[0][1]["v"]), [1.0, 0.0, 0.0, 0.0])

    def test_sync_missing_only_touches_unindexed_rows(self):
        body = json.dumps([0.5, 0.5])
        db = FakeDB(rows=[("a", body)])
        with pinned_dim():
            stats = kb_vector.sync_missing(db)
        self.assertEqual((stats["written"], stats["scanned"]), (1, 1))
        sql = db.calls[0][0]
        self.assertIn("embedding_vec is null", sql)
        self.assertIn("dim > 0", sql)


class TestOffPostgres(unittest.TestCase):
    """The desktop keeps working with the JSON column alone — no DDL, no error."""

    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=engine,
            tables=[
                Organization.__table__,
                KnowledgeDoc.__table__,
                KnowledgeChunk.__table__,
                AiEvent.__table__,
            ],
        )
        self.db = Session(engine)
        self.db.add(Organization(id=ORG, name="bidar"))
        self.db.add(KnowledgeDoc(id="doc-1", org_id=ORG, title="قیمت"))
        self.chunk = KnowledgeChunk(
            org_id=ORG, doc_id="doc-1", content="گارانتی دو سال", embedding=[1.0, 0.0], dim=2
        )
        self.db.add(self.chunk)
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def test_every_entry_point_is_a_no_op(self):
        self.assertFalse(kb_vector.is_postgres(self.db))
        self.assertIsNone(kb_vector.search(self.db, ORG, [1.0, 0.0], dim=2))
        self.assertEqual(kb_vector.sync(self.db, {self.chunk.id: [1.0, 0.0]}), 0)
        self.assertEqual(kb_vector.sync_missing(self.db)["reason"], "not_postgres")
        self.assertEqual(kb_vector.ensure_schema(self.db.get_bind()), {"ok": False, "reason": "not_postgres"})

    def test_retrieval_falls_back_to_the_python_ranking(self):
        self.assertIsNone(kb_retrieval._ann_hits(self.db, ORG, [1.0, 0.0], floor=0.0, k=3))
        with patch.object(kb_retrieval, "embed_for_kb", return_value=([1.0, 0.0], "local_hash")):
            hits, meta = kb_retrieval.search(self.db, ORG, "گارانتی")
        self.assertEqual(meta["engine"], "local")
        self.assertEqual([c.id for c, _ in hits], [self.chunk.id])


class TestServerPath(unittest.TestCase):
    """A Postgres session whose ANN answers are scripted, rows loaded for real."""

    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=engine,
            tables=[
                Organization.__table__,
                KnowledgeDoc.__table__,
                KnowledgeChunk.__table__,
                AiEvent.__table__,
            ],
        )
        self.db = Session(engine)
        self.db.add(Organization(id=ORG, name="bidar"))
        self.db.add(KnowledgeDoc(id="doc-1", org_id=ORG, title="قیمت"))
        self.strong = self.add("گارانتی دستگاه دو سال است", [1.0, 0.0])
        self.weak = self.add("قیمت کابل", [0.9, 0.1])
        self.wordy = self.add("ارسال سفارش", [0.0, 1.0])
        self.settings = SimpleNamespace(kb_scan_limit=100, kb_min_score=0.0)

    def tearDown(self):
        self.db.close()

    def add(self, content: str, vector: list[float]) -> KnowledgeChunk:
        chunk = KnowledgeChunk(
            org_id=ORG, doc_id="doc-1", content=content, embedding=vector,
            dim=len(vector), provider="local_hash",
        )
        self.db.add(chunk)
        self.db.commit()
        return chunk

    def server(self, pairs, *, counts=None):
        stack = [
            patch.object(kb_vector, "is_postgres", return_value=True),
            patch.object(
                kb_vector,
                "counts",
                return_value=counts or {"total": 3, "indexed": 3, "eligible": 3},
            ),
            patch.object(kb_vector, "search", return_value=pairs),
            patch.object(kb_retrieval, "get_settings", return_value=self.settings),
            patch.object(kb_retrieval, "embed_for_kb", return_value=([1.0, 0.0], "local_hash")),
        ]
        for ctx in stack:
            ctx.start()
        self.addCleanup(lambda: [ctx.stop() for ctx in reversed(stack)])

    def test_the_database_ranking_is_used_and_reported(self):
        self.server([(self.strong.id, 0.91), (self.weak.id, 0.55)])
        hits, meta = kb_retrieval.search(self.db, ORG, "گارانتی")
        self.assertEqual(meta["engine"], "pgvector")
        self.assertEqual([c.id for c, _ in hits], [self.strong.id, self.weak.id])
        self.assertEqual(meta["dim_skipped"], 0)

    def test_a_score_below_the_floor_is_dropped_even_when_sql_returned_it(self):
        self.server([(self.strong.id, 0.9), (self.weak.id, 0.01)])
        hits, _meta = kb_retrieval.search(self.db, ORG, "گارانتی", k=3)
        self.assertEqual([c.id for c, _ in hits], [self.strong.id])

    def test_the_word_pass_still_adds_what_the_index_missed(self):
        # pgvector is asked for a vector nothing matches; «ارسال سفارش» answers on words.
        self.server([(self.wordy.id, 0.0)])
        hits, meta = kb_retrieval.search(self.db, ORG, "ارسال سفارش", k=3)
        self.assertEqual(meta["engine"], "pgvector")
        self.assertEqual([c.id for c, _ in hits], [self.wordy.id])
        self.assertEqual(meta["promoted"], 1)

    def test_an_empty_index_falls_back_instead_of_answering_nothing(self):
        self.server([], counts={"total": 3, "indexed": 0, "eligible": 0})
        hits, meta = kb_retrieval.search(self.db, ORG, "گارانتی")
        self.assertEqual(meta["engine"], "local")  # the scan decided, not the index
        self.assertEqual(hits[0][0].id, self.strong.id)

    def test_a_vector_too_wide_for_the_column_is_refused_before_sql(self):
        with patch.object(kb_vector, "is_postgres", return_value=True), patch.object(
            kb_vector, "vector_dim", return_value=1
        ):
            self.assertIsNone(kb_vector.search(FakeDB(), ORG, [1.0, 0.0, 0.0], dim=3))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
