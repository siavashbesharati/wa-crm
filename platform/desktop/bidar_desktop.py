"""Desktop entry point — the one process a customer starts (frozen by bidar.spec).

Responsibilities, in order: set the edition, wait for nothing, serve, and get out of the
user's way. Everything persistent lives in app.config.desktop_data_dir() (%LOCALAPPDATA%\\Bidar
on Windows); the install directory is treated as read-only, which is why no path here is
relative to __file__.

Modes:
  api     (default) FastAPI + the exported Next UI, then open a browser.
  worker  the background loop (campaign sends, follow-ups, AI queue).

Channel connectors are not started here: the WhatsApp connector is Node, and Bale/Divar need
their own frozen entry points. See platform/desktop/README.md for what v1 covers.
"""

from __future__ import annotations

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


def _logs_dir() -> Path:
    try:
        from app.config import desktop_data_dir

        base = desktop_data_dir()
    except Exception:
        raw = os.environ.get("BIDAR_DATA_DIR", "").strip()
        if raw:
            base = Path(raw).expanduser()
        elif os.name == "nt":
            local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
            base = Path(local) / "Bidar"
        else:
            base = Path.home() / ".local" / "share" / "bidar"
    logs = base / "logs"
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


def _wait_then_open(url: str, port: int) -> None:
    for _ in range(120):  # up to ~60s: first run creates the DB and runs migrations
        time.sleep(0.5)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.4)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                break
    else:
        print(f"bidar did not start listening on {url}", file=sys.stderr)
        return
    webbrowser.open(url)


def run_api(port: int) -> int:
    _setup_session_log("api")

    import uvicorn

    from app.config import get_settings
    from app.main import app

    settings = get_settings()
    if not settings.is_desktop:  # pragma: no cover - guarded by _env()
        print("refusing to start: EDITION is not desktop", file=sys.stderr)
        return 2

    url = f"http://127.0.0.1:{port}/"
    threading.Thread(target=_wait_then_open, args=(url, port), daemon=True).start()
    print(f"بیدار | bidar — {url}  (data: {settings.data_dir})")
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info", access_log=False)
    server = uvicorn.Server(config)
    # The self-updater flips should_exit to restart into a freshly downloaded build.
    app.state.uvicorn_server = server
    server.run()
    return 0


def run_worker() -> int:
    _setup_session_log("worker")
    from app.workers.runner import main as worker_main

    worker_main()
    return 0


def main(argv: list[str]) -> int:
    _env()
    mode = (argv[1] if len(argv) > 1 else "api").strip().lower()
    port = _port()
    if mode in ("api", "serve", ""):
        # A second launch is a user asking for the app, not an error: show the running one.
        if not _port_is_free(port):
            webbrowser.open(f"http://127.0.0.1:{port}/")
            return 0
        return run_api(port)
    if mode in ("worker", "workers"):
        return run_worker()
    print(f"unknown mode: {mode} (use api or worker)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
