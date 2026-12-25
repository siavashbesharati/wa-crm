"""Provider control plane over MCP — what the key can spend, and what it spent.

`GET /v1/wallet/summary` under-reports: it shows the unheld wallet and ignores gift credit, so the
panel said "0 تومان" while the account could actually spend. The gateway's MCP tools answer the
same questions in one call and are not metered at all (`tools/call` never appears in /v1/usage),
so summaries come from here and the paged `/v1/usage` rows stay in `provider_usage` for
per-request detail.

`chat` is exposed by the same server and IS billed; nothing in Bidar calls it — the chat path
already talks to /v1/chat/completions directly.
"""

from __future__ import annotations

import json
import logging

import httpx

logger = logging.getLogger("provider_mcp")

TIMEOUT_SECONDS = 20.0


def _endpoint(base_url: str) -> str:
    from app.services.openai_compat import validate_base_url

    root = validate_base_url((base_url or "").strip().rstrip("/"), resolve_dns=True)
    return f"{root}/mcp"


def call_tool(
    api_key: str,
    base_url: str,
    name: str,
    arguments: dict | None = None,
    *,
    timeout: float = TIMEOUT_SECONDS,
) -> dict:
    """One `tools/call`. Returns the tool's structured payload, or `{"error": …}`."""
    key = (api_key or "").strip()
    if not key:
        return {"error": "کلید ارائه‌دهنده تنظیم نشده است"}
    try:
        url = _endpoint(base_url)
    except Exception as exc:  # noqa: BLE001 — validate_base_url raises HTTPException
        return {"error": str(getattr(exc, "detail", "") or "Base URL نامعتبر است")}

    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    }
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            res = client.post(
                url,
                json=body,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Accept": "application/json, text/event-stream",
                },
            )
    except httpx.HTTPError as exc:
        logger.warning("mcp.network_error tool=%s type=%s", name, type(exc).__name__)
        return {"error": "ارتباط با سرویس MCP برقرار نشد"}

    if res.status_code >= 400:
        logger.warning("mcp.http_error tool=%s status=%s", name, res.status_code)
        return {"error": f"سرویس MCP خطای {res.status_code} داد"}
    try:
        payload = res.json()
    except ValueError:
        return {"error": "پاسخ نامعتبر از سرویس MCP"}

    if payload.get("error"):
        return {"error": str((payload["error"] or {}).get("message") or "خطای MCP")}

    result = payload.get("result") or {}
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        if result.get("isError"):
            return {"error": str(structured.get("message") or "ابزار MCP خطا داد"), **structured}
        return structured

    text = ""
    for part in result.get("content") or []:
        if part.get("type") == "text":
            text = str(part.get("text") or "")
            break
    if result.get("isError"):
        return {"error": text or "ابزار MCP خطا داد"}
    try:
        parsed = json.loads(text)
    except ValueError:
        return {"text": text}
    return parsed if isinstance(parsed, dict) else {"text": text}


def account_summary(api_key: str, base_url: str, *, days: int = 7) -> dict:
    """Balance plus a Tehran-day usage roll-up, in two unmetered calls."""
    balance = call_tool(api_key, base_url, "get_balance")
    usage = call_tool(api_key, base_url, "get_usage", {"days": max(1, min(90, int(days)))})
    errors = [x.get("error") for x in (balance, usage) if x.get("error")]
    return {"ok": not errors, "balance": balance, "usage": usage, "error": " · ".join(errors)}
