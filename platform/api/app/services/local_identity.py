"""Desktop edition identity: one business, one owner, no phone verification.

There is no password column in this schema and the desktop build does not invent one —
it never asks. The per-install random HS256 secret in the data directory is the whole
authentication story on a single-user laptop; §6 of the distribution plan replaces this
with licence-gated entitlements when the key format is settled.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import MemberRole, Membership, Organization, PlatformSetting, User

# Not dialable, so it can never receive an OTP; identifies the install's owner row.
OWNER_PHONE = "00000000000"
OWNER_NAME = "مدیر"
DEFAULT_ORG_NAME = "کسب‌وکار من"
ORG_NAME_KEY = "local_org_name"
# "scale" is the top tier that already exists in app/plans.py. A perpetual licence
# must not be limited by a subscription plan, so it gets the widest seat count.
DESKTOP_PLAN = "scale"


def ensure_local_owner(db: Session) -> tuple[User, Organization, Membership]:
    """Return the install's owner/org/membership, creating them on first run.

    Only ever fills gaps — a reinstall over an existing data directory must reuse the
    customer's business rather than creating a second empty one.
    """
    found = (
        db.query(Membership, User, Organization)
        .join(User, User.id == Membership.user_id)
        .join(Organization, Organization.id == Membership.org_id)
        .filter(Membership.role == MemberRole.owner, User.phone == OWNER_PHONE)
        .order_by(Membership.created_at.asc())
        .first()
    )
    if found:
        mship, user, org = found
        return user, org, mship

    row = db.get(PlatformSetting, ORG_NAME_KEY)
    org_name = DEFAULT_ORG_NAME
    if row is not None and isinstance(row.value, dict):
        org_name = str(row.value.get("name") or "").strip() or DEFAULT_ORG_NAME
    else:
        db.add(PlatformSetting(key=ORG_NAME_KEY, value={"name": org_name}))

    user = db.query(User).filter(User.phone == OWNER_PHONE).first()
    if user is None:
        user = User(phone=OWNER_PHONE, display_name=OWNER_NAME)
        db.add(user)
        db.flush()

    org = Organization(
        name=org_name,
        plan=DESKTOP_PLAN,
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
