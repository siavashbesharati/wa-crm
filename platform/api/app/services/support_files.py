"""Storage helpers for support ticket attachments.

Files live under ``app/../data/support_uploads/<org_id>/<ticket_id>/`` and the
database only keeps the relative path, display name, mime and size.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
ROOT = _DATA_DIR / "support_uploads"

MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024  # 8 MB, matches the UI hint

_EXT_RE = re.compile(r"^\.[a-z0-9]{1,10}$")

# Served as opaque downloads so a crafted HTML/SVG upload cannot execute.
_RISKY_MIME = {
    "text/html",
    "application/xhtml+xml",
    "image/svg+xml",
    "application/javascript",
    "text/javascript",
    "application/x-javascript",
}


def clean_filename(filename: str | None) -> str:
    name = Path((filename or "").replace("\x00", "")).name.strip()
    name = re.sub(r"\s+", " ", name)
    return name[:180] or "attachment"


def save_attachment(*, org_id: str, ticket_id: str, filename: str | None, content: bytes) -> str:
    """Persist bytes on disk and return the relative path for the database."""
    display = clean_filename(filename)
    ext = Path(display).suffix.lower()
    if not _EXT_RE.match(ext):
        ext = ""
    relative_dir = Path(org_id) / ticket_id
    target_dir = (ROOT / relative_dir).resolve()
    if not _is_inside_root(target_dir):
        raise ValueError("invalid storage path")
    target_dir.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{ext}"
    (target_dir / stored).write_bytes(content)
    return (relative_dir / stored).as_posix()


def resolve_attachment(relative_path: str | None) -> Path | None:
    if not relative_path:
        return None
    target = (ROOT / relative_path).resolve()
    if not _is_inside_root(target) or not target.is_file():
        return None
    return target


def remove_attachment(relative_path: str | None) -> None:
    target = resolve_attachment(relative_path)
    if target:
        try:
            target.unlink()
        except OSError:
            pass


def download_media_type(mime: str | None) -> str:
    value = (mime or "").strip().lower() or "application/octet-stream"
    if value in _RISKY_MIME:
        return "application/octet-stream"
    return value[:120]


def _is_inside_root(path: Path) -> bool:
    try:
        path.relative_to(ROOT.resolve())
        return True
    except ValueError:
        return False
