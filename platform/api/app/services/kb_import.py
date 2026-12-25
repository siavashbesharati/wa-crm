"""KB ingestion from external sources: a website URL or an uploaded Excel file.

Support-pasteable source: the panel only needs a URL or a .xlsx; everything
else (title, chunking, embedding, pgvector sync) reuses the normal knowledge
pipeline. No custom code per customer — each source is one queue row.
"""

from __future__ import annotations

import ipaddress
import socket
from datetime import datetime
from io import BytesIO
from urllib.parse import urlparse

import httpx
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import KnowledgeDoc, KnowledgeWebJob

MAX_BYTES = 3_000_000
MAX_CHARS = 60_000
MIN_CHARS = 200
EXCEL_MAX_BYTES = 8_000_000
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


def excel_to_text(data: bytes) -> dict:
    """Excel → one line per row («header: value | …»); first row of each sheet is headers."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        raise ValueError("فایل اکسل قابل خواندن نیست")
    out: list[str] = []
    total = 0
    truncated = False
    for ws in wb.worksheets:
        out.append(f"[برگه: {ws.title}]")
        header: list[str] | None = None
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else str(v).strip() for v in row]
            if not any(cells):
                continue
            if header is None:
                header = cells
                continue
            parts = []
            for idx, val in enumerate(cells):
                if not val:
                    continue
                label = header[idx] if idx < len(header) else ""
                parts.append(f"{label}: {val}" if label else val)
            if not parts:
                continue
            line = " | ".join(parts)
            if total + len(line) > MAX_CHARS:
                truncated = True
                break
            out.append(line)
            total += len(line)
        if truncated:
            out.append("[متن کوتاه شد — فایل خیلی بزرگ بود]")
            break
    wb.close()
    text = "\n".join(out).strip()
    if len(text) < 20:
        raise ValueError("فایل اکسل خالی است یا محتوای متنی ندارد")
    return {"title": "", "text": text}


def process_import_job(db: Session, *, job_id: str) -> str:
    """Claim one pending import job (web URL or Excel) and run it. Returns done/error/skipped."""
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
        if job.kind == "excel":
            if not job.file_data:
                raise ValueError("فایلی برای این کار ذخیره نشده است")
            page = excel_to_text(bytes(job.file_data))
            source = f"excel:{job.filename or 'file'}"[:200]
            job_title = job.filename or "اکسل"
        else:
            page = fetch_page_text(job.url)
            source = job.url
            job_title = page["title"] or job.url[:80]

        doc = (
            db.query(KnowledgeDoc)
            .filter(KnowledgeDoc.org_id == org_id, KnowledgeDoc.source == source)
            .first()
        )
        if doc is None:
            doc = KnowledgeDoc(org_id=org_id, title=job_title, source=source)
            db.add(doc)
            db.flush()
        else:
            # Same source re-import: fresh title, same doc → index_doc rebuilds its chunks.
            doc.title = job_title or doc.title
            db.add(doc)

        from app.services.kb_retrieval import index_doc

        chunk_count = index_doc(
            db, org_id=org_id, doc_id=doc.id, content=page["text"], commit=False, reason=job.kind
        )
        job.status = "done"
        job.title = doc.title
        job.doc_id = doc.id
        job.chars = len(page["text"])
        job.chunks = chunk_count
        job.error = ""
        job.last_synced_at = datetime.utcnow()
        job.finished_at = datetime.utcnow()
        # bytes served their purpose — keep rows light
        job.file_data = None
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
                "kind": job.kind,
                "url": job.url or "",
                "filename": job.filename or "",
                "doc_id": doc.id,
                "chars": job.chars,
                "chunks": job.chunks,
            },
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
    return "done"
