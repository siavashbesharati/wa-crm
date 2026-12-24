"""Desktop revalidation: one daemon thread that keeps asking the router about this number.

The allowlist lives on the server (`app/services/entitlements.py`), so the exe cannot decide
entitlements on its own. Every ENTITLEMENT_CHECK_SECONDS the thread hands its bearer token to
`/router/session/check` and caches the answer in the local database; the banner and the AI gate
then read that one row instead of each making their own round trip.

The three outcomes are deliberately different. The router said no → the cache flips to invalid,
AI stops, the banner says why. The router did not answer → the last answer stands, because a
laptop on a train is not a revoked customer. The token is dead → signed_out, which is the login
screen's problem rather than a ban.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import desktop_data_dir, get_settings
from app.models import Organization, PlatformSetting
from app.plans import plan_exists

logger = logging.getLogger("entitlement_keeper")

SETTING_KEY = "desktop_entitlement"

# Local-only reasons; the four the router answers live in app.services.entitlements.
REASON_SIGNED_OUT = "signed_out"
REASON_NOT_CHECKED = "not_checked"

# Cached refusals that stop AI without asking the router again.
_BANNED = ("unknown_number", "revoked", "expired")

# Two ticks closer than this are one tick — a customer mashing the banner button would otherwise
# send one hosted request per click.
_FLOOR_SEC = 60

_STOP = threading.Event()
_THREAD: threading.Thread | None = None


def install_id() -> str:
    """Stable id for this machine, kept beside the database so a re-login is the same device."""
    path = desktop_data_dir() / "install_id"
    try:
        held = path.read_text(encoding="utf-8").strip()
        if held:
            return held[:64]
    except OSError:
        pass
    fresh = uuid.uuid4().hex
    try:
        path.write_text(fresh, encoding="utf-8")
    except OSError:
        logger.warning("install id could not be saved; this run reports a temporary one")
    return fresh


def _empty() -> dict[str, Any]:
    return {
        "checked": False,
        "valid": False,
        "reason": REASON_NOT_CHECKED,
        "detail": "",
        "phone": "",
        "plan": "",
        "perpetual": True,
        "expires_at": None,
        "install_id": "",
        "checked_at": 0,
        "unreachable_since": 0,
        "last_error": "",
        "software": False,
        "membership_active": False,
        "membership_status": "none",
        "membership_started_at": None,
        "membership_period_start": None,
        "membership_period_end": None,
        "membership_days_remaining": 0,
        "ai_quota_limit": 0,
        "ai_quota_used": 0,
        "ai_quota_remaining": 0,
        "vpn": False,
        "support": False,
        "updates": False,
        "courses": False,
        "byok": True,
    }


def _flagged(value: dict[str, Any]) -> dict[str, Any]:
    """`checked` is derived, never stored: one answer cannot be fresher than its own timestamp."""
    out = {**_empty(), **value}
    out["checked"] = int(out.get("checked_at") or 0) > 0
    return out


def state(db: Session | None = None) -> dict[str, Any]:
    """What this machine last heard from the router, or an honest "never asked"."""
    own = db is None
    if own:
        from app.database import SessionLocal

        db = SessionLocal()
    try:
        row = db.get(PlatformSetting, SETTING_KEY)
        value = row.value if row is not None and isinstance(row.value, dict) else None
    finally:
        if own:
            db.close()
    return _flagged(value or {})


def _save(db: Session, value: dict[str, Any]) -> dict[str, Any]:
    row = db.get(PlatformSetting, SETTING_KEY)
    stored = {k: v for k, v in value.items() if k != "checked"}
    if row is None:
        row = PlatformSetting(key=SETTING_KEY, value=stored)
    else:
        row.value = stored
    db.add(row)
    db.commit()
    return _flagged(stored)


def apply_plan(db: Session, plan: str) -> str:
    """Adopt the software product name reported by the router (membership is stored separately)."""
    wanted = (plan or "").strip()
    if not wanted or not plan_exists(wanted, db=db):
        return ""
    from app.plans import SOFTWARE_PRODUCT

    if wanted == "membership_monthly":
        wanted = SOFTWARE_PRODUCT
    org = db.query(Organization).order_by(Organization.created_at.asc()).first()
    if org is None or org.plan == wanted:
        return ""
    logger.info("local plan %s -> %s", org.plan, wanted)
    org.plan = wanted
    db.add(org)
    db.commit()
    return wanted


def _mark_unreachable(db: Session, held: dict[str, Any], detail: str) -> dict[str, Any]:
    now = int(time.time())
    value = {
        **held,
        "unreachable_since": int(held.get("unreachable_since") or 0) or now,
        "last_error": (detail or "")[:200],
    }
    logger.warning("router unreachable for entitlement check: %s", detail[:120])
    return _save(db, value)


def _accept(db: Session, out: dict[str, Any], held: dict[str, Any]) -> dict[str, Any]:
    mem = out.get("membership") if isinstance(out.get("membership"), dict) else {}
    ent = out.get("entitlements") if isinstance(out.get("entitlements"), dict) else {}
    value = {
        "valid": bool(out.get("valid")),
        "reason": str(out.get("reason") or ""),
        "detail": str(out.get("detail") or ""),
        "phone": str(out.get("phone") or held.get("phone") or ""),
        "plan": str(out.get("plan") or ""),
        "perpetual": True,
        "expires_at": None,
        "install_id": str(out.get("install_id") or ""),
        "checked_at": int(time.time()),
        "unreachable_since": 0,
        "last_error": "",
        "software": bool(out.get("software", out.get("valid"))),
        "membership_active": bool(out.get("membership_active", mem.get("active"))),
        "membership_status": str(out.get("membership_status") or mem.get("status") or "none"),
        "membership_started_at": out.get("membership_started_at", mem.get("started_at")),
        "membership_period_start": out.get("membership_period_start", mem.get("period_start")),
        "membership_period_end": out.get("membership_period_end", mem.get("period_end")),
        "membership_days_remaining": int(out.get("membership_days_remaining", mem.get("days_remaining")) or 0),
        "ai_quota_limit": int(out.get("ai_quota_limit", mem.get("quota_limit")) or 0),
        "ai_quota_used": int(out.get("ai_quota_used", mem.get("quota_used")) or 0),
        "ai_quota_remaining": int(out.get("ai_quota_remaining", mem.get("quota_remaining")) or 0),
        "vpn": bool(out.get("vpn", ent.get("vpn"))),
        "support": bool(out.get("support", ent.get("support"))),
        "updates": bool(out.get("updates", ent.get("updates"))),
        "courses": bool(out.get("courses", ent.get("courses"))),
        "byok": True,
    }
    logger.info("entitlement answer: %s (%s)", "allowed" if value["valid"] else "refused", value["reason"])
    apply_plan(db, value["plan"])
    return _save(db, value)


def tick(*, db: Session | None = None, force: bool = False) -> dict[str, Any]:
    """Ask the router once and cache what it said. Never raises: the caller is a background thread."""
    from app.services import router_client

    own = db is None
    if own:
        from app.database import SessionLocal

        db = SessionLocal()
    try:
        held = state(db)
        checked_at = int(held.get("checked_at") or 0)
        if not force and checked_at and time.time() - checked_at < _FLOOR_SEC:
            return held

        session = router_client.current_router_session(db)
        token = str((session or {}).get("token") or "")
        if not token:
            # Nothing to ask about: the customer has not logged in on this machine yet.
            return _save(db, {**held, "checked_at": 0, "reason": REASON_SIGNED_OUT, "valid": False})

        try:
            out = router_client.session_check(token=token, install_id=install_id())
        except HTTPException as exc:
            if exc.status_code == 401:
                return _save(
                    db,
                    {
                        **held,
                        "valid": False,
                        "reason": REASON_SIGNED_OUT,
                        "detail": str(exc.detail)[:200],
                        "checked_at": int(time.time()),
                        "unreachable_since": 0,
                        "last_error": "",
                    },
                )
            return _mark_unreachable(db, held, str(exc.detail))
        if not isinstance(out, dict) or "valid" not in out:
            return _mark_unreachable(db, held, "پاسخ نامعتبر از روتر بیدار")
        return _accept(db, out, held)
    finally:
        if own:
            db.close()


def kick() -> None:
    """Re-check right now, on its own thread — login must not wait for a round trip."""
    threading.Thread(target=_safe_tick, name="bidar-entitlement-once", daemon=True).start()


def _safe_tick() -> dict[str, Any]:
    try:
        return tick()
    except Exception:  # noqa: BLE001 - a failed check is never a reason for the thread to die
        logger.exception("entitlement recheck failed")
        return {}


def run(stop: threading.Event, interval: int) -> None:
    logger.info("entitlement recheck started, every %ss", interval)
    _safe_tick()
    while not stop.wait(interval):
        _safe_tick()
    logger.info("entitlement recheck stopped")


def start() -> None:
    global _THREAD
    if not get_settings().is_desktop:
        # The hosted edition IS the allowlist's home; a thread here would only write rows
        # describing a router session that never exists.
        return
    if _THREAD is not None and _THREAD.is_alive():
        return
    interval = int(get_settings().entitlement_check_seconds or 0)
    if interval <= 0:
        logger.info("entitlement recheck disabled by config")
        return
    _STOP.clear()
    _THREAD = threading.Thread(
        target=run, args=(_STOP, max(60, interval)), name="bidar-entitlement", daemon=True
    )
    _THREAD.start()


def stop(timeout: float = 2.0) -> None:
    _STOP.set()
    if _THREAD is not None:
        _THREAD.join(timeout=timeout)


def guard_local(db: Session | None = None) -> None:
    """Refuse AI on a cached "no" instead of paying a round trip to be told the same thing.

    Only the router's own refusals count here. "never checked" and "router unreachable" leave the
    request to the server, which is the authority and answers 403 itself if the number is gone.
    """
    held = state(db)
    if held.get("reason") in _BANNED:
        raise HTTPException(
            status_code=403, detail=held.get("detail") or "این شماره در فهرست مجاز نیست"
        )
