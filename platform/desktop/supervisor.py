"""Keep the whole Bidar stack running on the customer's own machine.

The desktop edition used to be a single uvicorn process: when it exited, the customer lost the
panel and nobody anywhere found out. Here the API, the worker and the three channel connectors
are children of one supervisor that restarts what crashes, keeps what it knows in a status file,
and phones home every half minute so the hosted panel can say «the laptop is offline» instead of
going silent.

Nothing here talks to WhatsApp, Bale or Divar directly: it only starts the connectors that do,
with the loopback address and the machine-local connector key each of them needs.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib import error as urlerror
from urllib import request as urlrequest

STATUS_FILE = "supervisor-status.json"
CURSOR_FILE = "edge-cursor.txt"
TOKEN_FILE = "edge_token"

DEFAULT_SERVER = "https://bidar-app.ir/api"
TICK_SEC = 2.0
HEARTBEAT_SEC = 30.0
STATUS_SEC = 10.0
# A connector that crash-loops for a reason we cannot fix must not burn the customer's CPU.
BACKOFF_SEC = (5.0, 15.0, 30.0, 60.0)
STABLE_SEC = 300.0
TERM_WAIT_SEC = 8.0
TAIL_CHARS = 300
# The API writes the connector key files, so a connector that boots first just waits for it.
KEY_WAIT_SEC = 5.0
# A part missing from the bundle is re-checked slowly; a self-update may drop it in later.
ABSENT_WAIT_SEC = 60.0


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


def plan(
    *,
    root: Path,
    script: Path,
    python_bin: str,
    data_dir: Path,
    api_port: int,
) -> list[dict]:
    """Every process this machine should be running, in start order.

    The API comes first on purpose: it is what writes the connector key files, and a connector
    started before it would boot with the shipped dev key and be refused from then on.
    """
    api_base = f"http://127.0.0.1:{api_port}/api"
    wa_dir = root / "platform" / "wa-connector"
    bundle = wa_dir / "dist" / "edge-connector.mjs"
    # The payload carries its own node.exe beside bidar.cmd, because a customer machine has no
    # Node and installing one is not on offer. Anywhere else — this server, a developer's box —
    # fall back to PATH, and with neither the wa child stays "absent" while everything else runs:
    # a missing WhatsApp must not take the panel down with it.
    bundled = root / "node.exe"
    node_bin = str(bundled) if bundled.is_file() else (shutil.which("node") or "")
    return [
        {
            "name": "api",
            "argv": [python_bin, str(script), "api"],
            "env": {},
            "key_file": "",
            "key_env": "",
        },
        {
            "name": "worker",
            "argv": [python_bin, str(script), "worker"],
            "env": {},
            "key_file": "",
            "key_env": "",
        },
        {
            # Needs the hosted server and the local database, nothing else: it keeps mirroring
            # even while a connector is down, and a connector crash cannot stall the outbox.
            "name": "edge-sync",
            "argv": [python_bin, str(script), "edge-sync"],
            "env": {},
            "key_file": "",
            "key_env": "",
        },
        {
            "name": "wa",
            "argv": [node_bin, str(bundle)] if node_bin and bundle.is_file() else [],
            "env": {"WA_API_BASE_URL": api_base, "WA_CONNECTOR_PORT": "8090"},
            "key_file": "wa_connector_key",
            "key_env": "WA_CONNECTOR_KEY",
        },
        {
            "name": "bale",
            "argv": [python_bin, str(root / "platform" / "bale-connector" / "main.py")],
            "env": {"CRM_API_BASE": api_base, "BALE_CONNECTOR_PORT": "8092"},
            "key_file": "bale_connector_key",
            "key_env": "BALE_CONNECTOR_KEY",
        },
        {
            "name": "divar",
            "argv": [python_bin, str(root / "platform" / "divar-connector" / "main.py")],
            "env": {"CRM_API_BASE": api_base, "DIVAR_CONNECTOR_PORT": "8091"},
            "key_file": "divar_connector_key",
            "key_env": "DIVAR_CONNECTOR_KEY",
        },
    ]


class Runner:
    """Starts the children, restarts what dies, and writes down what happened."""

    def __init__(
        self,
        specs: list[dict],
        *,
        root: Path,
        data_dir: Path,
        logs_dir: Path,
        server: str = "",
        version: str = "",
        stamp: str = "",
    ) -> None:
        self.specs = specs
        self.root = root
        self.data_dir = data_dir
        self.logs_dir = logs_dir
        self.server = (server or DEFAULT_SERVER).rstrip("/")
        self.version = version
        self.stamp = stamp or time.strftime("%Y%m%d-%H%M%S")
        self.started_at = _stamp()
        self.stop = threading.Event()
        self.children: dict[str, subprocess.Popen | None] = {}
        self.state: dict[str, dict] = {}
        self.edge: dict = {"registered": False, "online": False, "last_ok": "", "last_error": ""}
        self._written = 0.0
        for spec in specs:
            self.children[spec["name"]] = None
            self.state[spec["name"]] = {
                "state": "pending",
                "pid": None,
                "restarts": 0,
                "started_at": "",
                "last_exit": None,
                "detail": "",
                "next_start": 0.0,
                "backoff": 0,
                "_born": 0.0,
            }

    # ---------------------------------------------------------------- helpers
    def log_path(self, name: str) -> Path:
        return self.logs_dir / f"service-{name}-{self.stamp}.log"

    def _read(self, filename: str) -> str:
        try:
            return (self.data_dir / filename).read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _tail(self, path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")[-TAIL_CHARS:].strip()
        except OSError:
            return ""

    def _backlog(self) -> int:
        """Rows the local API captured that the sync client has not had confirmed yet."""
        db = self.data_dir / "bidar.db"
        if not db.is_file():
            return 0
        cursor = self._read(CURSOR_FILE)
        try:
            con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
            try:
                row = con.execute(
                    "select count(*) from messages where created_at >= ?", (cursor,)
                ).fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            return 0
        return int(row[0] or 0) if row else 0

    def _delay(self, name: str) -> float:
        return BACKOFF_SEC[min(self.state[name]["backoff"], len(BACKOFF_SEC) - 1)]

    # ---------------------------------------------------------------- lifecycle
    def _spawn(self, spec: dict) -> None:
        name = spec["name"]
        state = self.state[name]
        if not spec["argv"]:
            # No bundle, no node: keep looking, a self-update may drop one in later.
            state.update(state="absent", detail="این بخش در بستهٔ نصب نیست",
                         next_start=time.monotonic() + ABSENT_WAIT_SEC)
            return
        env = dict(os.environ)
        env.update(spec.get("env") or {})
        key_file = spec.get("key_file") or ""
        if key_file:
            held = self._read(key_file)
            if not held:
                state.update(state="waiting", next_start=time.monotonic() + KEY_WAIT_SEC)
                return
            env[spec["key_env"]] = held
        path = self.log_path(name)
        try:
            handle = path.open("a", encoding="utf-8", errors="replace")
        except OSError as exc:
            state.update(state="error", detail=f"log: {type(exc).__name__}",
                         next_start=time.monotonic() + self._delay(name))
            return
        try:
            proc = subprocess.Popen(  # noqa: S603 — argv is built above from our own paths
                spec["argv"],
                cwd=str(self.root),
                env=env,
                stdout=handle,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        except OSError as exc:
            state.update(state="error", detail=f"{type(exc).__name__}: {exc}",
                         next_start=time.monotonic() + self._delay(name))
            return
        finally:
            handle.close()
        state.update(state="online", pid=proc.pid, started_at=_stamp(), detail="",
                     next_start=0.0, _born=time.monotonic())
        self.children[name] = proc

    def _reap(self, spec: dict) -> None:
        name = spec["name"]
        proc = self.children.get(name)
        state = self.state[name]
        code = proc.poll()
        if code is None:
            born = state.get("_born") or 0.0
            if born and time.monotonic() - born > STABLE_SEC:
                # It has been up long enough that the next failure starts the backoff over.
                state["backoff"] = 0
                state["_born"] = 0.0
            return
        self.children[name] = None
        state["pid"] = None
        state["last_exit"] = code
        state["detail"] = self._tail(self.log_path(name))
        state["restarts"] += 1
        state["state"] = "backoff"
        state["next_start"] = time.monotonic() + self._delay(name)
        state["backoff"] += 1

    def tick(self) -> None:
        now = time.monotonic()
        for spec in self.specs:
            name = spec["name"]
            if self.children.get(name) is not None:
                self._reap(spec)
            elif now >= self.state[name]["next_start"]:
                self._spawn(spec)

    def shutdown(self) -> None:
        self.stop.set()
        for spec in self.specs:
            proc = self.children.get(spec["name"])
            if proc is not None and proc.poll() is None:
                proc.terminate()
        deadline = time.monotonic() + TERM_WAIT_SEC
        while time.monotonic() < deadline:
            if all(p is None or p.poll() is not None for p in self.children.values()):
                break
            time.sleep(0.2)
        for proc in self.children.values():
            if proc is not None and proc.poll() is None:
                proc.kill()
        for spec in self.specs:
            proc = self.children.get(spec["name"])
            if proc is not None:
                # Reaping only happens while the loop runs; say plainly that we ended this one.
                self.state[spec["name"]].update(state="stopped", pid=None, last_exit=proc.poll())
        self.write_status(force=True)

    # ---------------------------------------------------------------- reporting
    def snapshot(self) -> dict:
        services = {}
        for spec in self.specs:
            state = self.state[spec["name"]]
            services[spec["name"]] = {
                "state": state["state"],
                "pid": state["pid"],
                "restarts": int(state["restarts"]),
                "last_exit": state["last_exit"],
                "detail": (state["detail"] or "")[-TAIL_CHARS:],
            }
        return {
            "started_at": self.started_at,
            "now": _stamp(),
            "services": services,
            "backlog": self._backlog(),
            "edge": dict(self.edge),
        }

    def write_status(self, *, force: bool = False) -> None:
        if not force and time.monotonic() - self._written < STATUS_SEC:
            return
        path = self.data_dir / STATUS_FILE
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self.snapshot(), ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
            self._written = time.monotonic()
        except OSError:
            pass

    def _worst_error(self) -> str:
        for name, state in self.state.items():
            if state["state"] in ("error", "backoff") and state["detail"]:
                return f"{name}: {state['detail']}"
        return str(self.edge.get("last_error") or "")

    def heartbeat(self) -> bool:
        """Phone home. False when this machine is not enrolled — which is normal, not an error."""
        token = self._read(TOKEN_FILE)
        self.edge["registered"] = bool(token)
        if not token:
            return False
        snap = self.snapshot()
        payload = json.dumps(
            {
                "services": {n: s["state"] for n, s in snap["services"].items()},
                "backlog": snap["backlog"],
                "app_version": self.version,
                "last_error": self._worst_error(),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urlrequest.Request(
            f"{self.server}/edge/heartbeat",
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
        )
        try:
            with urlrequest.urlopen(req, timeout=10) as resp:  # noqa: S310 — our own server
                resp.read()
        except (urlerror.URLError, OSError, ValueError) as exc:
            # A laptop with no internet is the normal state of a laptop; do not alarm anyone.
            self.edge.update(online=False, last_error=type(exc).__name__)
            return False
        self.edge.update(online=True, last_ok=_stamp(), last_error="")
        return True

    def heartbeat_loop(self) -> None:
        # First beat after ten seconds, so the panel learns a machine is back without the
        # half-minute it would otherwise take — but not before the API made its key files.
        if self.stop.wait(10.0):
            return
        while not self.stop.is_set():
            self.heartbeat()
            if self.stop.wait(HEARTBEAT_SEC):
                break


def resolve_root(script: Path) -> Path:
    """The folder that holds platform/ — the payload root, or the exe's own directory.

    The payload lays this file out as <root>/platform/desktop/bidar_desktop.py, so parents[2] is
    the answer there. A frozen exe is not: its API and UI sit inside the archive and the connectors
    never do, so the only place they can be is beside the .exe the customer double-clicked.
    """
    beside_script = script.parents[2]
    if (beside_script / "platform" / "desktop").is_dir():
        return beside_script
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return beside_script


def run(
    *,
    script: Path,
    data_dir: Path,
    logs_dir: Path,
    api_port: int,
    server: str = "",
    version: str = "",
) -> int:
    script = Path(script).resolve()
    root = resolve_root(script)
    specs = plan(root=root, script=script, python_bin=sys.executable, data_dir=data_dir, api_port=api_port)
    runner = Runner(
        specs, root=root, data_dir=data_dir, logs_dir=logs_dir, server=server, version=version
    )
    thread = threading.Thread(target=runner.heartbeat_loop, name="bidar-edge-heartbeat", daemon=True)
    thread.start()

    def _stop(_signum, _frame) -> None:
        runner.stop.set()

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except ValueError:
                pass

    print(
        f"bidar supervisor: {len(specs)} services, panel on http://127.0.0.1:{api_port}/",
        flush=True,
    )
    while not runner.stop.is_set():
        runner.tick()
        runner.write_status()
        runner.stop.wait(TICK_SEC)
    runner.shutdown()
    return 0
