"""Desktop edition identity: one business, one owner.

The owner is bound to the phone number verified through the hosted router (SMS OTP);
the local JWT still comes from the per-install HS256 secret in the data directory so
the panel keeps working offline after the first login.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import MemberRole, Membership, Organization, PlatformSetting, User
from app.services.phone import normalize_phone_for_storage, phone_aliases

# Not dialable, so it can never receive an OTP; identifies the install's owner row.
OWNER_PHONE = "00000000000"
OWNER_NAME = "مدیر"
DEFAULT_ORG_NAME = "کسب‌وکار من"
ORG_NAME_KEY = "local_org_name"
# The tier a customer actually bought is the router's answer, not a build-time constant:
# entitlement_keeper.apply_plan() moves the org to it on the first check. Until then a fresh
# install gets the entry tier — starter rather than a gift the buyer never paid for.
FIRST_RUN_PLAN = "starter"


def ensure_local_owner(
    db: Session, phone: str | None = None
) -> tuple[User, Organization, Membership]:
    """Return the install's owner/org/membership, creating them on first run.

    Only ever fills gaps — a reinstall over an existing data directory must reuse the
    customer's business rather than creating a second empty one. When a verified phone
    is supplied, an existing owner row (including the legacy sentinel phone) adopts it.
    """
    verified = normalize_phone_for_storage(phone or "") if phone else ""
    if verified:
        aliases = phone_aliases(verified)
        found = (
            db.query(Membership, User, Organization)
            .join(User, User.id == Membership.user_id)
            .join(Organization, Organization.id == Membership.org_id)
            .filter(Membership.role == MemberRole.owner, User.phone.in_(aliases))
            .order_by(Membership.created_at.asc())
            .first()
        )
        if found:
            mship, user, org = found
            return user, org, mship

    found = (
        db.query(Membership, User, Organization)
        .join(User, User.id == Membership.user_id)
        .join(Organization, Organization.id == Membership.org_id)
        .filter(Membership.role == MemberRole.owner)
        .order_by(Membership.created_at.asc())
        .first()
    )
    if found:
        mship, user, org = found
        if verified and user.phone != verified:
            user.phone = verified
            db.add(user)
            db.commit()
            db.refresh(user)
        return user, org, mship

    row = db.get(PlatformSetting, ORG_NAME_KEY)
    org_name = DEFAULT_ORG_NAME
    if row is not None and isinstance(row.value, dict):
        org_name = str(row.value.get("name") or "").strip() or DEFAULT_ORG_NAME
    else:
        db.add(PlatformSetting(key=ORG_NAME_KEY, value={"name": org_name}))

    owner_phone = verified or OWNER_PHONE
    user = db.query(User).filter(User.phone == owner_phone).first()
    if user is None:
        user = User(phone=owner_phone, display_name=OWNER_NAME)
        db.add(user)
        db.flush()

    org = Organization(
        name=org_name,
        plan=FIRST_RUN_PLAN,
        onboarding_step="done",
        status="active",
    )
    db.add(org)
    db.flush()
    mship = Membership(org_id=org.id, user_id=user.id, role=MemberRole.owner)
    db.add(mship)
    db.commit()
    db.refresh(user)
    db.refresh(org)
    db.refresh(mship)
    return user, org, mship


def local_org_name(db: Session) -> str:
    row = db.get(PlatformSetting, ORG_NAME_KEY)
    if row is not None and isinstance(row.value, dict):
        return str(row.value.get("name") or "").strip() or DEFAULT_ORG_NAME
    return DEFAULT_ORG_NAME


def set_local_org_name(db: Session, name: str) -> str:
    clean = (name or "").strip()[:200] or DEFAULT_ORG_NAME
    row = db.get(PlatformSetting, ORG_NAME_KEY)
    if row is None:
        db.add(PlatformSetting(key=ORG_NAME_KEY, value={"name": clean}))
    else:
        row.value = {"name": clean}
    db.commit()
    org = db.query(Organization).join(Membership, Membership.org_id == Organization.id).first()
    if org is not None:
        org.name = clean
        db.commit()
    return clean
