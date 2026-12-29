from __future__ import annotations

import os
from pathlib import Path

_API_DIR = Path(__file__).resolve().parents[1] / "api"
_KEY_FILE = _API_DIR / ".local" / "divar_connector_key"


def _load_key() -> str:
    env = (os.environ.get("DIVAR_CONNECTOR_KEY") or "").strip()
    if env:
        return env
    try:
        if _KEY_FILE.is_file():
            return _KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return "dev-divar-connector-key-change-me"


API_BASE = (os.environ.get("CRM_API_BASE") or "http://127.0.0.1:8000/api").rstrip("/")
CONNECTOR_KEY = _load_key()
HEALTH_PORT = int(os.environ.get("DIVAR_CONNECTOR_PORT") or "8091")
POLL_SESSIONS_SEC = float(os.environ.get("DIVAR_POLL_SESSIONS") or "8")
POLL_INBOUND_SEC = float(os.environ.get("DIVAR_POLL_INBOUND") or "6")
POLL_OUTBOUND_SEC = float(os.environ.get("DIVAR_POLL_OUTBOUND") or "3")
POLL_ADS_SEC = float(os.environ.get("DIVAR_POLL_ADS") or "20")
# A wallet read is a page render on Divar, not a chat poll: fifteen minutes, so an operator who tops up
# sees it arrive without us metering their traffic against a rate limit.
POLL_WALLET_SEC = float(os.environ.get("DIVAR_POLL_WALLET") or "900")
FORCE_ACCOUNT_ID = (os.environ.get("DIVAR_FORCE_ACCOUNT_ID") or "").strip()
# How far back one sync walk pages when a cursor is older than the first message page.
MSG_PAGE_LIMIT = int(os.environ.get("DIVAR_MSG_PAGE_LIMIT") or "3")
# On first sync of a conversation, only ingest messages newer than this (seconds).
# Avoids flooding CRM with full history.
FIRST_SYNC_LOOKBACK_SEC = int(os.environ.get("DIVAR_FIRST_SYNC_LOOKBACK") or "3600")
