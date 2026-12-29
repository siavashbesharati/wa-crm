"""What a workspace (a persona) decides about the numbers that answer as it.

A workspace is a sub-business inside one organization: its own instructions, its own knowledge
pages, and — since the rules columns landed — its own say in how cautiously it sends. Numbers get
one attached from the panel; a number without one speaks with the organization's own voice and sees
only the shared pages.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import AiPersona, AiPolicy, ChannelAccount, Lead, Message


def resolve_persona(
    db: Session, *, org_id: str, account_id: str = "", lead: Lead | None = None
) -> AiPersona | None:
    """The persona behind this reply, or None when the number (or the org) has none."""
    acc = None
    if account_id:
        row = db.get(ChannelAccount, account_id)
        if row is not None and row.org_id == org_id:
            acc = row
    if acc is None and lead is not None and lead.id:
        # A thread is normally one number's, but the same customer can write to several lines of
        # one org and land on a single lead; the newest message says which line to answer as.
        last = (
            db.query(Message)
            .filter(
                Message.org_id == org_id,
                Message.lead_id == lead.id,
                Message.account_id.isnot(None),
                Message.account_id != "",
            )
            .order_by(Message.created_at.desc())
            .first()
        )
        if last is not None and last.account_id:
            row = db.get(ChannelAccount, last.account_id)
            if row is not None and row.org_id == org_id:
                acc = row
    persona_id = (getattr(acc, "persona_id", "") or "") if acc is not None else ""
    if not persona_id:
        return None
    persona = db.get(AiPersona, persona_id)
    if persona is None or persona.org_id != org_id:
        return None
    return persona


@dataclass(frozen=True)
class WorkspaceGate:
    """The send-decision fields of a policy, with the workspace's say folded in.

    Deliberately not an AiPolicy: it omits the org-only fields (keys, provider mode, payment
    guidance, group mode, role text), so passing one where the real policy is wanted fails loudly
    instead of quietly reading None. Nothing here is ever written back.
    """

    auto_send_enabled: bool
    business_hours_only: bool
    hours_start: str
    hours_end: str
    min_confidence: float
    allowed_stages: list[str]
    fallback_message: str
    auto_apply_stage: bool
    pause_bot_on_escalate: bool


def workspace_stages(persona: AiPersona) -> list[str] | None:
    """The stage list this workspace asks for, or None when it asks for the organization's.

    '' means inherit. A broken value also means inherit: falling back to "no stage" would silence
    every number of the workspace, which is the wrong way to fail on a typo.
    """
    raw = (getattr(persona, "allowed_stages_json", "") or "").strip()
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(value, list):
        return None
    return [str(s) for s in value]


def effective_policy(org_policy: AiPolicy | None, persona: AiPersona | None) -> Any:
    """The policy this number sends under, once its workspace has had a say.

    A workspace can only ever be more cautious than the organization: it can mute a line, shrink
    its hours, narrow its stages or demand more confidence, and it can never grant itself the
    autonomy the organization withheld. An untouched workspace hands back the org object itself, so
    the numbers that never opted in behave bit-for-bit as they did before workspaces existed.
    """
    if org_policy is None or persona is None:
        return org_policy

    modes = {
        "auto_send": (getattr(persona, "auto_send_mode", "") or "").strip().lower(),
        "hours": (getattr(persona, "business_hours_mode", "") or "").strip().lower(),
    }
    ws_start = (getattr(persona, "hours_start", "") or "").strip()
    ws_end = (getattr(persona, "hours_end", "") or "").strip()
    ws_stages = workspace_stages(persona)
    ws_fallback = (getattr(persona, "fallback_message", "") or "").strip()
    try:
        ws_min = float(getattr(persona, "min_confidence_override", -1) or -1)
    except (TypeError, ValueError):
        ws_min = -1.0

    untouched = (
        not modes["auto_send"]
        and modes["hours"] != "on"
        and ws_stages is None
        and ws_min < 0
        and not ws_fallback
    )
    if untouched:
        return org_policy

    org_min = float(getattr(org_policy, "min_confidence", 0.45) or 0.45)
    org_stages = list(getattr(org_policy, "allowed_stages", None) or [])
    allowed = (
        [s for s in org_stages if s in ws_stages] if ws_stages is not None else org_stages
    )
    restrict_hours = bool(getattr(org_policy, "business_hours_only", False)) or (
        modes["hours"] == "on"
    )
    # A window of its own counts only when the workspace asks to restrict. Otherwise the org's
    # stands, so a stray value can never open a window the organization is closing.
    org_start = getattr(org_policy, "hours_start", "") or ""
    org_end = getattr(org_policy, "hours_end", "") or ""
    take_hours = modes["hours"] == "on"
    return WorkspaceGate(
        # '' and 'on' both mean "whatever the organization allows"; only 'off' speaks.
        auto_send_enabled=bool(getattr(org_policy, "auto_send_enabled", False))
        and modes["auto_send"] != "off",
        business_hours_only=restrict_hours,
        hours_start=(ws_start or org_start) if take_hours else org_start,
        hours_end=(ws_end or org_end) if take_hours else org_end,
        min_confidence=max(org_min, ws_min) if ws_min >= 0 else org_min,
        allowed_stages=allowed,
        fallback_message=ws_fallback or (getattr(org_policy, "fallback_message", "") or ""),
        auto_apply_stage=bool(getattr(org_policy, "auto_apply_stage", False)),
        # Lead enrichment reads this off the same object, and there is no workspace switch for it,
        # so the organization's value rides along. Dropping it would silently turn escalation
        # pausing back on for every workspace number.
        pause_bot_on_escalate=bool(getattr(org_policy, "pause_bot_on_escalate", True)),
    )


def persona_id_for_org(db: Session, org_id: str, persona_id: str | None) -> str | None:
    """Validate an attachment. None = leave unchanged, "" = detach, an id = attach.

    Another organization's id is a 404 and never a silent no-op: an owner who believes a number is
    covered by a workspace while it is not would keep answering for the wrong business.
    """
    if persona_id is None:
        return None
    pid = (persona_id or "").strip()
    if not pid:
        return ""
    row = db.get(AiPersona, pid)
    if row is None or row.org_id != org_id:
        raise HTTPException(status_code=404, detail="فضای کاری یافت نشد")
    return pid
