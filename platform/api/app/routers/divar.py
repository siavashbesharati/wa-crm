"""Divar reads the panel needs around the ad rows: wallet balances, cities, categories.

`divar_ads` owns the ads themselves. This owns everything *about* the account (a balance per number, which
matters the moment an operator has several) and everything about Divar's own vocabulary. The catalog reads
carry no session: Divar answers them to anyone, so they are proxied and cached here instead of being
relayed through a connector that happens to hold a login.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any

import requests
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, require_roles
from app.models import (
    ChannelAccount,
    ChannelType,
    ConnectorSession,
    DivarAd,
    DivarAdStatus,
    MemberRole,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/divar", tags=["divar"])

DIVAR_API = "https://api.divar.ir"
# Divar serves these two lists to a plain browser; sending a browser-ish UA keeps the answer identical.
_HEADERS = {"user-agent": "Mozilla/5.0", "accept": "application/json", "x-api-version": "8129"}
_CACHE: dict[str, tuple[float, Any]] = {}


def _cached(path: str, ttl: float) -> Any:
    """Fetch a public Divar read, and keep answering from the last good copy when it fails.

    A catalog list changes maybe once a year. Serving the stale copy after a timeout beats telling an
    operator there are no cities, which is what an error page would look like from here.
    """
    now = time.time()
    hit = _CACHE.get(path)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        r = requests.get(f"{DIVAR_API}{path}", headers=_HEADERS, timeout=25)
        r.raise_for_status()
        data = r.json()
    except Exception as exc:  # noqa: BLE001
        log.warning("divar catalog %s: %s", path, exc)
        return hit[1] if hit else None
    _CACHE[path] = (now, data)
    return data


@router.get("/wallet")
def wallet(
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """One row per Divar number: what it holds, when we last looked, and what it still owes."""
    rows = (
        db.query(ChannelAccount)
        .filter(
            ChannelAccount.org_id == auth.org.id,
            ChannelAccount.channel == ChannelType.divar,
        )
        .order_by(ChannelAccount.created_at.asc())
        .all()
    )
    cutoff = datetime.utcnow() - timedelta(seconds=90)
    live = {
        s.account_id
        for s in db.query(ConnectorSession).filter(
            ConnectorSession.org_id == auth.org.id,
            ConnectorSession.last_seen_at >= cutoff,
            ConnectorSession.status == "online",
        ).all()
    }
    out = []
    for acc in rows:
        owed = (
            db.query(DivarAd)
            .filter(DivarAd.account_id == acc.id, DivarAd.status == DivarAdStatus.awaiting_payment)
            .all()
        )
        live_ads = (
            db.query(DivarAd)
            .filter(DivarAd.account_id == acc.id, DivarAd.status == DivarAdStatus.published)
            .count()
        )
        out.append(
            {
                "account_id": acc.id,
                "label": acc.label or "",
                "phone": acc.external_id or "",
                "hosting": acc.hosting or "server",
                "pairing_state": acc.pairing_state or "disconnected",
                "online": acc.id in live,
                "wallet_toman": int(acc.wallet_toman or 0),
                "wallet_checked_at": acc.wallet_checked_at,
                "ads_live": live_ads,
                "ads_awaiting_payment": len(owed),
                "owed_toman": sum(int(a.tariff_amount or 0) for a in owed),
            }
        )
    return out


@router.get("/catalog/cities")
def catalog_cities(
    q: str = "",
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
):
    """Every city Divar sells ads in, with the point its map widget needs.

    1 177 rows of names plus coordinates; the picker filters them client-side, which is why `q` is optional
    rather than required. A city with no districts (بانه among them) still needs a point, so the centroid is
    served even where the district list comes back empty.
    """
    data = _cached("/v8/places/cities", 86400)
    if not isinstance(data, dict):
        raise HTTPException(status_code=502, detail="فهرست شهرها از دیوار نرسید")
    needle = (q or "").strip()
    out = []
    for c in data.get("cities") or []:
        name = str(c.get("name") or "")
        if needle and needle not in name:
            continue
        point = c.get("default_location") or c.get("centroid") or {}
        out.append(
            {
                "id": int(c.get("id") or 0),
                "name": name,
                "slug": str(c.get("slug") or ""),
                "parent": int(c.get("parent") or 0),
                "latitude": float(point.get("latitude") or 0),
                "longitude": float(point.get("longitude") or 0),
            }
        )
    return out


@router.get("/catalog/districts")
def catalog_districts(
    city_id: int,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
):
    """Districts of one city. Empty is a real answer for the small ones, not a failure."""
    data = _cached(f"/v8/places/cities/{int(city_id)}/districts", 86400)
    if not isinstance(data, dict):
        raise HTTPException(status_code=502, detail="فهرست محله‌ها از دیوار نرسید")
    out = []
    for d in data.get("districts") or []:
        point = d.get("centroid") or {}
        out.append(
            {
                "id": int(d.get("id") or 0),
                "name": str(d.get("name") or ""),
                "latitude": float(point.get("latitude") or 0),
                "longitude": float(point.get("longitude") or 0),
            }
        )
    return out


@router.get("/catalog/categories")
def catalog_categories(
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
):
    """Leaf categories only, with the Persian breadcrumb the operator actually reads.

    `Category` on the submit form takes a leaf slug; a branch slug renders a page that cannot advance. So
    the tree is flattened here and each row carries the path («خدمات › رایانه و موبایل › …») next to it.
    """
    data = _cached("/v8/postlist/w/categories", 86400)
    if not isinstance(data, dict):
        raise HTTPException(status_code=502, detail="فهرست دسته‌ها از دیوار نرسید")
    out: list[dict[str, Any]] = []

    def walk(node: dict[str, Any], trail: list[str]) -> None:
        name = str(node.get("name") or node.get("second_name") or "").strip()
        slug = str(node.get("slug") or "").strip()
        here = trail + [name] if name else trail
        kids = [c for c in (node.get("children") or []) if isinstance(c, dict)]
        if slug and slug != "ROOT" and not kids:
            out.append({"slug": slug, "name": name, "path": " › ".join(here)})
        for kid in kids:
            walk(kid, here)

    walk(data.get("category") or {}, [])
    return out
