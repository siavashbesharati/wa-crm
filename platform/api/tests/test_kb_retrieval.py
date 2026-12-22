from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import AiEvent, KnowledgeChunk, KnowledgeDoc, Organization
from app.services import kb_lexical, kb_retrieval
from app.services.embeddings import chunk_text, content_sha1, embed_text

ORG = "org-1"
BIG = "سلام" * 200  # one paragraph, longer than the 500-char window
TWO = BIG + "\nگارانتی دستگاه دو سال است"  # → exactly two parts


def hot(dim: int, index: int) -> list[float]:
    vector = [0.0] * dim
    vector[index] = 1.0
    return vector


class TestKbRetrieval(unittest.TestCase):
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
        self.db.commit()
        self.doc = KnowledgeDoc(id="doc-1", org_id=ORG, title="قیمت روز")
        self.db.add(self.doc)
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def add_chunk(self, content: str, vector: list[float], **kw) -> KnowledgeChunk:
        chunk = KnowledgeChunk(
            org_id=ORG,
            doc_id=self.doc.id,
            content=content,
            embedding=vector,
            dim=len(vector),
            **kw,
        )
        self.db.add(chunk)
        self.db.commit()
        return chunk

    # ——— indexing ———

    def test_index_doc_stores_a_hash_dim_and_provider_per_chunk(self):
        with patch.object(
            kb_retrieval, "embed_for_kb", return_value=(hot(6, 1), "openai:test-small")
        ) as embed:
            count = kb_retrieval.index_doc(self.db, org_id=ORG, doc_id=self.doc.id, content=TWO)
        self.assertEqual(count, 2)
        rows = self.db.query(KnowledgeChunk).all()
        self.assertEqual(len(rows), count)
        self.assertEqual(embed.call_count, count)
        for row in rows:
            self.assertEqual(row.dim, 6)
            self.assertEqual(row.provider, "openai:test-small")
            self.assertEqual(row.content_hash, content_sha1(row.content))
            self.assertEqual(len(row.embedding), 6)

    def test_reindexing_reuses_unchanged_text_and_forgets_removed_text(self):
        first = f"{BIG}\nباند مشکی"
        with patch.object(kb_retrieval, "embed_for_kb", return_value=(hot(4, 0), "local_hash")):
            kb_retrieval.index_doc(self.db, org_id=ORG, doc_id=self.doc.id, content=first)
            before = {c.id: c.content_hash for c in self.db.query(KnowledgeChunk).all()}
            with patch.object(
                kb_retrieval, "embed_for_kb", return_value=(hot(4, 0), "local_hash")
            ) as embed:
                kb_retrieval.index_doc(
                    self.db, org_id=ORG, doc_id=self.doc.id, content=BIG, reason="edit"
                )
        after = {c.id: c.content_hash for c in self.db.query(KnowledgeChunk).all()}
        self.assertEqual(embed.call_count, 0)  # surviving text was never re-embedded
        self.assertEqual(set(after) - set(before), set())  # no new rows
        self.assertTrue(all(h in before.values() for h in after.values()))
        for chunk in self.db.query(KnowledgeChunk).all():
            self.assertNotIn("باند مشکی", chunk.content)

    def test_append_chunk_writes_the_same_provenance(self):
        with patch.object(kb_retrieval, "embed_for_kb", return_value=(hot(8, 3), "openai:m")):
            kb_retrieval.append_chunk(self.db, org_id=ORG, doc_id=self.doc.id, text="  سلام  ")
        chunk = self.db.query(KnowledgeChunk).one()
        self.assertEqual(chunk.content, "سلام")
        self.assertEqual((chunk.dim, chunk.provider), (8, "openai:m"))
        self.assertEqual(chunk.content_hash, content_sha1("سلام"))
        with patch.object(kb_retrieval, "embed_for_kb") as embed:
            kb_retrieval.append_chunk(self.db, org_id=ORG, doc_id=self.doc.id, text="   ")
        self.assertEqual(embed.call_count, 0)

    def test_appending_the_same_answer_twice_stores_it_once(self):
        answer = "ارسال از تهران دو روز کاری"
        with patch.object(
            kb_retrieval, "embed_for_kb", return_value=(hot(4, 1), "local_hash")
        ) as embed:
            kb_retrieval.append_chunk(self.db, org_id=ORG, doc_id=self.doc.id, text=answer)
            kb_retrieval.append_chunk(self.db, org_id=ORG, doc_id=self.doc.id, text=f"  {answer} \n")
        self.assertEqual(embed.call_count, 1)
        self.assertEqual(self.db.query(KnowledgeChunk).count(), 1)

    # ——— searching ———

    def test_search_returns_the_comparable_chunk_and_says_why(self):
        self.add_chunk("قیمت باند", hot(5, 2))
        self.add_chunk("سلام", hot(5, 4))
        with patch.object(kb_retrieval, "embed_for_kb", return_value=(hot(5, 2), "local_hash")):
            hits, meta = kb_retrieval.search(self.db, ORG, "قیمت", k=2)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][0].content, "قیمت باند")
        self.assertAlmostEqual(hits[0][1], 1.0)
        self.assertEqual(meta["engine"], "local")
        self.assertEqual(meta["total"], 2)
        self.assertEqual(meta["scanned"], 2)
        self.assertEqual(meta["dim_skipped"], 0)
        self.assertEqual(meta["hits"], 1)
        self.assertGreater(meta["floor"], 0)

    def test_search_drops_a_chunk_below_the_floor(self):
        self.add_chunk("متن بی‌ربط", hot(5, 4))
        with patch.object(kb_retrieval, "embed_for_kb", return_value=(hot(5, 0), "local_hash")):
            hits, meta = kb_retrieval.search(self.db, ORG, "قیمت")
        self.assertEqual(hits, [])
        self.assertEqual(meta["hits"], 0)

    def test_search_never_ranks_vectors_of_another_dimension(self):
        self.add_chunk("قدیمی", hot(384, 1), provider="local_hash")
        self.add_chunk("جدید", hot(1536, 7), provider="openai:text-embedding-3-small")
        with patch.object(
            kb_retrieval, "embed_for_kb", return_value=(hot(1536, 7), "openai:text-embedding-3-small")
        ):
            hits, meta = kb_retrieval.search(self.db, ORG, "جدید")
        self.assertEqual([c.content for c, _ in hits], ["جدید"])
        self.assertEqual(meta["dim_skipped"], 1)
        self.assertEqual(meta["dim"], 1536)
        self.assertNotIn("stale_corpus", meta)

    def test_search_falls_back_to_hash_when_no_chunk_matches_the_model(self):
        body = "گارانتی دستگاه دو سال است"
        self.add_chunk(body, embed_text(body))
        self.db.query(KnowledgeChunk).update({"provider": "local_hash"})
        self.db.commit()
        with patch.object(
            kb_retrieval, "embed_for_kb", return_value=(hot(1536, 3), "openai:text-embedding-3-small")
        ):
            hits, meta = kb_retrieval.search(self.db, ORG, body)
        self.assertEqual(len(hits), 1)
        self.assertEqual(meta["provider"], "local_hash")
        self.assertEqual(meta["dim"], len(embed_text(body)))
        self.assertEqual(meta["query_dim"], 1536)
        self.assertTrue(meta["stale_corpus"])

    def test_retrieve_is_the_list_form_and_titles_names_the_source(self):
        self.add_chunk("کابل شارژ سریع", hot(5, 1))
        with patch.object(kb_retrieval, "embed_for_kb", return_value=(hot(5, 1), "local_hash")):
            hits = kb_retrieval.retrieve(self.db, ORG, "کابل")
        self.assertEqual(len(hits), 1)
        self.assertEqual(kb_retrieval.titles_for(self.db, hits), {self.doc.id: "قیمت روز"})
        self.assertEqual(kb_retrieval.titles_for(self.db, []), {})

    def test_search_on_an_empty_query_reports_skipped(self):
        with patch.object(kb_retrieval, "embed_for_kb", return_value=([0.0] * 384, "local_hash")):
            hits, meta = kb_retrieval.search(self.db, ORG, "")
        self.assertEqual(hits, [])
        self.assertEqual(meta["skipped"], "empty_query")

    def test_scan_limit_caps_the_corpus(self):
        for i in range(6):
            self.add_chunk(f"تکه {i}", hot(5, i % 5))
        settings = SimpleNamespace(kb_scan_limit=2, kb_min_score=0.0)
        with patch.object(kb_retrieval, "get_settings", return_value=settings), patch.object(
            kb_retrieval, "embed_for_kb", return_value=(hot(5, 0), "local_hash")
        ):
            _hits, meta = kb_retrieval.search(self.db, ORG, "تکه")
        self.assertEqual(meta["scanned"], 2)
        self.assertEqual(meta["total"], 6)

    # ——— floors ———

    def test_floor_is_stricter_for_a_real_model_than_for_the_hash(self):
        settings = SimpleNamespace(kb_min_score=0.0)
        with patch.object(kb_retrieval, "get_settings", return_value=settings):
            self.assertEqual(kb_retrieval.min_score_for("local_hash", 384), kb_retrieval.MIN_SCORE_LOCAL)
            self.assertEqual(kb_retrieval.min_score_for("openai:x", 1536), kb_retrieval.MIN_SCORE_MODEL)
        with patch.object(kb_retrieval, "get_settings", return_value=SimpleNamespace(kb_min_score=0.9)):
            self.assertEqual(kb_retrieval.min_score_for("local_hash", 384), 0.9)

    # ——— backfill and cleanup ———

    def test_stamp_existing_labels_hash_rows_without_calling_the_model(self):
        body = "ارسال سفارش از تهران دو روز کاری"
        self.add_chunk(body, embed_text(body))  # the pre-provenance shape
        stats = kb_retrieval.stamp_existing(self.db)
        chunk = self.db.query(KnowledgeChunk).one()
        self.assertEqual(stats["kept"], 1)
        self.assertEqual(stats["reembedded"], 0)
        self.assertEqual((chunk.provider, chunk.dim), ("local_hash", len(embed_text(body))))
        self.assertEqual(chunk.content_hash, content_sha1(body))

    def test_stamp_existing_reembeds_a_vector_it_cannot_identify(self):
        chunk = self.add_chunk("مجهول", [0.5] * 7)
        with patch.object(kb_retrieval, "embed_for_kb", return_value=(hot(4, 2), "openai:new")):
            stats = kb_retrieval.stamp_existing(self.db)
        self.db.refresh(chunk)
        self.assertEqual(stats["reembedded"], 1)
        self.assertEqual((chunk.provider, chunk.dim, chunk.embedding), ("openai:new", 4, hot(4, 2)))

    def test_stamp_existing_leaves_already_named_rows_alone(self):
        chunk = self.add_chunk("سلام", hot(6, 1), provider="openai:old", content_hash="x")
        with patch.object(kb_retrieval, "embed_for_kb") as embed:
            stats = kb_retrieval.stamp_existing(self.db)
        self.assertEqual((stats["kept"], stats["reembedded"]), (1, 0))
        self.assertEqual(embed.call_count, 0)
        self.assertEqual(chunk.provider, "openai:old")

    def test_purge_orphans_removes_text_left_behind_by_an_old_delete(self):
        self.add_chunk("بی‌صاحب", hot(4, 1))
        self.db.query(KnowledgeDoc).delete()
        self.db.commit()
        self.assertEqual(kb_retrieval.purge_orphans(self.db), 1)
        self.assertEqual(self.db.query(KnowledgeChunk).count(), 0)
        self.assertEqual(kb_retrieval.purge_orphans(self.db), 0)

    def test_chunks_of_other_orgs_are_never_scanned(self):
        self.db.add(
            KnowledgeChunk(
                org_id="org-2", doc_id="doc-9", content="رقیب", embedding=hot(5, 0), dim=5
            )
        )
        self.db.commit()
        with patch.object(kb_retrieval, "embed_for_kb", return_value=(hot(5, 0), "local_hash")):
            hits, meta = kb_retrieval.search(self.db, ORG, "رقیب")
        self.assertEqual(hits, [])
        self.assertEqual(meta["total"], 0)

    def test_index_doc_output_of_chunking_is_what_gets_stored(self):
        parts = chunk_text(TWO)
        self.assertEqual(len(parts), 2)
        with patch.object(kb_retrieval, "embed_for_kb", return_value=(hot(3, 0), "local_hash")):
            kb_retrieval.index_doc(self.db, org_id=ORG, doc_id=self.doc.id, content=TWO)
        stored = {c.content for c in self.db.query(KnowledgeChunk).all()}
        self.assertEqual(stored, set(parts))


