"""Knowledge-base indexing and retrieval — the only place RAG touches embeddings.

Before this module existed, four call sites wrote KnowledgeChunk.embedding with the
local hashing trick and the reader pulled every chunk of the organisation into Python.
Both ends are here now, and every chunk carries the model that produced it, because a
1536-d OpenAI vector and a 384-d local vector must never be ranked against each other.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import KnowledgeChunk, KnowledgeDoc
from app.services import kb_lexical, kb_vector
from app.services.embeddings import (
    chunk_text,
    cosine,
    content_sha1,
    embed_crm_text,
    embed_text,
)

logger = logging.getLogger("kb")

EVENT_INDEX = "kb_index"
EVENT_SEARCH = "kb_search"

# The local hash puts nearly all its mass in a few buckets, so unrelated Persian text
# scores ~0.001. A real model scores unrelated text ~0.15, so the same floor would let
# the whole knowledge base into the prompt.
MIN_SCORE_LOCAL = 0.02
MIN_SCORE_MODEL = 0.20


def embed_for_kb(db: Session | None, org_id: str, text: str) -> tuple[list[float], str]:
    """(vector, provider) for one string: the configured model, else the local hash."""
    try:
        return embed_crm_text(db, text, org_id=org_id)
    except Exception:  # noqa: BLE001 - a missing key must not break an upload
        logger.exception("kb embed failed org=%s; using local hash", org_id)
        return embed_text(text), "local_hash"


def min_score_for(provider: str, dim: int) -> float:
    settings = get_settings()
    if settings.kb_min_score > 0:
        return settings.kb_min_score
    return MIN_SCORE_LOCAL if provider == "local_hash" or dim <= 512 else MIN_SCORE_MODEL


def index_doc(
    db: Session,
    *,
    org_id: str,
    doc_id: str,
    content: str,
    commit: bool = True,
    reason: str = "upload",
) -> int:
    """Rebuild a doc's chunks. Text whose hash is already stored keeps its vector.

    Returns the chunk count the doc ends up with. Rows whose text disappeared are
    deleted, so an edited document cannot keep answering with a removed paragraph.
    """
    parts = list(dict.fromkeys(chunk_text(content)))
    stored = {
        c.content_hash: c
        for c in db.query(KnowledgeChunk)
        .filter(KnowledgeChunk.org_id == org_id, KnowledgeChunk.doc_id == doc_id)
        .all()
        if c.content_hash
    }
    wanted = {content_sha1(part) for part in parts}
    for digest, chunk in stored.items():
        if digest not in wanted:
            db.delete(chunk)

    embedded = 0
    fresh: list[tuple[Any, list[float]]] = []
    for part in parts:
        digest = content_sha1(part)
        if digest in stored:
            continue
        vector, provider = embed_for_kb(db, org_id, part)
        chunk = KnowledgeChunk(
            org_id=org_id,
            doc_id=doc_id,
            content=part,
            embedding=vector,
            content_hash=digest,
            dim=len(vector),
            provider=provider,
        )
        db.add(chunk)
        fresh.append((chunk, vector))
        embedded += 1

    db.flush()
    if commit:
        db.commit()
    kb_vector.sync(db, {chunk.id: vector for chunk, vector in fresh})
    logger.info(
        "kb indexed org=%s doc=%s parts=%s embedded=%s reason=%s",
        org_id,
        doc_id,
        len(parts),
        embedded,
        reason,
    )
    _record(
        db,
        org_id=org_id,
        event_type=EVENT_INDEX,
        payload={"doc_id": doc_id, "parts": len(parts), "embedded": embedded, "reason": reason},
    )
    return len(parts)


def append_chunk(db: Session, *, org_id: str, doc_id: str, text: str, commit: bool = False) -> None:
    """One chunk for the onboarding answers, with the same provenance as a document.

    Twice the same answer is twice the same weight in the ranking, so a repeat is dropped
    rather than deduped later: onboarding appends as the operator answers, and an edited
    answer gets appended again before the doc is reindexed.
    """
    body = (text or "").strip()
    if not body:
        return
    if (
        db.query(KnowledgeChunk.id)
        .filter(
            KnowledgeChunk.org_id == org_id,
            KnowledgeChunk.doc_id == doc_id,
            KnowledgeChunk.content == body,
        )
        .first()
    ):
        return
    vector, provider = embed_for_kb(db, org_id, body)
    chunk = KnowledgeChunk(
        org_id=org_id,
        doc_id=doc_id,
        content=body,
        embedding=vector,
        content_hash=content_sha1(body),
        dim=len(vector),
        provider=provider,
    )
    db.add(chunk)
    if commit:
        db.commit()
    else:
        db.flush()
    kb_vector.sync(db, {chunk.id: vector})


def search(
    db: Session, org_id: str, query: str, *, k: int = 4, record: bool = True
) -> tuple[list[tuple[Any, float]], dict[str, Any]]:
    """Top-k chunks plus the numbers behind the decision. Prefer Pinecone when configured.

    Cosine decides the order, exact words decide who is allowed in and get a bonus — a
    hashing vector forgets «گارانتی» often enough that words alone carry the answer.
    """
    from types import SimpleNamespace

    from app.services import pinecone_kb

    started = time.perf_counter()
    qv, provider = embed_for_kb(db, org_id, query)
    if not any(qv):
        return [], {"skipped": "empty_query"}

    if pinecone_kb.is_configured(db):
        try:
            hits = pinecone_kb.search(org_id=org_id, query=query, k=k, db=db)
            out = [
                (
                    SimpleNamespace(
                        id=h.id, content=h.content, doc_id=h.doc_id, org_id=org_id, embedding=[]
                    ),
                    float(h.score),
                )
                for h in hits
            ]
            if out:
                meta = {"engine": "pinecone", "hits": len(out), "top": out[0][1], "provider": provider}
                if record:
                    _record(db, org_id=org_id, event_type=EVENT_SEARCH, payload=meta)
                return out, meta
        except Exception as exc:  # noqa: BLE001
            logger.warning("pinecone search failed org=%s: %s; falling back", org_id, exc)

    settings = get_settings()
    total = db.query(KnowledgeChunk.id).filter(KnowledgeChunk.org_id == org_id).count()
    floor = min_score_for(provider, len(qv))
    model_dim = len(qv)

    # On the server the database does the cosine; on the desktop Python ranks the scan.
    fast = _ann_hits(db, org_id, qv, floor=floor, k=k)
    rows = _corpus(db, org_id, settings, vectors=fast is None)
    scanned = len(rows)
    if fast is None:
        hits, mismatched = _rank(rows, qv, floor=floor, k=k)
    else:
        hits, mismatched = fast
    stale = fast is None and bool(rows) and mismatched == scanned and provider != "local_hash"
    if stale:
        # The key arrived after the corpus was built, so nothing is comparable. Ranking on
        # the hash the chunks actually have keeps answers grounded (at old quality) instead
        # of silently returning nothing until someone reindexes.
        qv, provider = embed_text(query), "local_hash"
        floor = min_score_for(provider, len(qv))
        hits, mismatched = _rank(rows, qv, floor=floor, k=k)
    hits, lex = _fuse(rows, query, hits, k=k)

    meta = {
        "engine": "pgvector" if fast is not None else "local",
        "provider": provider,
        "dim": len(qv),
        "query_dim": model_dim,
        "total": total,
        "scanned": scanned,
        "dim_skipped": mismatched,
        "hits": len(hits),
        "top": round(float(hits[0][1]), 4) if hits else 0.0,
        "floor": floor,
        "lexical": lex["matched"],
        "promoted": lex["promoted"],
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }
    if stale:
        meta["stale_corpus"] = True
        logger.warning(
            "kb org=%s: no chunk matches the configured model (query dim %s) — ranked on the "
            "local hash instead, run stamp_existing",
            org_id,
            model_dim,
        )
    elif mismatched:
        logger.warning(
            "kb org=%s skipped %s chunks with a different vector shape (query dim %s) — reindex",
            org_id,
            mismatched,
            len(qv),
        )
    if record:
        _record(db, org_id=org_id, event_type=EVENT_SEARCH, payload=meta)
    return hits, meta


def _rank(rows: list, qv: list[float], *, floor: float, k: int) -> tuple[list, int]:
    scored: list[tuple[Any, float]] = []
    mismatched = 0
    for chunk in rows:
        vector = chunk.embedding or []
        if len(vector) != len(qv):
            # A chunk embedded by another model (or never embedded) cannot be compared.
            mismatched += 1
            continue
        scored.append((chunk, cosine(qv, vector)))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return [pair for pair in scored[: max(1, int(k))] if pair[1] >= floor], mismatched


def _corpus(db: Session, org_id: str, settings: Any, *, vectors: bool = True) -> list:
    """The bounded scan. Newest first: if the cap bites, it bites on the oldest text.

    ``vectors=False`` leaves the JSON embeddings out of the SELECT — the word pass only
    reads text, and on the server the vectors came from pgvector already.
    """
    from sqlalchemy.orm import defer

    query = db.query(KnowledgeChunk)
    if not vectors:
        query = query.options(defer(KnowledgeChunk.embedding))
    return (
        query.filter(KnowledgeChunk.org_id == org_id)
        .order_by(KnowledgeChunk.created_at.desc())
        .limit(max(1, int(settings.kb_scan_limit)))
        .all()
    )


def _ann_hits(db: Session, org_id: str, qv: list[float], *, floor: float, k: int):
    """(hits, dim_skipped) from pgvector, or None when Python has to rank the corpus.

    None is also the answer when the column exists but nothing has been backfilled into it:
    an empty index must not read as "no chunk matches", which would skip the stale-corpus
    fallback and return nothing at all.
    """
    if not kb_vector.is_postgres(db):
        return None
    try:
        stats = kb_vector.counts(db, org_id, dim=len(qv))
        if not stats["indexed"] or not stats["eligible"]:
            return None
        pairs = kb_vector.search(db, org_id, qv, dim=len(qv), k=max(4, int(k) * 3))
    except Exception:  # noqa: BLE001 - a missing column or extension is not a search failure
        logger.exception("kb pgvector search failed org=%s; scanning instead", org_id)
        return None
    if not pairs:
        return None
    by_id = {cid: score for cid, score in pairs}
    rows = db.query(KnowledgeChunk).filter(KnowledgeChunk.id.in_(list(by_id))).all()
    hits = [(row, by_id[row.id]) for row in rows if by_id[row.id] >= floor]
    hits.sort(key=lambda pair: pair[1], reverse=True)
    return hits[: max(1, int(k))], stats["total"] - stats["eligible"]


def _fuse(rows: list, query: str, vec_hits: list, *, k: int) -> tuple[list, dict[str, int]]:
    """Let the words a cosine missed still reach the prompt, without overrating them.

    A chunk needs either score to be a candidate; having both is a bonus, never a penalty:
    `vec + W_LEX*lex*(1-vec)` keeps a pure semantic hit at its own number and lifts a
    half-matching one, while a word-only hit caps at W_LEX and so stays below any decent
    semantic hit. Both ends of that formula are what the tests and the operator see.
    """
    lex_all = kb_lexical.rank(rows, query, k=max(1, len(rows)))
    if not lex_all:
        return vec_hits, {"matched": 0, "promoted": 0}
    by_id = {chunk.id: value for chunk, value in lex_all}
    out = [
        (chunk, round(vec + kb_lexical.W_LEX * by_id.get(chunk.id, 0.0) * (1.0 - vec), 4))
        for chunk, vec in vec_hits
    ]
    seen = {chunk.id for chunk, _ in vec_hits}
    promoted = 0
    for chunk, lex in lex_all[: max(1, int(k))]:
        if chunk.id in seen:
            continue
        out.append((chunk, round(kb_lexical.W_LEX * lex, 4)))
        promoted += 1
    out.sort(key=lambda pair: pair[1], reverse=True)
    return out[: max(1, int(k))], {"matched": len(lex_all), "promoted": promoted}


def retrieve(db: Session, org_id: str, query: str, *, k: int = 4) -> list[tuple[Any, float]]:
    """The list-only form callers want."""
    hits, _meta = search(db, org_id, query, k=k)
    return hits


def titles_for(db: Session, hits: list[tuple[Any, float]]) -> dict[str, str]:
    """Doc title per chunk, for answers that can cite where a line came from."""
    doc_ids = {getattr(chunk, "doc_id", "") for chunk, _ in hits if getattr(chunk, "doc_id", "")}
    if not doc_ids:
        return {}
    return {
        doc.id: (doc.title or "").strip()
        for doc in db.query(KnowledgeDoc).filter(KnowledgeDoc.id.in_(doc_ids)).all()
    }


def stamp_existing(db: Session, *, org_id: str = "", limit: int = 0, commit: bool = True) -> dict:
    """Give chunks written before provenance existed a hash, a dim and a provider.

    A row is only re-embedded when its stored vector cannot be trusted (no provider, or
    a dim that does not match the vector). That is also how a hash-only base moves onto
    the configured model: the first pass after a key is set rewrites every legacy row.
    """
    query = db.query(KnowledgeChunk)
    if org_id:
        query = query.filter(KnowledgeChunk.org_id == org_id)
    if limit:
        query = query.limit(int(limit))
    rows = query.order_by(KnowledgeChunk.created_at.asc()).all()

    kept = reembedded = 0
    providers: dict[str, int] = {}
    resync: dict[str, list[float]] = {}
    for row in rows:
        vector = row.embedding or []
        digest = content_sha1(row.content)
        row.content_hash = row.content_hash or digest
        trusted = (row.provider or "") and int(row.dim or 0) == len(vector)
        if trusted:
            kept += 1
            providers[row.provider] = providers.get(row.provider, 0) + 1
            continue
        if _is_local_hash(vector, row.content):
            # Proven rather than guessed from the length, so a stray model vector is
            # never relabelled and then ranked as if it were a hash.
            row.dim, row.provider = len(vector), "local_hash"
            kept += 1
            providers["local_hash"] = providers.get("local_hash", 0) + 1
            continue
        new_vector, provider = embed_for_kb(db, row.org_id, row.content)
        row.embedding = new_vector
        row.dim = len(new_vector)
        row.provider = provider
        row.content_hash = digest
        resync[row.id] = new_vector
        reembedded += 1
        providers[provider] = providers.get(provider, 0) + 1

    db.flush()
    if commit:
        db.commit()
    # Rows that only needed a label are left to sync_missing, which finds them by NULL.
    kb_vector.sync(db, resync)
    stats = {
        "total": len(rows),
        "kept": kept,
        "reembedded": reembedded,
        "providers": providers,
    }
    logger.info("kb stamp org=%s %s", org_id or "*", stats)
    if org_id:
        _record(db, org_id=org_id, event_type=EVENT_INDEX, payload={**stats, "reason": "stamp"})
    return stats


def _is_local_hash(vector: list, content: str) -> bool:
    """True when the stored numbers are exactly what embed_text would produce today."""
    if not vector or len(vector) != int(get_settings().embedding_dim):
        return False
    try:
        mine = embed_text(content)
    except Exception:  # noqa: BLE001
        return False
    if len(mine) != len(vector):
        return False
    return max((abs(a - float(b)) for a, b in zip(mine, vector)), default=1.0) < 1e-6


def purge_orphans(db: Session) -> int:
    """Delete chunks whose document is gone — the residue of pre-CASCADE installs."""
    from sqlalchemy import not_, select

    kept = select(KnowledgeDoc.id)
    rows = (
        db.query(KnowledgeChunk)
        .filter(not_(KnowledgeChunk.doc_id.in_(kept)))
        .delete(synchronize_session=False)
    )
    if rows:
        db.commit()
        logger.warning("removed %s knowledge chunks without a document", rows)
    return int(rows or 0)


def _record(db: Session, *, org_id: str, event_type: str, payload: dict[str, Any]) -> None:
    from app.services.ai_events import record_ai_event

    try:
        record_ai_event(db, org_id=org_id, event_type=event_type, payload=payload)
        db.flush()
    except Exception:  # noqa: BLE001 - telemetry never breaks an answer
        logger.debug("kb telemetry failed org=%s event=%s", org_id, event_type, exc_info=True)
