"""Which line a conversation lives on, and which line a reply must leave from.

A lead is one person; a person talks on several lines. `Lead.source_channel` and
`Lead.ai_meta.contact_channels` freeze the channel the buyer first arrived on, so a
thread that moved WhatsApp → Bale keeps wearing its old badge, and a reply chosen from
that metadata leaves on the wrong line. Every `Message` already stores the account that
carried it, so routing is computed from those rows and `LeadAccountLink` stays the
address book for each line.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import ChannelAccount, LeadAccountLink, Message, MessageDirection
from app.services.wa_jid import channel_type_label


@dataclass
class AccountRoute:
    """One line a lead can be reached on, with the evidence behind it."""

    account_id: str
    channel: str = ""
    account_label: str = ""
    linked: bool = False
    message_count: int = 0
    last_at: datetime | None = None
    inbound_last_at: datetime | None = None

    @property
    def active(self) -> bool:
        return bool(self.inbound_last_at or self.last_at)

    @property
    def sort_key(self) -> datetime:
        return self.inbound_last_at or self.last_at or datetime.min

    def as_dict(self) -> dict:
        return {
            "account_id": self.account_id,
            "channel": self.channel,
            "account_label": self.account_label,
            "linked": self.linked,
            "message_count": self.message_count,
            "last_at": self.last_at.isoformat() if self.last_at else "",
            "inbound_last_at": self.inbound_last_at.isoformat() if self.inbound_last_at else "",
        }


@dataclass
class ThreadRoute:
    accounts: list[AccountRoute] = field(default_factory=list)
    reply_account_id: str = ""
    reply_reason: str = "none"  # last_inbound | last_outbound | only_link | none

    @property
    def reply(self) -> AccountRoute | None:
        return find(self.accounts, self.reply_account_id)

    @property
    def channels(self) -> list[str]:
        """Evidence-ordered channel labels — the active line comes first."""
        out: list[str] = []
        for acc in self.accounts:
            if acc.channel and acc.channel not in out:
                out.append(acc.channel)
        return out

    def as_dict(self) -> dict:
        return {
            "accounts": [a.as_dict() for a in self.accounts],
            "reply_account_id": self.reply_account_id,
            "reply_channel": (self.reply.channel if self.reply else ""),
            "reply_account_label": (self.reply.account_label if self.reply else ""),
            "reply_reason": self.reply_reason,
            "channels": self.channels,
        }


def find(accounts: list[AccountRoute], account_id: str) -> AccountRoute | None:
    for a in accounts:
        if a.account_id == account_id:
            return a
    return None


def build_routes(db: Session, org_id: str, lead_ids: list[str]) -> dict[str, ThreadRoute]:
    """Per-lead routing maps for a whole inbox in three queries."""
    ids = [str(x) for x in lead_ids if x]
    if not ids:
        return {}

    accounts = db.query(ChannelAccount).filter(ChannelAccount.org_id == org_id).all()
    meta = {a.id: (channel_type_label(a), (a.label or "").strip()) for a in accounts}

    stats = (
        db.query(
            Message.lead_id,
            Message.account_id,
            func.count(Message.id),
            func.max(Message.created_at),
        )
        .filter(
            Message.org_id == org_id,
            Message.lead_id.in_(ids),
            Message.account_id.isnot(None),
            Message.account_id != "",
        )
        .group_by(Message.lead_id, Message.account_id)
        .all()
    )
    inbound = (
        db.query(
            Message.lead_id,
            Message.account_id,
            func.max(Message.created_at),
        )
        .filter(
            Message.org_id == org_id,
            Message.lead_id.in_(ids),
            Message.account_id.isnot(None),
            Message.account_id != "",
            Message.direction == MessageDirection.inbound,
        )
        .group_by(Message.lead_id, Message.account_id)
        .all()
    )
    links = (
        db.query(LeadAccountLink).filter(
            LeadAccountLink.org_id == org_id, LeadAccountLink.lead_id.in_(ids)
        ).all()
    )

    pool: dict[str, dict[str, AccountRoute]] = {lid: {} for lid in ids}

    def slot(lead_id: str, account_id: str) -> AccountRoute | None:
        lead_id, account_id = str(lead_id or ""), str(account_id or "")
        if lead_id not in pool or account_id not in meta:
            return None
        route = pool[lead_id].get(account_id)
        if route is None:
            channel, label = meta[account_id]
            route = AccountRoute(account_id=account_id, channel=channel, account_label=label)
            pool[lead_id][account_id] = route
        return route

    for lead_id, account_id, count, last_at in stats:
        route = slot(lead_id, account_id)
        if route:
            route.message_count = int(count or 0)
            route.last_at = last_at
    for lead_id, account_id, last_at in inbound:
        route = slot(lead_id, account_id)
        if route:
            route.inbound_last_at = last_at
    for link in links:
        route = slot(link.lead_id, link.account_id)
        if route:
            route.linked = True

    out: dict[str, ThreadRoute] = {}
    for lead_id, by_account in pool.items():
        ordered = sorted(by_account.values(), key=lambda a: a.sort_key, reverse=True)
        out[lead_id] = ThreadRoute(accounts=ordered, **_pick(ordered))
    return out


def route_for_lead(db: Session, org_id: str, lead_id: str) -> ThreadRoute:
    return build_routes(db, org_id, [lead_id]).get(
        str(lead_id), ThreadRoute(reply_reason="none")
    )


def _pick(accounts: list[AccountRoute]) -> dict:
    """Reply where the customer last spoke; that is the only line we know they read."""
    inbound = [a for a in accounts if a.inbound_last_at]
    if inbound:
        return {"reply_account_id": inbound[0].account_id, "reply_reason": "last_inbound"}
    spoke = [a for a in accounts if a.last_at]
    if spoke:
        return {"reply_account_id": spoke[0].account_id, "reply_reason": "last_outbound"}
    linked = [a for a in accounts if a.linked]
    if len(linked) == 1:
        return {"reply_account_id": linked[0].account_id, "reply_reason": "only_link"}
    return {"reply_account_id": "", "reply_reason": "none"}


def resolve_reply_account(
    db: Session, org_id: str, lead_id: str, requested: str | None
) -> tuple[str, ThreadRoute]:
    """Accept an operator's explicit line, otherwise fall back to the routed one.

    An explicit line counts only when it is a real address for this lead — linked, or
    carrying traffic. Anything else is dropped: `resolve_target_jid` would otherwise
    borrow an id from another channel and deliver to whoever holds that address there.
    """
    route = route_for_lead(db, org_id, lead_id)
    hit = find(route.accounts, str(requested or ""))
    if hit and (hit.linked or hit.active):
        return hit.account_id, route
    return route.reply_account_id, route
