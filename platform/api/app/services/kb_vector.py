"""Postgres-native vector storage for the knowledge base — server only.

The JSON ``embedding`` column stays the source of truth: the desktop runs on SQLite, and one
JSON column has to serve both. On the server this keeps a parallel ``embedding_vec`` so the
cosine happens inside the database in C instead of parsing thousands of JSON arrays in
Python, and an HNSW index appears once the corpus is big enough for approximate search to
pay for itself (below a few thousand chunks an exact scan is faster *and* complete).

Short local-hash vectors are zero-padded to the column width. Padding preserves cosine
exactly — the added terms contribute nothing to the dot product or to either norm — but it
also makes a 384-d hash and a 1536-d model vector look comparable, so every search filters
on ``dim`` and the shape check in ``kb_retrieval`` stays where it was.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger("kb")

# Created only when it can help: pgvector's own guidance is that a flat exact scan wins
# well below this size, and an approximate index would trade recall nobody needs.
HNSW_MIN_ROWS = 2000
HNSW_INDEX = "kb_chunk_embedding_vec_hnsw"


def vector_dim() -> int:
    """Column width: wide enough for the local hash and for any configured model."""
    from app.config import get_settings

    settings = get_settings()
    return max(int(settings.embedding_dim or 0), int(settings.crm_embedding_dim or 0), 384)


def is_postgres(db: Session | None = None) -> bool:
    bind = getattr(db, "bind", None) if db is not None else None
    engine = getattr(bind, "engine", bind)
    if engine is None:
        from app.database import engine as default_engine

        engine = default_engine
    return getattr(getattr(engine, "dialect", None), "name", "") == "postgresql"


def ensure_schema(engine: Any) -> dict[str, Any]:
    """Add the vector column, and the ANN index once the corpus deserves one.

    Called at boot by two workers at the same instant, so every statement runs in its own
    transaction and "already exists" / "already a member of" is a normal outcome.
    """
    if getattr(getattr(engine, "dialect", None), "name", "") != "postgresql":
        return {"ok": False, "reason": "not_postgres"}
    dim = vector_dim()
    out: dict[str, Any] = {"ok": True, "dim": dim, "column": "exists", "index": "skip"}
    with engine.begin() as conn:
        exists = conn.execute(
            text(
                "select 1 from information_schema.columns "
                "where table_name='knowledge_chunks' and column_name='embedding_vec'"
            )
        ).first()
        if exists is None:
            try:
                conn.execute(
                    text(f"ALTER TABLE knowledge_chunks ADD COLUMN embedding_vec vector({dim})")
                )
                out["column"] = "created"
            except Exception as exc:  # noqa: BLE001 - the other worker won the race
                if "exist" not in str(exc).lower():
                    raise
    with engine.begin() as conn:
        rows = int(conn.execute(text("select count(*) from knowledge_chunks")).scalar() or 0)
        if rows < HNSW_MIN_ROWS:
            return out
        try:
            conn.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS {HNSW_INDEX} ON knowledge_chunks "
                    "USING hnsw (embedding_vec vector_cosine_ops)"
                )
            )
            out["index"] = "ready"
        except Exception as exc:  # noqa: BLE001 - an unbuildable index must not stop the app
            logger.warning("kb hnsw index skipped: %s", exc)
            out["index"] = "failed"
    return out


def packed(vector: list[float], dim: int) -> str:
    """pgvector literal, zero-padded to the column width ('' when it cannot fit)."""
    values = [float(v) for v in (vector or [])]
    if not values or len(values) > dim:
        return ""
    values += [0.0] * (dim - len(values))
    return "[" + ",".join(f"{v:.6g}" for v in values) + "]"


def sync(db: Session, chunk_ids: dict[str, list[float]], *, commit: bool = False) -> int:
    """Write embedding_vec for the given chunks. Silent no-op off Postgres."""
    if not chunk_ids or not is_postgres(db):
        return 0
    dim = vector_dim()
    written = 0
    for cid, vector in chunk_ids.items():
        literal = packed(vector, dim)
        if not literal:
            continue
        db.execute(
            text("UPDATE knowledge_chunks SET embedding_vec = CAST(:v AS vector) WHERE id = :i"),
            {"v": literal, "i": cid},
        )
        written += 1
    if commit and written:
        db.commit()
    return written


def sync_missing(db: Session, *, org_id: str = "", limit: int = 0, commit: bool = True) -> dict:
    """Backfill rows written before the column existed (or by a crashed worker)."""
    if not is_postgres(db):
        return {"ok": False, "reason": "not_postgres", "scanned": 0, "written": 0}
    dim = vector_dim()
    sql = (
        "select id, embedding::text as blob from knowledge_chunks "
        "where embedding_vec is null and dim > 0"
    )
    args: dict[str, Any] = {}
    if org_id:
        sql += " and org_id = :org"
        args["org"] = org_id
    sql += " order by created_at asc"
    if limit:
        sql += " limit :lim"
        args["lim"] = int(limit)
    rows = db.execute(text(sql), args).all()
    written = 0
    for cid, blob in rows:
        try:
            vector = json.loads(blob or "[]")
        except (TypeError, ValueError):
            continue
        literal = packed(vector, dim)
        if not literal:
            continue
        db.execute(
            text("UPDATE knowledge_chunks SET embedding_vec = CAST(:v AS vector) WHERE id = :i"),
            {"v": literal, "i": cid},
        )
        written += 1
    if commit:
        db.commit()
    return {"ok": True, "scanned": len(rows), "written": written, "dim": dim}


def counts(db: Session, org_id: str, *, dim: int = 0) -> dict[str, int]:
    """How much of this org's corpus the SQL path can actually use.

    ``eligible`` is the part a query of length ``dim`` may be ranked against — the same
    shape rule the Python path applies, before it decides whether to bother.
    """
    sql = (
        "select count(*) as total, "
        "count(*) filter (where embedding_vec is not null) as indexed"
    )
    args: dict[str, Any] = {"org": org_id}
    if dim:
        sql += ", count(*) filter (where embedding_vec is not null and dim = :dim) as eligible"
        args["dim"] = int(dim)
    else:
        sql += ", 0 as eligible"
    sql += " from knowledge_chunks where org_id = :org"
    row = db.execute(text(sql), args).first()
    return {
        "total": int(row[0] or 0),
        "indexed": int(row[1] or 0),
        "eligible": int(row[2] or 0),
    }


def search(
    db: Session, org_id: str, vector: list[float], *, dim: int, k: int = 8
) -> list[tuple[str, float]] | None:
    """[(chunk_id, cosine)] best-first, or None when the caller must scan in Python.

    ``dim`` is the *real* vector length, not the padded one: it is what keeps a chunk
    embedded by another model out of the ranking, exactly as the Python path does.
    """
    if not is_postgres(db):
        return None
    literal = packed(vector, vector_dim())
    if not literal:
        return None
    rows = db.execute(
        text(
            "select id, 1 - (embedding_vec <=> CAST(:q AS vector)) as score "
            "from knowledge_chunks "
            "where org_id = :org and dim = :dim and embedding_vec is not null "
            "order by embedding_vec <=> CAST(:q AS vector) limit :k"
        ),
        {"q": literal, "org": org_id, "dim": int(dim), "k": max(1, int(k))},
    ).all()
    return [(str(cid), float(score)) for cid, score in rows]
