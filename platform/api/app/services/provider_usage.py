"""Token and cost accounting pulled from the AI provider's own usage log.

Bidar records which org asked for what, but the money is settled on the provider side against one
platform key, so the authoritative per-call tokens and Toman live in `GET /v1/usage`. This syncs
those rows into `provider_usage_rows` (keyed by request_id) so the super admin can see spend
without leaving the panel, and keeps the last sync result for the page header.
"""

from __future__ import annotations

import logging
from datetime import datetime

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import ProviderUsageRow

logger = logging.getLogger("provider_usage")

PAGE_SIZE = 50
MAX_PAGES = 40


def _parse_ts(value: str) -> datetime | None:
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        # Some gateways answer epoch seconds; a 13-digit stamp is milliseconds.
        seconds = int(raw) / 1000.0 if len(raw) >= 13 else float(raw)
        try:
            return datetime.utcfromtimestamp(seconds)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _endpoint(path: str) -> str:
    raw = str(path or "")
    return raw[:80]


def sync(db: Session, *, api_key: str, base_url: str, org_id: str = "") -> dict:
    """Page through the provider usage log until a page is already stored."""
    key = (api_key or "").strip()
    root = (base_url or "").strip().rstrip("/")
    if not key or not root:
        return {"ok": False, "reason": "not_configured", "inserted": 0, "fetched": 0}

    headers = {"Authorization": f"Bearer {key}"}
    inserted = 0
    fetched = 0
    pages = 0
    try:
        with httpx.Client(timeout=25.0, follow_redirects=False) as client:
            for page in range(MAX_PAGES):
                res = client.get(f"{root}/usage", headers=headers, params={"limit": PAGE_SIZE, "offset": page * PAGE_SIZE})
                pages += 1
                if res.status_code >= 400:
                    return {
                        "ok": False,
                        "reason": "provider_error",
                        "status_code": res.status_code,
                        "inserted": inserted,
                        "fetched": fetched,
                    }
                rows = (res.json() or {}).get("usage") or []
                if not rows:
                    break
                fetched += len(rows)
                fresh = 0
                for row in rows:
                    rid = str(row.get("request_id") or "").strip()
                    if not rid:
                        rid = f"{row.get('created_at')}-{row.get('model')}-{len(rows)}"
                    if db.get(ProviderUsageRow, rid[:80]):
                        continue
                    # Report windows filter on called_at, so an unparsed stamp must not hide the row.
                    called_at = _parse_ts(str(row.get("created_at") or "")) or datetime.utcnow()
                    db.add(
                        ProviderUsageRow(
                            request_id=rid[:80],
                            org_id=org_id,
                            provider=str(row.get("provider") or "")[:60],
                            model=str(row.get("model") or "")[:200],
                            endpoint=_endpoint(row.get("endpoint")),
                            status_code=int(row.get("status_code") or 0),
                            prompt_tokens=int(row.get("prompt_tokens") or 0),
                            completion_tokens=int(row.get("completion_tokens") or 0),
                            total_tokens=int(row.get("total_tokens") or 0),
                            cached_tokens=int(row.get("cached_tokens") or 0),
                            cost_usd=float(row.get("base_cost_usd") or 0.0),
                            cost_toman=float(row.get("cost_toman") or 0.0),
                            called_at=called_at,
                            synced_at=datetime.utcnow(),
                        )
                    )
                    db.commit()
                    inserted += 1
                    fresh += 1
                if fresh == 0:
                    break
    except httpx.HTTPError as exc:
        logger.warning("provider usage sync failed: %s", type(exc).__name__)
        return {"ok": False, "reason": "network", "inserted": inserted, "fetched": fetched}

    return {"ok": True, "inserted": inserted, "fetched": fetched, "pages": pages}


def live_totals(api_key: str, base_url: str) -> dict:
    """Provider-side truth for the wallet, read fresh (free GET, no model call)."""
    key = (api_key or "").strip()
    root = (base_url or "").strip().rstrip("/")
    if not key or not root:
        return {"ok": False, "reason": "not_configured"}
    out: dict = {"ok": True}
    try:
        with httpx.Client(timeout=20.0, follow_redirects=False) as client:
            for name, path in (("usage_summary", "/usage/summary"), ("wallet_summary", "/wallet/summary")):
                res = client.get(f"{root}{path}", headers={"Authorization": f"Bearer {key}"})
                if res.status_code >= 400:
                    out[name] = {"ok": False, "status_code": res.status_code}
                    continue
                out[name] = res.json() or {}
    except httpx.HTTPError as exc:
        return {"ok": False, "reason": "network", "error": type(exc).__name__}
    return out


