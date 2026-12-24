"""AI usage ledger. Server AI is platform-billed inside monthly membership quota; BYOK is customer-billed."""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import AiUsageEvent

logger = logging.getLogger("ai_usage")


def record(
    *,
    org_id: str | None,
    user_id: str | None = None,
    phone: str | None = None,
    membership_id: str | None = None,
    trial_id: str | None = None,
    quota_exempt: bool = False,
    mode: str,
    billing_scope: str,
    source: str,
    provider: str,
    model: str,
    duration_ms: int,
    success: bool = True,
) -> None:
    """Best-effort insert on a fresh session so metering never breaks an AI call."""
    from app.database import SessionLocal

    try:
        db = SessionLocal()
        try:
            resolved_membership = membership_id
            resolved_trial = trial_id
            resolved_phone = (phone or "").strip()
            if (
                mode == "server"
                and billing_scope == "platform"
                and not resolved_membership
                and not resolved_trial
                and not quota_exempt
            ):
                try:
                    from app.services.membership_billing import resolve_customer
                    from app.services import trial

                    stored, _lic, membership = resolve_customer(
                        db, phone=resolved_phone or None, org_id=org_id
                    )
                    resolved_phone = stored or resolved_phone
                    resolved_membership = membership.id if membership else None
                    if not resolved_membership:
                        active_trial = trial.active_trial(
                            db,
                            phone=resolved_phone or None,
                            user_id=user_id,
                            org_id=org_id,
                        )
                        if active_trial:
                            resolved_trial = active_trial.id
                            resolved_phone = active_trial.phone or resolved_phone
                except Exception:  # noqa: BLE001
                    resolved_membership = None
                    resolved_trial = None
            db.add(
                AiUsageEvent(
                    org_id=(org_id or None),
                    user_id=(user_id or None),
                    phone=(resolved_phone or "")[:30],
                    membership_id=(resolved_membership or None),
                    trial_id=(resolved_trial or None),
                    mode=(mode or "server")[:20],
                    billing_scope=(billing_scope or "platform")[:20],
                    source=(source or "")[:60],
                    provider=(provider or "")[:60],
                    model=(model or "")[:200],
                    success=bool(success),
                    duration_ms=max(0, int(duration_ms)),
                )
            )
            db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        logger.warning("ai usage event could not be recorded", exc_info=True)


def server_quota_state(
    db: Session,
    *,
    org_id: str | None = None,
    phone: str | None = None,
    user_id: str | None = None,
) -> dict:
    from app.services import membership_billing

    status = membership_billing.web_billing_status(
        db, phone=phone, org_id=org_id, user_id=user_id
    )
    web_ent = status.get("web_entitlements") or {}
    ai = web_ent.get("ai_server") or {}
    trial = status.get("trial") or {}
    tstate = trial.get("trial") or {}
    mem = status.get("membership") or {}
    source = web_ent.get("source") or "none"
    return {
        "active": bool(ai.get("active")),
        "status": "trial" if source == "trial" else (mem.get("status") or "none"),
        "source": source,
        "quota_limit": int(ai.get("quota_limit") or 0),
        "quota_used": int(ai.get("quota_used") or 0),
        "quota_remaining": int(ai.get("quota_remaining") or 0),
        "period_start": ai.get("period_start"),
        "period_end": ai.get("period_end"),
        "days_remaining": int(mem.get("days_remaining") or 0),
        "trial_active": bool(tstate.get("active")),
        "trial_ends_at": tstate.get("ends_at"),
        "trial_remaining_seconds": int(tstate.get("remaining_seconds") or 0),
    }


def enforce_server_quota(
    db: Session,
    org_id: str | None = None,
    *,
    phone: str | None = None,
    user_id: str | None = None,
) -> dict:
    from app.services import membership_billing

    return membership_billing.require_web_server_ai(
        db, org_id=org_id, phone=phone, user_id=user_id
    )


def enforce_byok_allowed(db: Session, org_id: str | None = None) -> None:
    """BYOK is always available, even without active membership."""
    _ = (db, org_id)
    return None


def usage_today(db: Session, org_id: str | None) -> int:
    if not org_id:
        return 0
    start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    return (
        db.query(AiUsageEvent)
        .filter(
            AiUsageEvent.org_id == org_id,
            AiUsageEvent.mode == "server",
            AiUsageEvent.billing_scope == "platform",
            AiUsageEvent.success.is_(True),
            AiUsageEvent.created_at >= start,
        )
        .count()
    )
