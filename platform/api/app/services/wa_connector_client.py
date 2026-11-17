"""HTTP calls from API → wa-connector sidecar (presence, groups, …)."""

from __future__ import annotations

from app.config import get_settings


def wa_connector_base_url() -> str:
    base = (get_settings().wa_connector_base_url or "http://127.0.0.1:8090").strip()
    return base.rstrip("/")