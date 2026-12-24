"""WhatsApp Business chat assignment → CRM lead mirroring.

Agents are matched to CRM members by phone digits (agent ids are phone JIDs),
so an assignment made in the WhatsApp app or in the panel updates the same
internal lead.assignee_id when the agent is also a team member.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.models import Lead, Membership, User
from app.services.phone import ascii_digits, phone_aliases
from app.services.user_profile import user_display_name


def match_org_member(db: Session, org_id: str, agent_ref: str) -> User | None:
    digits = ascii_digits(agent_ref)
    if not digits:
        return None
    aliases = {a for a in phone_aliases(digits) if a}
    if not aliases:
        return None
    return (
        db.query(User)
        .join(Membership, Membership.user_id == User.id)
        .filter(Membership.org_id == org_id, User.phone.in_(aliases))
        .first()
    )


def agent_member_info(db: Session, org_id: str, agent_ref: str) -> tuple[str, str]:
    member = match_org_member(db, org_id, agent_ref)
    if not member:
        return "", ""
    return member.id, user_display_name(member)


def apply_wa_assignment(
    lead: Lead, agent_id: str, agent_name: str, member: User | None
) -> None:
    meta = dict(lead.ai_meta or {})
    if agent_id:
        meta["wa_agent"] = {"id": agent_id, "name": agent_name}
        if member is not None:
            lead.assignee_id = member.id
    else:
        # Keep the internal assignee — an unassign from the WhatsApp app
        # must not wipe an assignment made in the CRM.
        meta.pop("wa_agent", None)
    lead.ai_meta = meta
    lead.updated_at = datetime.utcnow()
