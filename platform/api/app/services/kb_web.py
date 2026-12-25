"""KB ingestion from a website URL: queue row → fetch → plain text → index_doc.

Support-pasteable source: the panel only needs a URL; everything else (title,
chunking, embedding, pgvector sync) reuses the normal knowledge pipeline.
"""

from __future__ import annotations

import ipaddress
import socket
from datetime import datetime
from urllib.parse import urlparse

import httpx
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import KnowledgeDoc, KnowledgeWebJob

MAX_BYTES = 3_000_000
MAX_CHARS = 60_000
MIN_CHARS = 200
_UA = "Mozilla/5.0 (compatible; BidarKB/1.0; +https://bidar-app.ir)"


def validate_url(url: str) -> None:
    """Only public http(s) URLs — block files/localhost/private ranges (SSRF)."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("آدرس باید با http:// یا https:// شروع شود")
    try:
        infos = socket.getaddrinfo(p.hostname, None)
    except OSError:
        raise ValueError("هاست پیدا نشد")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise ValueError("آدرس‌های داخلی یا لوکال مجاز نیستند")


def fetch_page_text(url: str) -> dict:
    """Fetch a URL and reduce it to plain text. Raises ValueError with a user-facing message."""
    validate_url(url)
    with httpx.Client(
        follow_redirects=True,
        timeout=20.0,
        max_redirects=5,
        headers={"User-Agent": _UA, "Accept-Language": "fa,en;q=0.8"},
    ) as client:
        resp = client.get(url)
    # Redirects could land on an internal host even when the entry URL was fine.
    if str(resp.url) != url:
        validate_url(str(resp.url))
    ctype = (resp.headers.get("content-type") or "").lower()
    if resp.status_code >= 400:
        raise ValueError(f"سایت پاسخ نداد (کد {resp.status_code})")
    if len(resp.content) > MAX_BYTES:
        raise ValueError("صفحه خیلی بزرگ است")
    is_html = "html" in ctype or "xml" in ctype or not ctype
    is_text = "text/plain" in ctype
    if not is_html and not is_text:
        raise ValueError(f"نوع محتوا قابل خواندن نیست ({ctype.split(';')[0] or 'نامشخص'})")

    title = ""
    if is_html:
        from bs4 import BeautifulSoup, NavigableString

        soup = BeautifulSoup(resp.text or "", "html.parser")
        # <template> content is invisible in browsers but often holds the whole
        # page on JS-filled landings — unwrap it BEFORE decomposing scripts,
        # otherwise the decompose pass empties it and the page yields nothing.
        for tag in soup.find_all("template"):
            tag.unwrap()
        # bs4 ≥ 4.13 parses template text as TemplateString, which get_text()
        # silently skips even after the unwrap above — normalize to plain text.
        try:
            from bs4.element import TemplateString

            for node in soup.find_all(string=lambda s: isinstance(s, TemplateString)):
                node.replace_with(NavigableString(str(node)))
        except ImportError:
            pass
        for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
            tag.decompose()
        if soup.title and soup.title.get_text(strip=True):
            title = soup.title.get_text(strip=True)
        else:
            meta = soup.find("meta", attrs={"property": "og:title"})
            if meta is None:
                meta = soup.find("h1")
            title = (meta.get("content") or meta.get_text(strip=True) or "") if meta else ""
        text = soup.get_text("\n")
    else:
        text = resp.text or ""
        for ln in text.splitlines():
            ln = ln.strip()
            if ln:
                title = ln[:200]
                break

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    text = "\n".join(lines)
    if len(text) < MIN_CHARS:
        raise ValueError("متن قابل استخراج پیدا نشد (احتمالاً صفحه با جاوااسکریپت رندر می‌شود)")
    return {"title": title.strip()[:200], "text": text[:MAX_CHARS]}


def process_web_job(db: Session, *, job_id: str) -> str:
    """Claim one pending job and run it. Returns done/error/skipped."""
    claimed = (
        db.execute(
            update(KnowledgeWebJob)
            .where(KnowledgeWebJob.id == job_id, KnowledgeWebJob.status == "pending")
            .values(status="running")
        ).rowcount
        or 0
    )
    db.commit()
    if not claimed:
        return "skipped"

    job = db.get(KnowledgeWebJob, job_id)
    if job is None:
        return "skipped"
    org_id = job.org_id
    try:
        page = fetch_page_text(job.url)
        doc = (
            db.query(KnowledgeDoc)
            .filter(KnowledgeDoc.org_id == org_id, KnowledgeDoc.source == job.url)
            .first()
        )
        if doc is None:
            doc = KnowledgeDoc(
                org_id=org_id, title=page["title"] or job.url[:80], source=job.url[:200]
            )
            db.add(doc)
            db.flush()
        else:
            # Same URL re-read: fresh title, same doc → index_doc rebuilds its chunks.
            doc.title = page["title"] or doc.title or job.url[:80]
            db.add(doc)

        from app.services.kb_retrieval import index_doc

        chunk_count = index_doc(
            db, org_id=org_id, doc_id=doc.id, content=page["text"], commit=False, reason="web"
        )
        job.status = "done"
        job.title = doc.title
        job.doc_id = doc.id
        job.chars = len(page["text"])
        job.chunks = chunk_count
        job.error = ""
        job.finished_at = datetime.utcnow()
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        job = db.get(KnowledgeWebJob, job_id)
        if job is not None:
            job.status = "error"
            job.error = str(exc)[:500]
            job.finished_at = datetime.utcnow()
            db.commit()
        return "error"

    # Same post-commit tail as upload_knowledge: Pinecone push + worker retry.
    try:
        from app.services import pinecone_kb
        from app.services.ai_reply import org_platform_infra_allowed
        from app.services.ai_events import record_ai_event
        from app.services.queue import enqueue

        pinecone_ok = False
        if pinecone_kb.is_configured(db) and org_platform_infra_allowed(db, org_id):
            try:
                pinecone_kb.upsert_doc_from_db(db, org_id=org_id, doc_id=doc.id)
                pinecone_ok = True
            except Exception:  # noqa: BLE001
                pinecone_ok = False
        enqueue("embed", {"doc_id": doc.id, "org_id": org_id, "pinecone_ok": pinecone_ok})
        record_ai_event(
            db,
            org_id=org_id,
            event_type="kb_web_ingest",
            payload={
                "url": job.url,
                "doc_id": doc.id,
                "chars": job.chars,
                "chunks": job.chunks,
            },
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
    return "done"
