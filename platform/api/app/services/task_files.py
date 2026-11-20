"""Storage helpers for work-item (task) attachments.

Files live under ``app/../data/task_attachments/<org_id>/<task_id>/`` and the
database only keeps the relative path, display name, mime and size.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from app.services.support_files import clean_filename, download_media_type

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
ROOT = _DATA_DIR / "task_attachments"

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB, matches the UI hint

_EXT_RE_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789")


def _safe_ext(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if 1 < len(ext) <= 11 and set(ext[1:]) <= _EXT_RE_CHARS:
        return ext
    return ""


def save_attachment(
    *, org_id: str, task_id: str, filename: str | None, content: bytes
) -> str:
    """Persist bytes on disk and return the relative path for the database."""
    display = clean_filename(filename)
    relative_dir = Path(org_id) / task_id
    target_dir = (ROOT / relative_dir).resolve()
    if not _is_inside_root(target_dir):
        raise ValueError("invalid storage path")
    target_dir.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{_safe_ext(display)}"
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


def remove_task_dir(org_id: str, task_id: str) -> None:
    directory = (ROOT / org_id / task_id).resolve()
    if not _is_inside_root(directory) or not directory.is_dir():
        return
    for child in directory.iterdir():
        if child.is_file():
            try:
                child.unlink()
            except OSError:
                pass
    try:
        directory.rmdir()
    except OSError:
        pass


__all__ = [
    "MAX_ATTACHMENT_BYTES",
    "ROOT",
    "download_media_type",
    "remove_attachment",
    "remove_task_dir",
    "resolve_attachment",
    "save_attachment",
]


def _is_inside_root(path: Path) -> bool:
    try:
        path.relative_to(ROOT.resolve())
        return True
    except ValueError:
        return False
