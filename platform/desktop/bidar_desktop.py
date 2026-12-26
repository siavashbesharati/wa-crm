"""Desktop entry point — the one process a customer starts (frozen by bidar.spec).

Responsibilities, in order: set the edition, wait for nothing, serve, and get out of the
user's way. Everything persistent lives in app.config.desktop_data_dir() (%LOCALAPPDATA%\\Bidar
on Windows); the install directory is treated as read-only, which is why no path here is
relative to __file__.

Modes:
  api     (default) FastAPI + the exported Next UI, preceded by a tiny local loader page.
  worker  the background loop (campaign sends, follow-ups, AI queue).
  sync    the laptop's uplink to the hosted server on its own.
  supervisor  what bidar.cmd runs: this process plus the worker, the sync client and the three
              channel connectors, each restarted if it dies.

The connectors are children of the supervisor, not of this process: WhatsApp is a bundled Node
file needing node.exe, Bale and Divar are their own Python trees — all of them beside this file in
the payload zip, and none of them inside the frozen exe. See platform/desktop/README.md.
"""

from __future__ import annotations

import http.server
import json
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

DEFAULT_PORT = 8765
_SESSION_LOG_STREAM = None

if not getattr(sys, "frozen", False):
    # A frozen build has app.* inside the archive. Run as a plain script, Python puts
    # platform/desktop on sys.path, so the API package has to be added by hand.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))


def _env() -> None:
    # setdefault, so a support ticket can say "set BIDAR_PORT=8100 and retry" and actually work.
    os.environ.setdefault("EDITION", "desktop")
    os.environ.setdefault("APP_ENV", "production")
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONUNBUFFERED", "1")


def _data_dir() -> Path:
    # Keep this stdlib-only: the loader must start before app.config is importable.
    raw = os.environ.get("BIDAR_DATA_DIR", "").strip()
    if raw:
        base = Path(raw).expanduser()
    elif os.name == "nt":
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local) / "Bidar"
    else:
        base = Path.home() / ".local" / "share" / "bidar"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _logs_dir() -> Path:
    logs = _data_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    return logs


