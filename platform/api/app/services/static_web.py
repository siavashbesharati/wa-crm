"""Serve the static Next export from the packaged API — one origin, no Node runtime.

The desktop build ships `platform/web/out` (see `platform/web/scripts/desktop-build.mjs`)
next to the Python code. The browser then talks to `http://127.0.0.1:8000/api/...` and
loads its pages from the same host, which is what `lib/api.ts:8` already assumes
(`window.location.origin + "/api"`), so neither side needs a base-URL override.

Why a hand-written resolver instead of `StaticFiles(html=True)`: `StaticFiles` returns 404
for a path it has no file for, and a static export has no file for a URL the user pastes or
bookmark-hits after a client-side navigation, because Next wrote `<page>.html`. The packaged
app needs `/leads` to resolve to the file Next actually emitted, and unknown paths under
`/api/` must stay 404 rather than silently receiving an HTML page.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

logger = logging.getLogger("web_static")

# Set by the desktop launcher when the export lives outside the code bundle.
WEB_DIR_ENV = "BIDAR_WEB_DIR"

# Served by the catch-all below; mounting them as StaticFiles first would shadow it.
RESERVED_PREFIXES = ("api", "docs", "redoc", "openapi.json", "health")


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    override = (str(__import__("os").environ.get(WEB_DIR_ENV, "")) or "").strip()
    if override:
        roots.append(Path(override).expanduser())
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        # PyInstaller unpacks bundled data here; the build script copies out/ to web/.
        roots.append(Path(frozen) / "web")
    # platform/api/app/services/static_web.py -> platform/web/out
    roots.append(Path(__file__).resolve().parents[3] / "web" / "out")
    return roots


def web_root() -> Path | None:
    """The export directory, if one is actually present and built."""
    for root in _candidate_roots():
        if (root / "index.html").is_file():
            return root.resolve()
    return None


def _resolve(root: Path, url_path: str) -> Path | None:
    """Map a URL path to an exported file, refusing anything outside root."""
    clean = url_path.strip("/")
    if not clean:
        return root / "index.html"
    candidate_dir = (root / clean).resolve()
    # Symlink or "../" escape must not reach the customer's filesystem.
    if not candidate_dir.is_relative_to(root):
        return None
    for candidate in (
        candidate_dir / "index.html",  # Next's default export layout
        Path(str(candidate_dir) + ".html"),  # trailingSlash variations
        candidate_dir if candidate_dir.is_file() else None,
    ):
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def mount_static_web(app: FastAPI) -> Path | None:
    """Attach the exported UI. Returns the served directory, or None if there is no build.

    Called only for EDITION=desktop, so a stray `out/` directory can never change what the
    hosted API serves.
    """
    root = web_root()
    if root is None:
        logger.info("no static export found (%s); API serves only /api", WEB_DIR_ENV)
        return None

    app.mount("/_next", StaticFiles(directory=str(root / "_next")), name="next-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def exported_page(full_path: str):
        if full_path.split("/", 1)[0] in RESERVED_PREFIXES:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        target = _resolve(root, full_path)
        if target is None:
            # No SPA fallback: every desktop page is in the export, so a miss is a real 404.
            target = root / "404.html"
            if not target.is_file():
                return JSONResponse(status_code=404, content={"detail": "Not Found"})
            return FileResponse(target, status_code=404, media_type="text/html; charset=utf-8")
        # Only an .html body needs the charset; assets keep their own detected type.
        media_type = "text/html; charset=utf-8" if target.suffix == ".html" else None
        return FileResponse(target, media_type=media_type)

    logger.info("serving desktop UI from %s", root)
    return root
