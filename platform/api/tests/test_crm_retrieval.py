from __future__ import annotations

import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import CrmIndexChunk, Organization
from app.services import crm_index
from app.services.embeddings import cosine, embed_text

ORG = "org-1"
DIM = 384
QUERY = "گارانتی دستگاه دو سال"


def hot(index: int, dim: int = DIM) -> list[float]:
    vector = [0.0] * dim
    vector[index] = 1.0
    return vector


class TestCrmRetrieval(unittest.TestCase):
    """The coach reads CRM chunks; words are as much a reason to show one as cosine."""

    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=engine, tables=[Organization.__table__, CrmIndexChunk.__table__]
        )
        self.db = Session(engine)
        self.db.add(Organization(id=ORG, name="bidar"))
        self.db.commit()
        self.qv = embed_text(QUERY)
        assert len(self.qv) == DIM
        self.patcher = patch.object(
            crm_index, "embed_crm_text", return_value=(self.qv, "local_hash")
        )
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.db.close()

    def add(self, entity_id: str, content: str, vector: list[float]) -> CrmIndexChunk:
        row = CrmIndexChunk(
            org_id=ORG,
            entity_type="lead",
            entity_id=entity_id,
            content=content,
            embedding=vector,
            meta={"name": entity_id},
        )
        self.db.add(row)
        self.db.commit()
        return row

    def retrieve(self, **kw):
        return {
            chunk.id: score
            for chunk, score in crm_index.retrieve_crm_context(self.db, ORG, QUERY, **kw)
        }

    def test_a_vector_miss_the_words_can_still_bring_in(self):
        # Orthogonal vector: cosine 0.0, so this used to be dropped entirely.
        row = self.add("lead-words", "گارانتی دستگاه دو سال است", hot(300))
        hits = crm_index.retrieve_crm_context(self.db, ORG, QUERY)
        self.assertIn(row, [chunk for chunk, _ in hits])
        self.assertGreater(hits[0][1], 0.0)

    def test_a_strong_semantic_hit_still_ranks_above_a_word_match(self):
        exact = self.add("lead-exact", "متنی بی‌ربط", self.qv)
        words = self.add("lead-words", "گارانتی دستگاه دو سال است", hot(300))
        self.assertEqual(cosine(self.qv, words.embedding), 0.0)
        hits = crm_index.retrieve_crm_context(self.db, ORG, QUERY)
        self.assertEqual([chunk.id for chunk, _ in hits][0], exact.id)
        self.assertLess(hits[0][1], 1.0 + 1e-9)

    def test_another_model_dimension_is_still_not_comparable(self):
        row = self.add("lead-1536", "متنی بی‌ربط کاملاً", hot(9, dim=1536))
        self.assertEqual(self.retrieve().get(row.id), None)

    def test_k_bounds_the_result(self):
        for i in range(6):
            self.add(f"lead-{i}", f"گارانتی دستگاه {i} دو سال", hot(300 + i))
        self.assertLessEqual(len(crm_index.retrieve_crm_context(self.db, ORG, QUERY, k=2)), 2)

    def test_an_empty_index_or_query_returns_nothing(self):
        self.assertEqual(crm_index.retrieve_crm_context(self.db, ORG, QUERY), [])
        self.add("lead-1", "گارانتی دستگاه دو سال", self.qv)
        self.assertEqual(crm_index.retrieve_crm_context(self.db, ORG, ""), [])
        self.assertEqual(crm_index.retrieve_crm_context(self.db, "", QUERY), [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
