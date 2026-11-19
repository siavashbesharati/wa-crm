from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, get_auth
from app.models import Lead, Message, MessageDirection, Task, TaskStatus

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    from app.models import (
        ChannelAccount,
        KnowledgeDoc,
        Membership,
        User,
    )

    org_id = auth.org.id

    week_ago = datetime.utcnow() - timedelta(days=7)
    total_leads = db.query(func.count(Lead.id)).filter(Lead.org_id == org_id).scalar() or 0
    closed_leads = (
        db.query(func.count(Lead.id))
        .filter(Lead.org_id == org_id, Lead.stage == "خرید")
        .scalar()
        or 0
    )
    inbound_7d = (
        db.query(func.count(Message.id))
        .filter(
            Message.org_id == org_id,
            Message.direction == MessageDirection.inbound,
            Message.created_at >= week_ago,
        )
        .scalar()
        or 0
    )
    outbound_7d = (
        db.query(func.count(Message.id))
        .filter(
            Message.org_id == org_id,
            Message.direction == MessageDirection.outbound,
            Message.created_at >= week_ago,
        )
        .scalar()
        or 0
    )
    metrics = {
        "leads_total": float(total_leads),
        "conversion_rate": round(
            (closed_leads / total_leads * 100.0) if total_leads else 0.0,
            2,
        ),
        "messages_inbound_7d": float(inbound_7d),
        "messages_outbound_7d": float(outbound_7d),
        "tasks_open": float(
            db.query(func.count(Task.id))
            .filter(Task.org_id == org_id, Task.status == TaskStatus.open)
            .scalar()
            or 0
        ),
        "tasks_done_7d": float(
            db.query(func.count(Task.id))
            .filter(
                Task.org_id == org_id,
                Task.status == TaskStatus.done,
                Task.updated_at >= week_ago,
            )
            .scalar()
            or 0
        ),
        "tasks_overdue": float(
            db.query(func.count(Task.id))
            .filter(
                Task.org_id == org_id,
                Task.status == TaskStatus.open,
                Task.due_at.is_not(None),
                Task.due_at < datetime.utcnow(),
            )
            .scalar()
            or 0
        ),
    }

    # Additional live account metrics
    metrics["channels_online"] = float(
        db.query(func.count(ChannelAccount.id))
        .filter(ChannelAccount.org_id == org_id)
        .scalar()
        or 0
    )
    metrics["knowledge_docs"] = float(
        db.query(func.count(KnowledgeDoc.id))
        .filter(KnowledgeDoc.org_id == org_id)
        .scalar()
        or 0
    )
    team_used = (
        db.query(func.count(Membership.id)).filter(Membership.org_id == org_id).scalar() or 0
    )
    metrics["seats_used"] = float(team_used)
    from app.plans import plan_limits

    metrics["seats_max"] = float(int(plan_limits(auth.org.plan).get("max_seats") or 0))

    # AI CRM metrics (live from ai_events / messages / tasks)
    from app.models import AiEvent, SenderType

    since = datetime.utcnow() - timedelta(days=7)

    def _evt_count(etype: str) -> float:
        return float(
            db.query(func.count(AiEvent.id))
            .filter(
                AiEvent.org_id == org_id,
                AiEvent.event_type == etype,
                AiEvent.created_at >= since,
            )
            .scalar()
            or 0
        )

    shown = _evt_count("ai_suggest_shown")
    accepted = _evt_count("ai_suggest_accepted")
    metrics["ai_outbound_7d"] = float(
        db.query(func.count(Message.id))
        .filter(
            Message.org_id == org_id,
            Message.sender_type == SenderType.ai,
            Message.created_at >= since,
        )
        .scalar()
        or 0
    )
    metrics["ai_enrichments_7d"] = _evt_count("lead_enriched")
    metrics["ai_escalations_7d"] = _evt_count("lead_escalated")
    metrics["ai_suggest_shown_7d"] = shown
    metrics["ai_suggest_accepted_7d"] = accepted
    metrics["ai_suggest_accept_rate"] = round((accepted / shown) if shown else 0.0, 3)
    metrics["ai_tasks_open"] = float(
        db.query(func.count(Task.id))
        .filter(
            Task.org_id == org_id,
            Task.source == "ai",
            Task.status.in_([TaskStatus.open, TaskStatus.in_progress]),
        )
        .scalar()
        or 0
    )
    metrics["ai_skip_confidence_7d"] = float(
        db.query(func.count(AiEvent.id))
        .filter(
            AiEvent.org_id == org_id,
            AiEvent.event_type == "auto_reply_skip",
            AiEvent.created_at >= since,
        )
        .scalar()
        or 0
    )

    # Avg enrich confidence from recent enrich events
    enrich_rows = (
        db.query(AiEvent)
        .filter(
            AiEvent.org_id == org_id,
            AiEvent.event_type == "lead_enriched",
            AiEvent.created_at >= since,
        )
        .order_by(AiEvent.created_at.desc())
        .limit(200)
        .all()
    )
    confs = []
    for ev in enrich_rows:
        try:
            confs.append(float((ev.payload or {}).get("confidence") or 0))
        except (TypeError, ValueError):
            pass
    metrics["ai_avg_confidence"] = round(sum(confs) / len(confs), 3) if confs else 0.0

    # funnel by stage
    stages = ["جدید", "پیگیری", "پیشنهاد", "خرید", "بسته"]
    funnel = []
    for stage in stages:
        count = (
            db.query(func.count(Lead.id))
            .filter(Lead.org_id == org_id, Lead.stage == stage)
            .scalar()
            or 0
        )
        funnel.append({"stage": stage, "count": count})

    # leads by channel
    channel_rows = (
        db.query(Lead.source_channel, func.count(Lead.id))
        .filter(Lead.org_id == org_id)
        .group_by(Lead.source_channel)
        .all()
    )
    channels = []
    for ch, count in channel_rows:
        label = ch or "نامشخص"
        if label == "whatsapp":
            label = "واتساپ"
        elif label == "divar":
            label = "دیوار"
        elif label == "bale":
            label = "بله"
        elif label == "":
            label = "نامشخص"
        channels.append({"channel": label, "count": int(count)})
    channels.sort(key=lambda x: x["count"], reverse=True)

    # daily inbound/outbound last 7 days
    series = []
    for i in range(6, -1, -1):
        day = (datetime.utcnow() - timedelta(days=i)).date()
        day_start = datetime(day.year, day.month, day.day)
        day_end = day_start + timedelta(days=1)
        inbound = (
            db.query(func.count(Message.id))
            .filter(
                Message.org_id == org_id,
                Message.direction == MessageDirection.inbound,
                Message.created_at >= day_start,
                Message.created_at < day_end,
            )
            .scalar()
            or 0
        )
        outbound = (
            db.query(func.count(Message.id))
            .filter(
                Message.org_id == org_id,
                Message.direction == MessageDirection.outbound,
                Message.created_at >= day_start,
                Message.created_at < day_end,
            )
            .scalar()
            or 0
        )
        new_leads = (
            db.query(func.count(Lead.id))
            .filter(
                Lead.org_id == org_id,
                Lead.created_at >= day_start,
                Lead.created_at < day_end,
            )
            .scalar()
            or 0
        )
        series.append(
            {
                "date": day.isoformat(),
                "label": day.strftime("%m/%d"),
                "inbound": int(inbound),
                "outbound": int(outbound),
                "leads": int(new_leads),
            }
        )

    agent_stats = []
    members = (
        db.query(Membership, User)
        .join(User, User.id == Membership.user_id)
        .filter(Membership.org_id == org_id)
        .all()
    )
    for membership, user in members:
        assigned = (
            db.query(func.count(Lead.id))
            .filter(Lead.org_id == org_id, Lead.assignee_id == user.id)
            .scalar()
            or 0
        )
        done = (
            db.query(func.count(Task.id))
            .filter(
                Task.org_id == org_id,
                Task.assignee_id == user.id,
                Task.status == TaskStatus.done,
            )
            .scalar()
            or 0
        )
        open_tasks = (
            db.query(func.count(Task.id))
            .filter(
                Task.org_id == org_id,
                Task.assignee_id == user.id,
                Task.status == TaskStatus.open,
            )
            .scalar()
            or 0
        )
        agent_stats.append(
            {
                "user_id": user.id,
                "name": user.display_name or user.phone,
                "assigned_leads": assigned,
                "tasks_done": done,
                "tasks_open": open_tasks,
            }
        )

    return {
        "metrics": metrics,
        "funnel": funnel,
        "channels": channels,
        "series": series,
        "agents": agent_stats,
    }


