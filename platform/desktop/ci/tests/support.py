"""Shared local-only test helpers."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import socketserver
import threading
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def make_exe(
    path: Path,
    *,
    size: int = 40 * 1024 * 1024 + 77,
    marker: bytes = b"\0",
) -> tuple[str, int]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        if marker == b"\0":
            handle.truncate(size)
        else:
            chunk = marker * 1024
            remaining = size
            while remaining > 0:
                piece = chunk[:remaining]
                handle.write(piece)
                remaining -= len(piece)
    digest = sha256_file(path)
    sidecar = Path(str(path) + ".sha256")
    sidecar.write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    return digest, size


def make_metadata(
    *,
    version: str,
    commit_sha: str,
    sha256: str,
    size_bytes: int,
    pr_number: int = 7,
    release_id: str = "a" * 32,
    requested_by: str = "vps-operator",
    triggered_at: str = "2026-12-22T11:59:00Z",
) -> dict:
    return {
        "version": version,
        "commit_sha": commit_sha,
        "sha256": sha256,
        "size_bytes": size_bytes,
        "pr_number": pr_number,
        "release_id": release_id,
        "requested_by": requested_by,
        "triggered_at": triggered_at,
        "built_at": "2026-12-22T11:55:00Z",
    }


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class LocalHTTPServer:
    """Tiny localhost HTTP server for mock API/download/production tests."""

    def __init__(self, handler):
        self.requests: list[dict] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def _record(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                item = {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                }
                outer.requests.append(item)
                return item

            def do_GET(self):
                item = self._record()
                handler(self, item)

            def do_POST(self):
                item = self._record()
                handler(self, item)

            def send_json(self, data, status=200):
                raw = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(raw)

            def send_bytes(self, data: bytes, status=200, headers: dict | None = None):
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                if data:
                    self.wfile.write(data)

        self.server = _ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        return False
