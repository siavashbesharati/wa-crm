from __future__ import annotations

import unittest

from app.services import kb_lexical


class TestNormalize(unittest.TestCase):
    def test_persian_and_arabic_spellings_become_one_form(self):
        self.assertEqual(kb_lexical.normalize_fa("گروهِ ۱۲۰ متری"), "گروه 120 متری")
        self.assertEqual(kb_lexical.normalize_fa("می‌شود"), "می شود")
        self.assertEqual(kb_lexical.normalize_fa("إبراهيم"), "ابراهیم")
        self.assertEqual(kb_lexical.normalize_fa("  قیمت\tروز  "), "قیمت روز")

    def test_a_digit_in_either_script_matches_a_latin_query(self):
        self.assertEqual(
            kb_lexical.normalize_fa("۰۹۱۲"), kb_lexical.normalize_fa("٠٩١٢")
        )
        self.assertNotIn("٠", kb_lexical.normalize_fa("۰٠"))

    def test_tokens_drops_stop_words_and_single_letters(self):
        self.assertEqual(kb_lexical.tokens("قیمت چنده؟ ۲۰۰۰"), ["قیمت", "چنده", "2000"])
        self.assertEqual(kb_lexical.tokens("این چه خبر است"), ["خبر"])
        self.assertEqual(kb_lexical.tokens(""), [])
        self.assertEqual(kb_lexical.tokens("!!!"), [])


class TestLexicalScore(unittest.TestCase):
    def test_an_unrelated_chunk_scores_zero(self):
        self.assertEqual(kb_lexical.score("گارانتی", "قیمت کابل شارژ"), 0.0)
        self.assertEqual(kb_lexical.score("", "هر متنی"), 0.0)
        self.assertEqual(kb_lexical.score("گارانتی", ""), 0.0)

    def test_a_suffix_is_the_same_word(self):
        self.assertGreater(kb_lexical.score("قیمت", "قیمت\u200cگذاری محصولات"), kb_lexical.LEX_MIN)
        self.assertGreater(kb_lexical.score("گارانتی", "گارانتیاست"), kb_lexical.LEX_MIN)

    def test_three_letters_need_an_exact_match(self):
        self.assertEqual(kb_lexical.score("زرد", "زردرنگ"), 0.0)
        self.assertEqual(kb_lexical.score("زرد", "پیراهن زرد"), 0.875)

    def test_a_focused_chunk_beats_a_long_one_with_the_same_coverage(self):
        query = "گارانتی سال"
        short = "گارانتی دو سال"
        long = "گارانتی " + " ".join(f"بند{i}" for i in range(30)) + " سال"
        self.assertGreater(kb_lexical.score(query, short), kb_lexical.score(query, long))

    def test_one_word_of_three_in_a_long_chunk_is_not_an_answer(self):
        partial = kb_lexical.score("گارانتی سال تمدید", "گارانتی " + " ".join(f"بند{i}" for i in range(20)))
        self.assertLess(partial, kb_lexical.LEX_MIN)
        # In a short chunk the same single word *is* worth a look: density says so.
        self.assertGreaterEqual(kb_lexical.score("گارانتی سال", "گارانتی دستگاه"), kb_lexical.LEX_MIN)

    def test_score_never_exceeds_one(self):
        self.assertLessEqual(kb_lexical.score("گارانتی", "گارانتی گارانتی گارانتی"), 1.0)


class TestLexicalRank(unittest.TestCase):
    class Chunk:
        def __init__(self, cid, content):
            self.id, self.content = cid, content

    def rows(self):
        return [
            self.Chunk("a", "گارانتی دستگاه دو سال است"),
            self.Chunk("b", "قیمت کابل شارژ سریع"),
            self.Chunk("c", "گارانتی سه ساله"),
        ]

    def test_rank_returns_only_matching_chunks_best_first(self):
        hits = kb_lexical.rank(self.rows(), "گارانتی")
        self.assertEqual({chunk.id for chunk, _ in hits}, {"a", "c"})
        scores = [value for _chunk, value in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(all(value >= kb_lexical.LEX_MIN for value in scores))

    def test_rank_honours_k(self):
        self.assertEqual(len(kb_lexical.rank(self.rows(), "گارانتی", k=1)), 1)

    def test_rank_on_an_empty_corpus(self):
        self.assertEqual(kb_lexical.rank([], "گارانتی"), [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