def _grouped(db: Session, column, days: int) -> list:
    from sqlalchemy import case

    return (
        db.query(
            column,
            func.count(ProviderUsageRow.request_id),
            func.coalesce(func.sum(ProviderUsageRow.cost_toman), 0.0),
            func.coalesce(func.sum(ProviderUsageRow.prompt_tokens), 0),
            func.coalesce(func.sum(ProviderUsageRow.completion_tokens), 0),
            func.coalesce(func.sum(ProviderUsageRow.total_tokens), 0),
            func.coalesce(func.sum(ProviderUsageRow.cached_tokens), 0),
            func.coalesce(func.sum(case((ProviderUsageRow.status_code >= 400, 1), else_=0)), 0),
        )
        .filter(ProviderUsageRow.called_at >= _since(days))
        .group_by(column)
        .order_by(func.coalesce(func.sum(ProviderUsageRow.cost_toman), 0.0).desc())
        .limit(30)
        .all()
    )


def _since(days: int) -> datetime:
    from datetime import timedelta

    return datetime.utcnow() - timedelta(days=max(1, int(days)))


def _group_row(key, calls, cost, prompt, completion, total, cached, failed) -> dict:
    """One grouped line: every token bucket the provider reports, plus wasted calls."""
    return {
        "key": str(key or ""),
        "calls": int(calls or 0),
        "cost_toman": round(float(cost or 0.0), 2),
        "tokens": {
            "prompt": int(prompt or 0),
            "completion": int(completion or 0),
            "total": int(total or 0),
            "cached": int(cached or 0),
        },
        "failed": int(failed or 0),
    }


def report(db: Session, *, days: int = 30) -> dict:
    since = _since(days)
    totals = (
        db.query(
            func.count(ProviderUsageRow.request_id),
            func.coalesce(func.sum(ProviderUsageRow.total_tokens), 0),
            func.coalesce(func.sum(ProviderUsageRow.prompt_tokens), 0),
            func.coalesce(func.sum(ProviderUsageRow.completion_tokens), 0),
            func.coalesce(func.sum(ProviderUsageRow.cached_tokens), 0),
            func.coalesce(func.sum(ProviderUsageRow.cost_toman), 0.0),
            func.coalesce(func.sum(ProviderUsageRow.cost_usd), 0.0),
            func.max(ProviderUsageRow.synced_at),
        )
        .filter(ProviderUsageRow.called_at >= since)
        .one()
    )
    daily = (
        db.query(
            func.date(ProviderUsageRow.called_at),
            func.count(ProviderUsageRow.request_id),
            func.coalesce(func.sum(ProviderUsageRow.total_tokens), 0),
            func.coalesce(func.sum(ProviderUsageRow.cost_toman), 0.0),
        )
        .filter(ProviderUsageRow.called_at >= since)
        .group_by(func.date(ProviderUsageRow.called_at))
        .order_by(func.date(ProviderUsageRow.called_at))
        .all()
    )
    return {
        "window_days": days,
        "calls": int(totals[0] or 0),
        "tokens": {
            "total": int(totals[1] or 0),
            "prompt": int(totals[2] or 0),
            "completion": int(totals[3] or 0),
            "cached": int(totals[4] or 0),
        },
        "cost_toman": round(float(totals[5] or 0.0), 2),
        "cost_usd": round(float(totals[6] or 0.0), 6),
        "last_synced_at": totals[7].isoformat() if totals[7] else "",
        "by_model": [_group_row(k, n, c, pr, co, to, ca, bad) for k, n, c, pr, co, to, ca, bad in _grouped(db, ProviderUsageRow.model, days)],
        "by_endpoint": [_group_row(k, n, c, pr, co, to, ca, bad) for k, n, c, pr, co, to, ca, bad in _grouped(db, ProviderUsageRow.endpoint, days)],
        "by_provider": [_group_row(k, n, c, pr, co, to, ca, bad) for k, n, c, pr, co, to, ca, bad in _grouped(db, ProviderUsageRow.provider, days)],
        "daily": [
            {"day": str(d), "calls": int(n), "tokens": int(t), "cost_toman": round(float(c), 2)}
            for d, n, t, c in daily
        ],
    }