def _setup_session_log(mode: str) -> Path:
    global _SESSION_LOG_STREAM
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = _logs_dir() / f"session-{mode}-{stamp}-{os.getpid()}.log"
    stream = path.open("a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = stream
    sys.stderr = stream
    try:
        os.dup2(stream.fileno(), 1)
        os.dup2(stream.fileno(), 2)
    except (AttributeError, OSError):
        pass
    _SESSION_LOG_STREAM = stream
    stream.write(
        f"{time.strftime('%Y-%m-%d %H:%M:%S')} INFO desktop session started "
        f"mode={mode} pid={os.getpid()} log={path}\n"
    )
    stream.flush()
    return path


def _port() -> int:
    raw = (os.environ.get("BIDAR_PORT") or "").strip()
    try:
        value = int(raw) if raw else DEFAULT_PORT
    except ValueError:
        value = DEFAULT_PORT
    return value if 1024 <= value <= 65535 else DEFAULT_PORT


def _port_is_free(port: int) -> bool:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


_LOADER_HTML = """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>بیدار</title>
<style>
  :root { color-scheme: light; }
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body {
    display: flex; align-items: center; justify-content: center;
    min-height: 100%; padding: 24px;
    background: radial-gradient(circle at top, #eef2ff 0, #f6f7f9 52%);
    color: #1a294d;
    font-family: "Vazirmatn", "Segoe UI", Tahoma, sans-serif;
  }
  .card {
    width: min(430px, 100%); padding: 38px 32px 30px;
    background: #fff; border: 1px solid #e5eaf3; border-radius: 24px;
    box-shadow: 0 22px 55px rgba(26, 41, 77, .12);
    text-align: center;
  }
  .logo { width: 76px; height: 76px; margin: 0 auto 18px; }
  h1 { margin: 0 0 8px; font-size: 28px; font-weight: 800; letter-spacing: -.02em; }
  .subtitle { margin: 0; color: #4b5b7a; font-size: 15px; line-height: 1.9; }
  .spinner {
    width: 42px; height: 42px; margin: 26px auto 18px;
    border: 4px solid #dbe4f5; border-top-color: #1d4ed8; border-radius: 50%;
    animation: spin .85s linear infinite;
  }
  .bar {
    height: 8px; margin: 0 auto 18px; overflow: hidden;
    background: #e8eefb; border-radius: 999px;
  }
  .bar-fill {
    width: 42%; height: 100%; border-radius: inherit;
    background: linear-gradient(90deg, #1d4ed8, #60a5fa);
    animation: slide 1.35s ease-in-out infinite;
  }
  .bar.failed .bar-fill { width: 100%; animation: none; background: #dc2626; }
  .status { min-height: 22px; margin: 0; color: #1d4ed8; font-size: 14px; font-weight: 600; }
  .error {
    margin: 16px 0 0; padding: 12px 14px; text-align: right; direction: rtl;
    border: 1px solid #fecaca; border-radius: 12px;
    background: #fef2f2; color: #991b1b;
    font-size: 13px; line-height: 1.9; overflow-wrap: anywhere;
  }
  .error[hidden] { display: none; }
  .foot { margin: 20px 0 0; color: #8492ad; font-size: 12px; }
  @keyframes spin { to { transform: rotate(360deg); } }
  @keyframes slide {
    0% { transform: translateX(150%); }
    100% { transform: translateX(-260%); }
  }
  @media (prefers-reduced-motion: reduce) {
    .spinner, .bar-fill { animation-duration: 2.4s; }
  }
</style>
</head>
<body>
<main class="card" aria-live="polite">
  <div class="logo">
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192" width="76" height="76" focusable="false" aria-hidden="true">
      <path d="M48,11c3.94,1.29,7.65,2.69,11.39,4.5c1.01,.49,2.02,.98,3.06,1.49c1.07,.52,2.14,1.04,3.24,1.57c2.25,1.09,4.5,2.18,6.76,3.27c1.11,.54,2.22,1.08,3.36,1.63c4.41,2.13,8.83,4.21,13.25,6.29c7.79,3.67,15.52,7.44,23.19,11.36c1.64,.83,3.29,1.66,4.94,2.48c9.21,4.73,15.26,10.26,19.7,19.76c2.52,8.26,2.89,17.86-.14,26.02C134.53,93.2,132.7,95.53,129,98c0,.66,0,1.32,0,2c1.61,1.33,1.61,1.33,3.75,2.81c5.37,3.91,8.64,8.06,11.25,14.19c.31,2.73,.48,5.16,.44,7.88c0,.35,0,.35-.01,2.13c-.15,5.68-1.31,9.31-4.43,13.99c-.66,0-1.32,0-2,0c-.26,.6-.52,1.2-.79,1.82c-3.87,6.96-13.44,10.65-20.21,14.18c-1.44,.76-2.89,1.52-4.33,2.29c-3.24,1.7-6.47,3.4-9.71,5.1c-5.52,2.9-11.03,5.82-16.53,8.74c-1.81,.96-3.62,1.92-5.43,2.87c-.71,.43-1.43,.87-2.16,1.31c-2.69,1.01-4.11,.56-6.84-.31c-2.49-1.22-4.9-2.47-7.31-3.81c-1.33-.73-2.66-1.45-3.99-2.18c-.64-.35-1.28-.69-1.93-1.05c-3.21-1.74-6.49-3.35-9.77-4.96c1-3,1-3,3.93-4.69c1.31-.63,2.63-1.26,3.95-1.87c1.46-.71,2.93-1.42,4.4-2.14c.77-.37,1.54-.74,2.34-1.13c3.98-1.96,7.9-4.03,11.82-6.11c.78-.41,1.57-.83,2.38-1.26c4.03-2.12,8.05-4.27,12.06-6.44c.78-.42,1.55-.83,2.35-1.26c1.48-.8,2.96-1.6,4.43-2.41c5-2.69,5-2.69,8.34-2.69c-.34-2.85-.63-4.53-2-7c-1.94-1.44-1.94-1.44-4.37-2.8c-.9-.51-1.8-1.02-2.73-1.55c-.96-.55-1.91-1.09-2.9-1.65c-1.92-1.16-3.85-2.33-5.76-3.51c-.98-.59-1.95-1.19-2.95-1.8c-2-1.22-3.99-2.44-5.99-3.65c-5.06-3.09-10.13-6.13-15.3-9.04c0-.66,0-1.32,0-2c-.55-.1-1.11-.21-1.68-.31c-2.82-.84-5-2.15-7.51-3.69c-.88-.54-1.76-1.07-2.67-1.62C49,95,49,95,48,94c-.1-2.59-.13-5.15-.11-7.73c0-.81,0-1.62,0-2.46c0-2.69,0-5.37,.01-8.06c0-1.86,.01-3.72,.01-5.58c0-4.91,.01-9.81,.02-14.71c.01-5,.02-10,.02-15c.01-9.82,.03-19.64,.05-29.46ZM75,54c0,15,0,30,0,45c5.59-2.79,10.23-6.71,15.13-10.55c1.92-1.49,3.86-2.95,5.8-4.41c1.27-.97,2.55-1.94,3.82-2.91c.61-.46,1.22-.91,1.84-1.37c4.21-3.24,4.21-3.24,5.3-6.08c.02-.28,.02-.28,.11-1.68c-7.35-4.58-14.74-9.08-22.19-13.5c-.74-.45-1.48-.89-2.25-1.35C77.23,54,77.23,54,75,54Z" fill="#1A294D" />
      <path d="M70,120c.66,0,1.32,0,2,0c0,7.67,0,15.33,0,23c-8-2-15.51-5.6-23-9c1.21-3.63,1.91-3.77,5.22-5.45c.85-.43,1.7-.87,2.57-1.32c.45-.22,.45-.22,2.71-1.35c1.76-.9,3.52-1.8,5.28-2.7c.39-.2,.39-.2,2.38-1.2C69,121,69,121,70,120Z" fill="#19274B" />
    </svg>
  </div>
  <h1>بیدار</h1>
  <p class="subtitle">در حال آماده‌سازی فضای کاری شما…</p>
  <div class="spinner" aria-hidden="true"></div>
  <div class="bar" aria-hidden="true"><div class="bar-fill"></div></div>
  <p class="status" id="status">در حال راه‌اندازی برنامه</p>
  <p class="error" id="error" hidden></p>
  <p class="foot">Bidar Desktop</p>
</main>
<script>
(function () {
  var target = "__TARGET__";
  var statusEl = document.getElementById("status");
  var errorEl = document.getElementById("error");
  var barEl = document.querySelector(".bar");
  var started = Date.now();
  var misses = 0;
  var stopped = false;
  var slowNotice = false;

  function stop(message, statusText) {
    if (stopped) return;
    stopped = true;
    statusEl.textContent = statusText || "راه‌اندازی برنامه متوقف شد";
    errorEl.textContent = message || "برنامه راه‌اندازی نشد.";
    errorEl.hidden = false;
    barEl.classList.add("failed");
  }

  function poll() {
    if (stopped) return;
    fetch("/status", { cache: "no-store" })
      .then(function (res) {
        if (!res.ok) throw new Error("status " + res.status);
        return res.json();
      })
      .then(function (data) {
        misses = 0;
        if (data && data.state === "ready") {
          stopped = true;
          statusEl.textContent = "برنامه آماده شد؛ در حال باز کردن…";
          window.location.replace(target + "/");
          return;
        }
        if (data && data.state === "failed") {
          stop(data.error);
          return;
        }
        if (!slowNotice && Date.now() - started > 60000) {
          slowNotice = true;
          statusEl.textContent = "راه‌اندازی کمی طول کشیده است؛ لطفاً صبر کنید…";
        }
        setTimeout(poll, 300);
      })
      .catch(function () {
        misses += 1;
        if (misses >= 15) {
          stop("ارتباط با برنامه قطع شد. لطفاً برنامه را دوباره اجرا کنید.");
          return;
        }
        setTimeout(poll, 300);
      });
  }

  poll();
})();
</script>
</body>
</html>
"""


class _LoaderHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/status":
            self._send_json(
                200,
                {
                    "ok": True,
                    "state": self.server.state,
                    "error": self.server.error,
                },
            )
            return
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        html = _LOADER_HTML.replace("__TARGET__", self.server.target)
        self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, "application/json; charset=utf-8", body)

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