class TestSearchFusion(unittest.TestCase):
    """The word pass is what carries an answer when the hashing vector forgets it."""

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
        self.db.add(KnowledgeDoc(id="doc-1", org_id=ORG, title="قیمت روز"))
        self.db.commit()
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

    def search(self, query: str, vector: list[float], **kw):
        with patch.object(kb_retrieval, "get_settings", return_value=self.settings), patch.object(
            kb_retrieval, "embed_for_kb", return_value=(vector, "local_hash")
        ):
            return kb_retrieval.search(self.db, ORG, query, **kw)

    def test_a_word_match_enters_when_the_vector_misses(self):
        chunk = self.add("گارانتی دستگاه دو سال است", hot(5, 0))
        hits, meta = self.search("گارانتی چند سال است", hot(5, 4))
        self.assertEqual([c.id for c, _ in hits], [chunk.id])
        self.assertAlmostEqual(hits[0][1], round(kb_lexical.W_LEX * 0.875, 4))
        self.assertEqual((meta["lexical"], meta["promoted"]), (1, 1))
        self.assertEqual(meta["hits"], 1)

    def test_a_pure_semantic_hit_keeps_its_cosine(self):
        self.add("قیمت باند", hot(5, 2))
        hits, _meta = self.search("سلام", hot(5, 2))
        self.assertAlmostEqual(hits[0][1], 1.0, places=4)

    def test_agreement_lifts_a_weak_hit_and_stays_below_one(self):
        self.add("گارانتی", [0.7071, 0.7071])
        hits, _meta = self.search("گارانتی چطور", [1.0, 0.0])
        self.assertGreater(hits[0][1], 0.7071)
        self.assertLess(hits[0][1], 0.9)

    def test_fused_hits_are_still_capped_by_k(self):
        for i in range(4):
            self.add(f"گارانتی بند {i}", hot(6, i))
        hits, meta = self.search("گارانتی", hot(6, 5), k=2)
        self.assertEqual(len(hits), 2)
        self.assertEqual(meta["lexical"], 4)
        self.assertEqual(meta["promoted"], 2)

    def test_a_question_in_another_language_of_the_same_words_still_finds_nothing(self):
        self.add("گارانتی دستگاه", hot(5, 1))
        hits, meta = self.search("warranty", hot(5, 4))
        self.assertEqual(hits, [])
        self.assertEqual((meta["lexical"], meta["promoted"]), (0, 0))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
