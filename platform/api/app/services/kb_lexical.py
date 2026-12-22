"""Word-level matching for the knowledge base — the half cosine cannot do.

A 384-dimension hashing vector is a poor semantic model: it mostly remembers which
character n-grams appeared. Exact words are what it loses, and exact words are how a
Persian seller searches («گارانتی», «989155158861», «پارس‌دیزل»). So every candidate is
scored twice — once by the vector, once here — and the two are added.

This is deliberately index-free. The corpus scan is already bounded by kb_scan_limit and
reads text only, so the lexical pass costs nothing extra on Postgres or on the desktop's
SQLite, and neither needs an extension (or an FTS5 build of sqlite3) to be present.
"""

from __future__ import annotations

import re
from typing import Any

# Below this share of the query's words, a chunk is noise rather than a partial answer.
LEX_MIN = 0.34
# Weight of the word score against the vector score, in kb_retrieval._fuse.
W_VEC = 0.6
W_LEX = 0.4

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "0123456789" * 2)
_DIACRITICS = re.compile(r"[ً-ْٰـ]")
# ی/ك/ى are the Arabic shapes of ی/ک that appear in text typed on either keyboard.
_REWRITE = str.maketrans("يیكکىءؤأإء", "ییککیئئاائ")
_NONWORD = re.compile(r"[^\w]+", re.UNICODE)

_STOP = {
    "و", "به", "از", "که", "در", "بر", "با", "است", "هست", "نیست", "خود", "هر", "این",
    "آن", "ایا", "آیا", "چرا", "چطور", "چگونه", "وقتی", "کجا", "من", "تو", "شما", "ما",
    "یک", "الان", "الآن", "فقط", "هم", "چند", "بعد", "قبل", "برای", "تا", "یا", "چه",
    "چی", "کدام", "که",
    "ami", "a", "an", "the", "of", "is", "to", "in", "on", "for", "and",
}


def normalize_fa(text: str) -> str:
    """One spelling for one meaning: shared by the index side and the query side."""
    s = str(text or "").strip().lower()
    s = s.translate(_DIGITS).translate(_REWRITE)
    s = _DIACRITICS.sub("", s)
    s = s.replace("\u200c", " ")  # ZWNJ: می‌شود → می شود, so both halves can match
    return " ".join(s.split())


def tokens(text: str) -> list[str]:
    """Words worth matching on: normalized, no single letters, no pure stop words."""
    out: list[str] = []
    for raw in _NONWORD.split(normalize_fa(text)):
        if len(raw) < 2 or raw in _STOP:
            continue
        out.append(raw)
    return out


def score(query: str, content: str) -> float:
    """How much of the question this chunk answers, and how focused the chunk is.

    coverage = the part of the question the chunk repeats, density = the part of the
    chunk that is the question. A 500-char price list and a 6-word warranty sentence both
    contain «گارانتی»; only the second one is *about* it, and density is what separates them.
    """
    q = tokens(query)
    c = tokens(content)
    if not q or not c:
        return 0.0
    cset = set(c)
    matched = sum(1 for term in set(q) if _present(term, cset, c))
    if not matched:
        return 0.0
    coverage = matched / len(set(q))
    density = matched / len(cset)
    return round(0.75 * coverage + 0.25 * density, 4)


def _present(term: str, cset: set[str], cwords: list[str]) -> bool:
    if term in cset:
        return True
    if len(term) < 4:
        return False
    # Persian suffixes make an exact test useless (قیمت → قیمت‌ها, گارانتی → گارانتیاست).
    # A shared prefix of length ≥4 is the same word; shorter is coincidence.
    for word in cwords:
        if len(word) >= 4 and (word.startswith(term) or term.startswith(word)):
            return True
    return False


def rank(rows: list[Any], query: str, *, k: int = 4) -> list[tuple[Any, float]]:
    """Chunks whose words match the question, best first, capped at k."""
    scored = []
    for chunk in rows:
        value = score(query, chunk.content or "")
        if value >= LEX_MIN:
            scored.append((chunk, value))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[: max(1, int(k))]
