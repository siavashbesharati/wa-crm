"""Commercial catalog — two products plus an internally purchasable one-payment bundle.

- software_lifetime: one-time purchase, perpetual software licence (no renewal).
- membership_monthly: optional 30-day membership: 3000 Server-AI calls/month, VPN, support,
  courses and software updates while the period is active.
- software_plus_club: hidden checkout product that pays both in one gateway transaction.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

SOFTWARE_PRODUCT = "software_lifetime"
MEMBERSHIP_PRODUCT = "membership_monthly"
BUNDLE_PRODUCT = "software_plus_club"

DEFAULT_PLANS: dict[str, dict[str, Any]] = {
    "starter": {
        "label": "Starter",
        "product_type": "legacy",
        "duration_days": 0,
        "ai_monthly_quota": 0,
        "vpn_included": False,
        "support_included": False,
        "updates_included": False,
        "courses_included": False,
        "max_channel_accounts": 9999,
        "max_seats": 2,
        "ai_suggest": True,
        "ai_auto_send": True,
        "ai_server_daily_limit": 0,
        "ai_byok_enabled": True,
        "trial_enabled": False,
        "trial_hours": 0,
        "trial_ai_quota": 0,
        "message_retention_days": 30,
        "price_irr": 0,
        "price_label": "داخلی",
        "features": [],
        "sort_order": 999,
        "is_active": False,
    },
    SOFTWARE_PRODUCT: {
        "label": "خرید نرم‌افزار بیدار",
        "product_type": "software",
        "duration_days": 0,
        "ai_monthly_quota": 0,
        "vpn_included": False,
        "support_included": False,
        "updates_included": False,
        "courses_included": False,
        "max_channel_accounts": 9999,
        "max_seats": 5,
        "ai_suggest": True,
        "ai_auto_send": True,
        "ai_server_daily_limit": 0,
        "ai_byok_enabled": True,
        "trial_enabled": False,
        "trial_hours": 0,
        "trial_ai_quota": 0,
        "message_retention_days": 365,
        "price_irr": 50_000_000,
        "price_label": "۵٬۰۰۰٬۰۰۰ تومان — یک‌باره",
        "features": [
            "پرداخت یک‌باره",
            "مجوز استفاده مادام‌العمر",
            "استفاده از نرم‌افزار بدون نیاز به تمدید مجوز",
            "استفاده از VPN و API Key شخصی",
        ],
        "sort_order": 10,
        "is_active": True,
    },
    MEMBERSHIP_PRODUCT: {
        "label": "عضویت ماهانه خدمات بیدار",
        "product_type": "membership",
        "duration_days": 30,
        "ai_monthly_quota": 3000,
        "vpn_included": True,
        "support_included": True,
        "updates_included": True,
        "courses_included": True,
        "max_channel_accounts": 9999,
        "max_seats": 5,
        "ai_suggest": True,
        "ai_auto_send": True,
        "ai_server_daily_limit": 0,
        "ai_byok_enabled": True,
        "trial_enabled": True,
        "trial_hours": 24,
        "trial_ai_quota": 0,
        "message_retention_days": 365,
        "price_irr": 20_000_000,
        "price_label": "۲٬۰۰۰٬۰۰۰ تومان / ماه",
        "features": [
            "VPN با IP ثابت",
            "۳۰۰۰ مکالمه هوش مصنوعی در ماه (Server AI)",
            "پشتیبانی",
            "آموزش‌های کسب‌وکار",
            "آموزش‌های هوش مصنوعی",
            "دریافت به‌روزرسانی‌های نرم‌افزار در زمان عضویت",
        ],
        "sort_order": 20,
        "is_active": True,
    },
}

_LEGACY_IDS = ("starter", "growth", "scale")
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _fa_price_label(price_irr: int, suffix: str = "") -> str:
    toman = max(0, round(int(price_irr or 0) / 10))
    return f"{format(toman, ',').translate(_FA_DIGITS)} تومان{suffix}"


def _session() -> Session:
    from app.database import SessionLocal

    return SessionLocal()


def _normalize_meta(meta: dict[str, Any]) -> dict[str, Any]:
    out = dict(meta)
    max_acc = int(out.get("max_channel_accounts") or out.get("max_wa_numbers") or 9999)
    out["max_channel_accounts"] = max_acc
    out["max_wa_numbers"] = max_acc
    out["max_seats"] = int(out.get("max_seats") or 1)
    out["product_type"] = str(out.get("product_type") or "legacy").strip().lower()
    out["duration_days"] = max(0, int(out.get("duration_days") or 0))
    out["ai_monthly_quota"] = max(0, int(out.get("ai_monthly_quota") or 0))
    out["vpn_included"] = bool(out.get("vpn_included", False))
    out["support_included"] = bool(out.get("support_included", False))
    out["updates_included"] = bool(out.get("updates_included", False))
    out["courses_included"] = bool(out.get("courses_included", False))
    out["ai_suggest"] = bool(out.get("ai_suggest", True))
    out["ai_auto_send"] = bool(out.get("ai_auto_send", False))
    out["ai_server_daily_limit"] = max(0, int(out.get("ai_server_daily_limit") or 0))
    out["ai_byok_enabled"] = bool(out.get("ai_byok_enabled", True))
    out["trial_enabled"] = bool(out.get("trial_enabled", False))
    out["trial_hours"] = max(0, int(out.get("trial_hours") or 0))
    out["trial_ai_quota"] = max(0, int(out.get("trial_ai_quota") or 0))
    out["message_retention_days"] = int(out.get("message_retention_days") or 30)
    out["price_irr"] = int(out.get("price_irr") or 0)
    out["price_label"] = str(out.get("price_label") or "")
    out["label"] = str(out.get("label") or out.get("id") or "")
    feats = out.get("features") or []
    if not isinstance(feats, list):
        feats = []
    out["features"] = [str(x).strip() for x in feats if str(x).strip()]
    out["channels_unlimited"] = True
    out["sort_order"] = int(out.get("sort_order") or 0)
    out["is_active"] = bool(out.get("is_active", True))
    return out


def row_to_meta(row) -> dict[str, Any]:
    return _normalize_meta(
        {
            "id": row.id,
            "label": row.label,
            "max_channel_accounts": row.max_channel_accounts,
            "max_seats": row.max_seats,
            "product_type": row.product_type,
            "duration_days": row.duration_days,
            "ai_monthly_quota": row.ai_monthly_quota,
            "vpn_included": row.vpn_included,
            "support_included": row.support_included,
            "updates_included": row.updates_included,
            "courses_included": row.courses_included,
            "ai_suggest": row.ai_suggest,
            "ai_auto_send": row.ai_auto_send,
            "ai_server_daily_limit": getattr(row, "ai_server_daily_limit", 0),
            "ai_byok_enabled": getattr(row, "ai_byok_enabled", True),
            "trial_enabled": getattr(row, "trial_enabled", False),
            "trial_hours": getattr(row, "trial_hours", 0),
            "trial_ai_quota": getattr(row, "trial_ai_quota", 0),
            "message_retention_days": row.message_retention_days,
            "price_irr": row.price_irr,
            "price_label": row.price_label,
            "features": list(row.features or []),
            "sort_order": row.sort_order,
            "is_active": row.is_active,
        }
    )


def _row_from_meta(pid: str, meta: dict[str, Any]):
    from app.models import PricingPlan

    return PricingPlan(
        id=pid,
        label=meta["label"],
        price_irr=int(meta["price_irr"]),
        price_label=meta["price_label"],
        max_seats=int(meta["max_seats"]),
        max_channel_accounts=int(meta["max_channel_accounts"]),
        product_type=meta.get("product_type", "legacy"),
        duration_days=int(meta.get("duration_days") or 0),
        ai_monthly_quota=int(meta.get("ai_monthly_quota") or 0),
        vpn_included=bool(meta.get("vpn_included", False)),
        support_included=bool(meta.get("support_included", False)),
        updates_included=bool(meta.get("updates_included", False)),
        courses_included=bool(meta.get("courses_included", False)),
        ai_suggest=bool(meta["ai_suggest"]),
        ai_auto_send=bool(meta["ai_auto_send"]),
        ai_server_daily_limit=int(meta.get("ai_server_daily_limit") or 0),
        ai_byok_enabled=bool(meta.get("ai_byok_enabled", True)),
        trial_enabled=bool(meta.get("trial_enabled", False)),
        trial_hours=int(meta.get("trial_hours") or 0),
        trial_ai_quota=int(meta.get("trial_ai_quota") or 0),
        message_retention_days=int(meta["message_retention_days"]),
        features=list(meta.get("features") or []),
        sort_order=int(meta.get("sort_order") or 0),
        is_active=bool(meta.get("is_active", True)),
    )


def ensure_default_plans(db: Session | None = None) -> None:
    """Seed missing catalog rows and hide legacy tiers from the public offer."""
    from app.models import PricingPlan

    owns = db is None
    session = db or _session()
    try:
        existing = {row.id: row for row in session.query(PricingPlan).all()}
        dirty = False
        for pid, meta in DEFAULT_PLANS.items():
            if pid not in existing:
                session.add(_row_from_meta(pid, meta))
                dirty = True
        for pid in _LEGACY_IDS:
            row = existing.get(pid)
            if row is not None and row.is_active and pid == "starter":
                row.is_active = False
                dirty = True
            elif row is not None and pid in ("growth", "scale") and row.is_active:
                row.is_active = False
                dirty = True
        if dirty:
            session.commit()
    finally:
        if owns:
            session.close()


def _bundle_meta(plans: dict[str, dict[str, Any]]) -> dict[str, Any]:
    software = plans.get(SOFTWARE_PRODUCT) or _normalize_meta(
        {**DEFAULT_PLANS[SOFTWARE_PRODUCT], "id": SOFTWARE_PRODUCT}
    )
    club = plans.get(MEMBERSHIP_PRODUCT) or _normalize_meta(
        {**DEFAULT_PLANS[MEMBERSHIP_PRODUCT], "id": MEMBERSHIP_PRODUCT}
    )
    amount = int(software.get("price_irr") or 0) + int(club.get("price_irr") or 0)
    features = list(dict.fromkeys(
        [str(x) for x in (software.get("features") or []) if str(x).strip()]
        + [str(x) for x in (club.get("features") or []) if str(x).strip()]
    ))
    return _normalize_meta(
        {
            **software,
            "id": BUNDLE_PRODUCT,
            "label": "نرم‌افزار بیدار + اولین ماه باشگاه مشتریان",
            "product_type": "bundle",
            "duration_days": int(club.get("duration_days") or 30),
            "ai_monthly_quota": int(club.get("ai_monthly_quota") or 0),
            "vpn_included": bool(club.get("vpn_included", True)),
            "support_included": bool(club.get("support_included", True)),
            "updates_included": bool(club.get("updates_included", True)),
            "courses_included": bool(club.get("courses_included", True)),
            "message_retention_days": max(
                int(software.get("message_retention_days") or 0),
                int(club.get("message_retention_days") or 0),
            ),
            "price_irr": amount,
            "price_label": _fa_price_label(amount, " — یک‌باره (نرم‌افزار + اولین ماه باشگاه)"),
            "features": features,
            "sort_order": 15,
            "is_active": False,
        }
    )


def load_plans(*, active_only: bool = False, db: Session | None = None) -> dict[str, dict[str, Any]]:
    from app.models import PricingPlan

    owns = db is None
    session = db or _session()
    try:
        ensure_default_plans(session)
        q = session.query(PricingPlan).order_by(PricingPlan.sort_order.asc(), PricingPlan.id.asc())
        if active_only:
            q = q.filter(PricingPlan.is_active.is_(True))
        rows = q.all()
        if not rows and not active_only:
            plans = {k: _normalize_meta({**v, "id": k}) for k, v in DEFAULT_PLANS.items()}
        else:
            plans = {r.id: row_to_meta(r) for r in rows}
        if not active_only:
            plans[BUNDLE_PRODUCT] = _bundle_meta(plans)
        return plans
    finally:
        if owns:
            session.close()


def plan_exists(plan_id: str, *, db: Session | None = None) -> bool:
    return (plan_id or "").strip() in load_plans(active_only=False, db=db)


def plan_limits(plan: str, *, db: Session | None = None) -> dict[str, Any]:
    plans = load_plans(active_only=False, db=db)
    if plan in plans:
        return dict(plans[plan])
    if "starter" in plans:
        return dict(plans["starter"])
    return _normalize_meta({**DEFAULT_PLANS["starter"], "id": "starter"})


def list_plans_public(*, db: Session | None = None) -> list[dict[str, Any]]:
    out = []
    for key, meta in load_plans(active_only=True, db=db).items():
        if meta.get("product_type") == "legacy":
            continue
        item = dict(meta)
        item["id"] = key
        out.append(item)
    return out


def list_plans_admin(*, db: Session | None = None) -> list[dict[str, Any]]:
    out = []
    for key, meta in load_plans(active_only=False, db=db).items():
        if key == BUNDLE_PRODUCT:
            continue
        item = dict(meta)
        item["id"] = key
        out.append(item)
    return out


class _PlansMap:
    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and plan_exists(key)

    def get(self, key: str, default: Any = None) -> Any:
        plans = load_plans(active_only=False)
        if key in plans:
            return plans[key]
        return default

    def keys(self):
        return load_plans(active_only=False).keys()

    def items(self):
        return load_plans(active_only=False).items()

    def __iter__(self):
        return iter(self.keys())


PLANS = _PlansMap()