class _LoaderServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, target: str) -> None:
        self.target = target
        self.state = "starting"
        self.error = ""
        super().__init__(("127.0.0.1", 0), _LoaderHandler)

    def handle_error(self, request: object, client_address: object) -> None:
        pass


def _start_loader(target: str) -> _LoaderServer | None:
    try:
        loader = _LoaderServer(target)
    except OSError as exc:
        print(f"loader server failed to start: {exc}", file=sys.stderr)
        return None
    threading.Thread(
        target=loader.serve_forever,
        kwargs={"poll_interval": 0.2},
        daemon=True,
    ).start()
    return loader


def _loader_url(loader: _LoaderServer) -> str:
    host, loader_port = loader.server_address[:2]
    return f"http://{host}:{loader_port}/"


def _browser_disabled() -> bool:
    return os.environ.get("BIDAR_NO_BROWSER", "").strip().lower() in ("1", "true", "yes", "on")


def _open_browser(url: str) -> None:
    if _browser_disabled():
        print(f"browser launch suppressed (BIDAR_NO_BROWSER); open {url}", file=sys.stderr)
        return

    def _open() -> None:
        try:
            if not webbrowser.open(url):
                print(f"could not open a browser; open {url}", file=sys.stderr)
        except Exception as exc:
            print(f"could not open a browser for {url}: {exc}", file=sys.stderr)

    threading.Thread(target=_open, daemon=True).start()


def _mark_loader_ready(server: object, loader: _LoaderServer) -> None:
    while not getattr(server, "started", False):
        if loader.state == "failed":
            return
        time.sleep(0.05)
    if loader.state == "starting":
        loader.state = "ready"


def run_api(port: int) -> int:
    log_path = _setup_session_log("api")
    target = f"http://127.0.0.1:{port}"

    loader = _start_loader(target)
    if loader is not None:
        _open_browser(_loader_url(loader))
    else:
        _open_browser(target + "/")

    def fail(message: str, code: int, browser_message: str | None = None) -> int:
        if loader is not None:
            loader.state = "failed"
            loader.error = browser_message or message
        print(message, file=sys.stderr)
        if loader is not None:
            # Keep the loader reachable long enough for the browser tab to show the error.
            time.sleep(12)
        return code

    try:
        import uvicorn

        from app.config import get_settings
        from app.main import app

        settings = get_settings()
        if not settings.is_desktop:  # pragma: no cover - guarded by _env()
            return fail(
                "refusing to start: EDITION is not desktop",
                2,
                "برنامه برای نسخه دسکتاپ تنظیم نشده است.",
            )

        print(f"بیدار | bidar — {target}/  (data: {settings.data_dir})")
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info", access_log=False)
        server = uvicorn.Server(config)
        # The self-updater flips should_exit to restart into a freshly downloaded build.
        app.state.uvicorn_server = server
        if loader is not None:
            threading.Thread(
                target=_mark_loader_ready,
                args=(server, loader),
                daemon=True,
            ).start()
        server.run()
        return 0
    except KeyboardInterrupt:
        return 130
    except BaseException as exc:
        import traceback

        traceback.print_exc()
        return fail(
            f"startup failed: {exc} (log: {log_path})",
            1,
            f"برنامه راه‌اندازی نشد. لطفاً فایل لاگ را بررسی کنید: {log_path}",
        )


def run_worker() -> int:
    _setup_session_log("worker")
    from app.workers.runner import main as worker_main

    worker_main()
    return 0


def run_supervisor(port: int) -> int:
    _setup_session_log("supervisor")
    import supervisor

    return supervisor.run(
        script=Path(__file__).resolve(),
        data_dir=_data_dir(),
        logs_dir=_logs_dir(),
        api_port=port,
        server=(os.environ.get("BIDAR_EDGE_SERVER") or "").strip(),
        version=(os.environ.get("BIDAR_VERSION") or "").strip(),
    )


def run_edge_sync() -> int:
    _setup_session_log("edge-sync")
    import edge_sync

    return edge_sync.run(
        data_dir=_data_dir(),
        server=(os.environ.get("BIDAR_EDGE_SERVER") or "").strip(),
        version=(os.environ.get("BIDAR_VERSION") or "").strip(),
    )


def main(argv: list[str]) -> int:
    _env()
    mode = (argv[1] if len(argv) > 1 else "api").strip().lower()
    port = _port()
    if mode in ("supervisor", "all", "start"):
        # Already running is the common case, not an error: give them the window that exists.
        if not _port_is_free(port):
            url = f"http://127.0.0.1:{port}/"
            if _browser_disabled():
                print(f"already running: {url}", file=sys.stderr)
            else:
                webbrowser.open(url)
            return 0
        return run_supervisor(port)
    if mode in ("api", "serve", ""):
        # A second launch is a user asking for the app, not an error: show the running one.
        if not _port_is_free(port):
            url = f"http://127.0.0.1:{port}/"
            if _browser_disabled():
                print(f"already running: {url}", file=sys.stderr)
            else:
                webbrowser.open(url)
            return 0
        return run_api(port)
    if mode in ("worker", "workers"):
        return run_worker()
    if mode in ("edge-sync", "sync"):
        return run_edge_sync()
    print(f"unknown mode: {mode} (use api, worker or supervisor)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
