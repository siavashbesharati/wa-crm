"""Staged seeding for the «گل‌وگیاه نیلوفر» product-journey demo.

Run inside the api container, one stage at a time, taking screenshots in between:

    docker cp platform/api/scripts/journey_data.py platform/api/scripts/seed_journey.py iranexpedia-api:/app/scripts/
    docker exec -w /app iranexpedia-api python -m scripts.seed_journey 1

Stages are cumulative and idempotent. `status` prints the row counts the journey
narrative quotes; `token` writes a screenshot session to disk.

Screen conventions this seeder has to respect (read off the routers/UI):
  * a Lead only appears in /inbox when it has a Message row            messages.py:2143
  * threads whose last message id contains `demo-chat-` sort to the top messages.py:2230
  * the inbox chat pane and auto_reply both need a LeadAccountLink row  runner.py:410
  * /channels rewrites status from live ConnectorSessions on every GET  channels.py:97
  * server-mode AI needs an active CustomerMembership + period          membership_billing.py:468
  * Lead.tags must be crm_taxonomy.ALLOWED_TAGS or the list shows raw keys
  * dashboard AI tiles count these event types in the last 7 days       dashboard.py:128
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import func

from app.database import SessionLocal
from app.models import (
    AiEvent,
    AiPolicy,
    AiUsageEvent,
    AuditEvent,
    Campaign,
    CampaignSend,
    ChannelAccount,
    ChannelType,
    ConnectorSession,
    CrmIndexChunk,
    CustomerMembership,
    KnowledgeChunk,
    KnowledgeDoc,
    KnowledgeWebJob,
    Lead,
    LeadAccountLink,
    Membership,
    MemberRole,
    MembershipPeriod,
    Message,
    MessageDirection,
    Organization,
    OutboundJob,
    OutboundStatus,
    Payment,
    RefreshToken,
    SenderType,
    Sprint,
    Task,
    TaskStatus,
    User,
)
from scripts import journey_data as D

ORG_NAME = os.environ.get("JOURNEY_ORG_NAME") or D.ORG_NAME
MARKER = "journey-niloofar"
_seq = 0


def utc(days_ago: float = 0, hours: float = 0) -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days_ago, hours=hours)


def next_order() -> int:
    global _seq
    _seq += 1
    return _seq


def wa_jid(phone: str) -> str:
    digits = "".join(c for c in phone if c.isdigit())
    return f"979{digits[1:]}@s.whatsapp.net" if digits.startswith("09") else f"9{digits}@s.whatsapp.net"


def tehran_at(hhmm: str, days_ago: int = 0) -> datetime:
    """Wall-clock HH:MM in Tehran, `days_ago` days back.

    Stored naive: the panel parses these strings as local time (the API emits no
    offset), so the wall clock is exactly what the shop owner will read on screen.
    """
    hh, mm = (int(x) for x in hhmm.split(":"))
    local = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=3, minutes=30)))
    return (local - timedelta(days=days_ago)).replace(hour=hh, minute=mm, second=14, microsecond=0,
                                                      tzinfo=None)


def org_row(db) -> Organization:
    org = db.query(Organization).filter(Organization.name == ORG_NAME).first()
    if not org:
        raise SystemExit("run stage 1 first")
    return org


# ── foundation ───────────────────────────────────────────────────────────────
def ensure_org(db) -> Organization:
    org = db.query(Organization).filter(Organization.name == ORG_NAME).first()
    if org:
        return org
    org = Organization(
        name=ORG_NAME,
        plan="growth",
        status="active",
        onboarding_step="done",
        industry=D.ORG_INDUSTRY,
        city=D.ORG_CITY,
        plan_expires_at=utc(-365),
    )
    db.add(org)
    db.flush()
    for member in D.TEAM:
        user = db.query(User).filter(User.phone == member["phone"]).first()
        if not user:
            user = User(
                phone=member["phone"],
                display_name=member["name"],
                first_name=member["name"].split()[0],
                job_title=member["title"],
            )
            db.add(user)
            db.flush()
        db.add(Membership(org_id=org.id, user_id=user.id, role=MemberRole(member["role"])))
    db.flush()
    return org


def ensure_users(db) -> dict[str, User]:
    org = org_row(db)
    out: dict[str, User] = {}
    for member in D.TEAM:
        user = db.query(User).filter(User.phone == member["phone"]).first()
        if not user:
            user = User(phone=member["phone"], display_name=member["name"], job_title=member["title"])
            db.add(user)
            db.flush()
        if not db.query(Membership).filter(
            Membership.org_id == org.id, Membership.user_id == user.id
        ).first():
            db.add(Membership(org_id=org.id, user_id=user.id, role=MemberRole(member["role"])))
        out[member["phone"]] = user
    db.flush()
    return out


def team(db) -> tuple[dict[str, User], User, list[User]]:
    users = ensure_users(db)
    owner = users[D.ORG_PHONE]
    staff = [u for u in users.values() if u.id != owner.id]
    return users, owner, staff


def ensure_channel(db, org: Organization, *, channel: str = "whatsapp",
                   label: str = "", external_id: str = "") -> ChannelAccount:
    acc = (
        db.query(ChannelAccount)
        .filter(ChannelAccount.org_id == org.id, ChannelAccount.channel == ChannelType(channel))
        .first()
    )
    if not acc:
        acc = ChannelAccount(
            org_id=org.id,
            channel=ChannelType(channel),
            label=label or {"whatsapp": "نیلوفر — خط فروش", "divar": "دیوار — آگهی گیاهان",
                            "bale": "بله — کانال فروش"}[channel],
            external_id=external_id or D.ORG_PHONE,
            connector_type="baileys" if channel == "whatsapp" else channel,
            wa_jid=wa_jid(D.ORG_PHONE) if channel == "whatsapp" else "",
        )
        db.add(acc)
        db.flush()
    acc.status = "connected"
    # pairing_state stays "disconnected" on purpose: the shared WhatsApp sidecar auto-starts
    # every account that claims to be connected, and a demo account has no real Baileys
    # credentials to load. Presence on /channels comes from ConnectorSession rows instead.
    acc.pairing_state = "disconnected"
    db.flush()
    touch_account(db, org, acc)
    return acc


def touch_account(db, org: Organization, acc: ChannelAccount) -> None:
    """Presence row — /channels only reports an account online while this is fresh."""
    row = db.query(ConnectorSession).filter(ConnectorSession.account_id == acc.id).first()
    if not row:
        row = ConnectorSession(
            org_id=org.id, account_id=acc.id, device_id="journey-keepalive", role="baileys"
        )
        db.add(row)
    row.status = "online"
    row.last_seen_at = datetime.utcnow()
    db.flush()


def touch_online(db) -> None:
    org = org_row(db)
    for acc in db.query(ChannelAccount).filter(ChannelAccount.org_id == org.id).all():
        touch_account(db, org, acc)
    db.commit()
    print("touch: connector presence refreshed")


def ensure_policy(db, org: Organization, *, auto_send: bool) -> AiPolicy:
    pol = db.query(AiPolicy).filter(AiPolicy.org_id == org.id).first()
    if not pol:
        pol = AiPolicy(org_id=org.id)
        db.add(pol)
    pol.auto_send_enabled = auto_send
    pol.group_reply_mode = "keywords" if auto_send else "off"
    pol.group_keywords = ["قیمت", "موجودی", "ارسال", "یلدا"]
    pol.min_confidence = 0.5
    # AI is allowed to move leads as far as «خرید» — the default list stops at پیشنهاد.
    pol.allowed_stages = ["جدید", "پیگیری", "پیشنهاد", "خرید"] if auto_send else ["جدید", "پیگیری", "پیشنهاد"]
    pol.business_hours_only = False
    pol.hours_start, pol.hours_end = "08:30", "23:00"
    pol.agent_role = (
        "تو «نیلی» دستیار فروش گل‌وگیاه نیلوفر هستی: فارسی، صمیمی و کوتاه. قیمت و موجودی را "
        "فقط از دانش سازمان بگو؛ نبودش صادقانه بگو هماهنگ می‌کنیم. سفارش سازمانی را به "
        "فاکتور رسمی هدایت کن."
    )[:195]
    pol.system_prompt = (
        "خریدار گل و گیاه آپارتمانی و هدیه است. هدف: پاسخ سریع، فروش، و هدایت سفارش‌های سازمانی."
    )
    pol.fallback_message = "سلام 🌿 پیامت رسید. همکارم همین‌قدر ادامه می‌ده."
    pol.auto_apply_stage = auto_send
    db.flush()
    return pol


def ensure_billing(db, org: Organization) -> CustomerMembership:
    """Active membership: /billing meters, and the only way server-mode AI is allowed."""
    from app.services.phone import normalize_phone_for_storage

    phone = normalize_phone_for_storage(D.ORG_PHONE) or D.ORG_PHONE
    mem = db.query(CustomerMembership).filter(CustomerMembership.phone == phone).first()
    if not mem:
        mem = db.query(CustomerMembership).filter(CustomerMembership.org_id == org.id).first()
    if not mem:
        mem = CustomerMembership(
            phone=phone, holder=D.ORG_OWNER_NAME, org_id=org.id, status="active",
            started_at=utc(120), note="دموی سفر محصول",
        )
        db.add(mem)
        db.flush()
    else:
        mem.org_id = org.id
    if not db.query(MembershipPeriod).filter(MembershipPeriod.membership_id == mem.id).first():
        db.add(MembershipPeriod(
            membership_id=mem.id, phone=phone, status="active",
            period_start=utc(12), period_end=utc(-18),
        ))
    db.flush()
    return mem


def ensure_sprint(db, org: Organization) -> Sprint:
    today = datetime.now(timezone.utc).date()
    spr = db.query(Sprint).filter(Sprint.org_id == org.id).order_by(Sprint.created_at.desc()).first()
    if spr and spr.starts_on <= today <= spr.ends_on:
        return spr
    spr = Sprint(
        org_id=org.id, title="اسپرینت یلدا ۱۴۰۴",
        goal="بستن سفارش‌های سازمانی و ارسال ست‌های یلدا پیش از ۲۵ آذر",
        starts_on=today - timedelta(days=12), ends_on=today + timedelta(days=18),
    )
    db.add(spr)
    db.flush()
    return spr


# ── rows ─────────────────────────────────────────────────────────────────────
def add_lead(db, org, *, name, phone, stage="جدید", city="", hours_ago=0.0, days_ago=0.0,
             tags=None, score=0.0, assignee=None, source="whatsapp", notes="", ai_meta=None,
             chat_type="pv", created=None) -> Lead:
    when = created or utc(days_ago, hours_ago)
    lead = Lead(
        org_id=org.id,
        name=name,
        phone=phone,
        external_chat_id=wa_jid(phone),
        source_channel=source,
        chat_type=chat_type,
        city=city,
        stage=stage,
        tags=tags or [],
        notes=notes,
        lead_score=score,
        assignee_id=assignee,
        ai_meta=ai_meta or {},
        created_at=when,
        last_message_at=when,
        updated_at=when,
        board_order=next_order(),
    )
    db.add(lead)
    db.flush()
    return lead


def link_lead(db, org, acc, lead) -> None:
    if db.query(LeadAccountLink).filter(
        LeadAccountLink.lead_id == lead.id, LeadAccountLink.account_id == acc.id
    ).first():
        return
    # one chat per (account, external id) and per (account, display name): duplicated
    # contacts stay unlinked on purpose — that is exactly what the dedupe screen shows
    for col, val in ((LeadAccountLink.external_chat_id, lead.external_chat_id),
                     (LeadAccountLink.chat_name, lead.name or lead.phone)):
        if not val:
            continue
        if db.query(LeadAccountLink).filter(
            LeadAccountLink.org_id == org.id, LeadAccountLink.account_id == acc.id, col == val
        ).first():
            return
    db.add(LeadAccountLink(
        org_id=org.id, lead_id=lead.id, account_id=acc.id,
        chat_name=lead.name or lead.phone, external_chat_id=lead.external_chat_id,
    ))
    db.flush()


def add_msg(db, org, account, lead, *, direction, body, sender=None, hours_ago=0.0, days_ago=0.0,
            source=Message.SOURCE_CHANNEL, media_type="text", status="", created=None,
            agent=None) -> Message:
    when = created or utc(days_ago, hours_ago)
    msg = Message(
        org_id=org.id,
        account_id=account.id,
        lead_id=lead.id,
        direction=MessageDirection(direction),
        sender_type=SenderType(sender or ("customer" if direction == "inbound" else "agent")),
        agent_id=agent.id if (direction == "outbound" and agent) else None,
        body=body,
        media_type=media_type or "text",
        delivery_status=status,
        source=source,
        wa_message_id=f"{MARKER}-demo-chat-{lead.id[:8]}-{next_order():05d}",
        created_at=when,
    )
    db.add(msg)
    lead.last_message_at = when
    lead.updated_at = when
    db.add(lead)
    return msg


def add_job(db, org, account, lead, body, *, sender_type=SenderType.agent,
            status=OutboundStatus.sent, created=None):
    job = OutboundJob(
        org_id=org.id, account_id=account.id, lead_id=lead.id, target_name=lead.name,
        target_jid=lead.external_chat_id or wa_jid(lead.phone), body=body,
        sender_type=sender_type, status=status,
        created_at=created or utc(0),
    )
    db.add(job)
    return job


def add_event(db, org, lead, etype, payload=None, *, created=None) -> None:
    db.add(AiEvent(
        org_id=org.id, lead_id=lead.id if lead else None, event_type=etype,
        payload=payload or {}, created_at=created or utc(0),
    ))


def _pending(db, org) -> int:
    """Threads whose latest message was never answered."""
    pending = 0
    for (lead_id,) in db.query(Message.lead_id).filter(Message.org_id == org.id).distinct().all():
        last = (
            db.query(Message)
            .filter(Message.org_id == org.id, Message.lead_id == lead_id)
            .order_by(Message.created_at.desc())
            .first()
        )
        if last and last.direction == MessageDirection.inbound:
            pending += 1
    return pending


# ── stage 1 · the messy morning ──────────────────────────────────────────────
def stage_mess(db) -> None:
    org = ensure_org(db)
    ensure_users(db)
    acc = ensure_channel(db, org)
    ensure_policy(db, org, auto_send=False)

    made = 0
    for row in D.MESSY_THREADS:
        lead = db.query(Lead).filter(Lead.org_id == org.id, Lead.phone == row["phone"]).first()
        if not lead:
            lead = add_lead(
                db, org, name=row["name"], phone=row["phone"], city=row.get("city", ""),
                hours_ago=row["hours_ago"],
            )
            made += 1
        link_lead(db, org, acc, lead)
        if db.query(Message).filter(Message.lead_id == lead.id).count():
            continue
        for i, line in enumerate(row["lines"]):
            add_msg(
                db, org, acc, lead, direction="inbound", body=line,
                hours_ago=row["hours_ago"] - i * 0.35,
                media_type="text" if not line.startswith("[") else "image",
            )

    dup_src = db.query(Lead).filter(Lead.org_id == org.id, Lead.phone == D.DUPLICATE_OF).first()
    dup = (
        db.query(Lead)
        .filter(Lead.org_id == org.id, Lead.phone == D.DUPLICATE_OF, Lead.name != dup_src.name)
        .first()
        if dup_src
        else None
    )
    if dup_src and not dup:
        dup = add_lead(db, org, name="۰۹۱۲۱۱۱۳۳۰۴ (۲)", phone=D.DUPLICATE_OF, hours_ago=20)
        add_msg(db, org, acc, dup, direction="inbound", body="سلام، همون پوتوس رو می‌خوام", hours_ago=20)

    for phone, body, hours in [
        ("09121113321", "[پیام صوتی]", 22),
        ("09121113322", "[تصویر]", 14),
        ("09121113323", "سلام، سفارشم کجاست؟", 9),
        ("09121113324", "قیمت ست هدیه یلدا؟", 6),
        ("09121113325", "سلام وقتتون بخیر 🌱", 4),
    ]:
        lead = db.query(Lead).filter(Lead.org_id == org.id, Lead.phone == phone).first()
        if not lead:
            lead = add_lead(db, org, name=phone, phone=phone, hours_ago=hours)
            add_msg(db, org, acc, lead, direction="inbound", body=body, hours_ago=hours,
                    media_type="audio" if "صوتی" in body else ("image" if "تصویر" in body else "text"))
        link_lead(db, org, acc, lead)

    # two old human replies, one of them a wrong price — the pain of chapter 1
    wrong = db.query(Lead).filter(Lead.org_id == org.id, Lead.phone == "09121113304").first()
    if wrong and not db.query(Message).filter(
        Message.lead_id == wrong.id, Message.direction == MessageDirection.outbound
    ).first():
        sara = db.query(User).filter(User.phone == D.ORG_PHONE).first()
        add_msg(db, org, acc, wrong, direction="outbound", body="سلام، ۳۵۰ تومن هست 🌿",
                hours_ago=40, sender="agent", agent=sara, source=Message.SOURCE_APP, status="read")
        add_job(db, org, acc, wrong, "سلام، ۳۵۰ تومن هست 🌿", created=utc(0, 40))
        add_msg(db, org, acc, wrong, direction="inbound", body="پس چرا تو سایت ۳۲۰ نوشته؟",
                hours_ago=39.4)
        add_msg(db, org, acc, wrong, direction="inbound", body="هر جا یه عدد میگید 😕", hours_ago=39.2)

    db.commit()
    stage_fixup(db)
    print(f"stage1: +{made} messy leads, pending_threads={_pending(db, org)}")


def stage_fixup(db) -> None:
    """Brings rows created before the current conventions up to screen standard."""
    org = org_row(db)
    acc = db.query(ChannelAccount).filter(
        ChannelAccount.org_id == org.id, ChannelAccount.channel == ChannelType.whatsapp
    ).first()
    leads = db.query(Lead).filter(Lead.org_id == org.id).all()
    fixed = 0
    for lead in leads:
        before = db.query(LeadAccountLink).filter(
            LeadAccountLink.lead_id == lead.id, LeadAccountLink.account_id == acc.id
        ).first()
        link_lead(db, org, acc, lead)
        fixed += 0 if before else 1
    rows = db.query(Message).filter(
        Message.org_id == org.id, ~Message.wa_message_id.like("%demo-chat-%")
    ).all()
    for m in rows:
        m.wa_message_id = f"{MARKER}-demo-chat-{(m.lead_id or '')[:8]}-{next_order():05d}"
        fixed += 1
    db.commit()
    print(f"fix: {fixed} rows repaired, {len(leads)} leads linked")


# ── stage 2 · teaching the system ────────────────────────────────────────────
def stage_knowledge(db) -> None:
    """Queue the Excel price list and the care-guide URL on the real import pipeline."""
    org = org_row(db)
    _ensure_xlsx_job(db, org)
    _ensure_web_job(db, org)
    db.commit()
    for j in db.query(KnowledgeWebJob).filter(KnowledgeWebJob.org_id == org.id).all():
        print(f"stage3: job {j.kind} {j.status} {(j.filename or j.url)[:48]}")


def _ensure_xlsx_job(db, org) -> None:
    if db.query(KnowledgeWebJob).filter(
        KnowledgeWebJob.org_id == org.id, KnowledgeWebJob.kind == "excel"
    ).first():
        return
    import io

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "قیمت‌ها"
    ws.append(["محصول", "دسته", "قیمت (تومان)", "موجودی"])
    for row in D.PRICE_SHEET:
        ws.append(list(row))
    care = wb.create_sheet("راهنمای نگهداری")
    care.append(["نکته", ""])
    for line in D.CARE_NOTES:
        care.append([line, ""])
    buf = io.BytesIO()
    wb.save(buf)
    db.add(
        KnowledgeWebJob(
            org_id=org.id, kind="excel", filename="لیست-قیمت-نیلوفر.xlsx",
            file_data=buf.getvalue(), title="لیست قیمت نیلوفر", sync_enabled=False,
        )
    )
    db.flush()


def _ensure_web_job(db, org) -> None:
    if db.query(KnowledgeWebJob).filter(
        KnowledgeWebJob.org_id == org.id, KnowledgeWebJob.kind == "web"
    ).first():
        return
    db.add(
        KnowledgeWebJob(
            org_id=org.id, kind="web", url=D.KB_WEB_URL, title=D.KB_WEB_TITLE,
            sync_enabled=True, interval_hours=24,
        )
    )
    db.flush()


def stage_profile(db) -> None:
    from app.models import OrgCoachProfile

    org = org_row(db)
    prof = db.query(OrgCoachProfile).filter(OrgCoachProfile.org_id == org.id).first()
    if not prof:
        prof = OrgCoachProfile(org_id=org.id)
        db.add(prof)
    prof.niche = "فروش آنلاین گل، گیاه آپارتمانی و گلدان — تهران و ارسال شهرستان"[:120]
    prof.audience = "خریداران هدیه، دکور خانه و دفتر، و مدیران داخلی شرکت‌ها برای هدایای سازمانی"
    prof.tone = "صمیمی، کوتاه، محترمانه"[:40]
    prof.goals = ["کاهش زمان پاسخ به زیر ۵ دقیقه", "فصل یلدا: فروش ۳ برابر", "سفارش‌های سازمانی"]
    prof.offers = (
        "ارسال رایگان تهران برای سفارش بالای ۲ میلیون، بسته هدیه یلدا با کارت دست‌نویس، "
        "تخفیف پلکانی برای سفارش سازمانی"
    )
    prof.banned_phrases = "تخفیف فوری، آخرین موجودی، تضمیماً"
    prof.wizard_completed = True
    prof.onboarding_state = {"step": "done", "completed_at": utc(2).isoformat()}
    db.commit()
    print("stage2: coach profile completed")


# ── stage 4 · the first autonomous replies (live worker + live model) ─────────
def stage_pilot(db) -> None:
    org = org_row(db)
    acc = ensure_channel(db, org)
    ensure_billing(db, org)
    ensure_sprint(db, org)
    ensure_policy(db, org, auto_send=True)

    from app.services.queue import enqueue

    queued = 0
    for key in ("price", "b2b", "care"):
        spec = D.AI_SHOWCASE[key]
        lead = db.query(Lead).filter(Lead.org_id == org.id, Lead.phone == spec["phone"]).first()
        if not lead:
            lead = add_lead(db, org, name=spec["name"], phone=spec["phone"], city="تهران",
                            hours_ago=spec["at_hours_ago"])
            add_msg(db, org, acc, lead, direction="inbound", body=spec["inbound"],
                    hours_ago=spec["at_hours_ago"])
            db.commit()
        link_lead(db, org, acc, lead)
        msg = (
            db.query(Message)
            .filter(Message.lead_id == lead.id, Message.direction == MessageDirection.inbound)
            .order_by(Message.created_at.desc())
            .first()
        )
        if not msg:
            continue
        already = db.query(Message).filter(
            Message.lead_id == lead.id, Message.direction == MessageDirection.outbound
        ).count()
        if already:
            continue
        enqueue("auto_reply", {
            "org_id": org.id, "lead_id": lead.id, "message_id": msg.id,
            "trace_id": f"journey-{key}", "chat_type": "pv", "group_id": "",
            "external_chat_id": lead.external_chat_id,
        })
        enqueue("lead_enrich", {
            "org_id": org.id, "lead_id": lead.id, "message_id": msg.id, "body": msg.body,
        })
        queued += 1

    # one genuinely quiet night shift: 01:42, nobody awake, the answer still went out
    night = D.AI_SHOWCASE["night"]
    if not db.query(Lead).filter(Lead.org_id == org.id, Lead.phone == night["phone"]).first():
        when = tehran_at(night["at_local"])
        lead = add_lead(db, org, name=night["name"], phone=night["phone"], city="تهران",
                        created=when)
        link_lead(db, org, acc, lead)
        add_msg(db, org, acc, lead, direction="inbound", body=night["inbound"], created=when)
        reply = ("سلام 🌿 بله، سفارش‌های امشب تا ساعت ۱۰ صبح فردا با پیک تهرانی تحویل داده می‌شن. "
                 "بسته هدیه یلدا موجوده؛ اگر الان تأیید کنید اسمتون رو در نوبت فردا ثبت می‌کنم.")
        # the shop's own policy blocks sends outside 08:30–23:00, so the honest night story is:
        # the bot reads it, holds the answer, and ships it the first minute of business hours.
        morning = tehran_at("08:31")
        add_event(db, org, lead, "auto_reply_skip", {"reason": "outside_hours"},
                  created=when + timedelta(minutes=1))
        add_msg(db, org, acc, lead, direction="outbound", body=reply, sender="ai",
                created=morning, source=Message.SOURCE_APP, status="read")
        add_job(db, org, acc, lead, reply, sender_type=SenderType.ai, created=morning)
        add_event(db, org, lead, "auto_reply_queued",
                  {"confidence": 0.81, "provider": "openai_compatible"}, created=morning)
        add_event(db, org, lead, "auto_reply", {"chars": len(reply), "confidence": 0.81},
                  created=morning + timedelta(seconds=20))
        db.commit()

    db.commit()
    print(f"stage4: auto_send on, {queued} threads handed to the live worker")



def stage_compare(db) -> None:
    """Replays one still-unanswered B2B question through the live worker.

    Feeds the before/after slider in Journey.html: the same thread, shot once with no
    reply and once after the real pipeline answers it.
    """
    org = org_row(db)
    acc = ensure_channel(db, org)
    from app.services.queue import enqueue

    lead = (
        db.query(Lead)
        .filter(Lead.org_id == org.id, Lead.name == (sys.argv[2] if len(sys.argv) > 2 else "کافه کتاب ماه"))
        .first()
    )
    if not lead:
        raise SystemExit("compare stage: lead not found")
    link_lead(db, org, acc, lead)
    msg = (
        db.query(Message)
        .filter(Message.lead_id == lead.id, Message.direction == MessageDirection.inbound)
        .order_by(Message.created_at.desc())
        .first()
    )
    enqueue("lead_enrich", {"org_id": org.id, "lead_id": lead.id,
                            "message_id": msg.id, "body": msg.body})
    enqueue("auto_reply", {"org_id": org.id, "lead_id": lead.id, "message_id": msg.id,
                           "trace_id": "journey-compare", "chat_type": "pv", "group_id": "",
                           "external_chat_id": lead.external_chat_id})
    db.commit()
    print(f"stage compare: queued live reply for {lead.name} ({lead.phone})")


def stage_handoff(db) -> None:
    """One genuinely risky conversation, handed to the live worker to decide about."""
    org = org_row(db)
    acc = ensure_channel(db, org)
    from app.services.queue import enqueue

    spec = {"name": "سهیلا مرادیان", "phone": "09121113345",
            "inbound": ("سفارش دیشب شکسته رسیده! گلدان سرامیکی ترک داشته. امروز جبران نکنید "
                        "رسماً شکایت می‌کنم و تو همه جا می‌نویسم. می‌خوام با مسئول صحبت کنم.")}
    lead = db.query(Lead).filter(Lead.org_id == org.id, Lead.phone == spec["phone"]).first()
    if not lead:
        lead = add_lead(db, org, name=spec["name"], phone=spec["phone"], city="تهران", hours_ago=0.3)
        add_msg(db, org, acc, lead, direction="inbound", body=spec["inbound"], hours_ago=0.3)
        db.commit()
    link_lead(db, org, acc, lead)
    msg = (
        db.query(Message)
        .filter(Message.lead_id == lead.id, Message.direction == MessageDirection.inbound)
        .order_by(Message.created_at.desc())
        .first()
    )
    enqueue("lead_enrich", {"org_id": org.id, "lead_id": lead.id,
                            "message_id": msg.id, "body": msg.body})
    enqueue("auto_reply", {"org_id": org.id, "lead_id": lead.id, "message_id": msg.id,
                           "trace_id": "journey-risk", "chat_type": "pv", "group_id": "",
                           "external_chat_id": lead.external_chat_id})
    db.commit()
    print(f"stage handoff: risk thread queued for lead {lead.name}")



def stage_night(db) -> None:
    """Rewrites the 01:42 thread into the policy-honest sequence (hold → send at 08:31)."""
    org = org_row(db)
    night = D.AI_SHOWCASE["night"]
    lead = db.query(Lead).filter(Lead.org_id == org.id, Lead.phone == night["phone"]).first()
    if not lead:
        print("stage night: no night lead yet (run stage 4 first)")
        return
    when = tehran_at(night["at_local"])
    morning = tehran_at("08:31")
    for m in db.query(Message).filter(Message.lead_id == lead.id,
                                      Message.direction == MessageDirection.inbound).all():
        m.created_at = when
    for m in db.query(Message).filter(Message.lead_id == lead.id,
                                      Message.direction == MessageDirection.outbound).all():
        m.created_at = morning
        m.delivery_status = "read"
    for j in db.query(OutboundJob).filter(OutboundJob.org_id == org.id,
                                          OutboundJob.lead_id == lead.id).all():
        j.created_at = morning
    db.query(AiEvent).filter(AiEvent.org_id == org.id, AiEvent.lead_id == lead.id).delete()
    add_event(db, org, lead, "auto_reply_skip", {"reason": "outside_hours"},
              created=when + timedelta(minutes=1))
    add_event(db, org, lead, "auto_reply_queued",
              {"confidence": 0.81, "provider": "openai_compatible"}, created=morning)
    add_event(db, org, lead, "auto_reply", {"chars": 148, "confidence": 0.81},
              created=morning + timedelta(seconds=20))
    db.commit()
    print("stage night: held overnight, sent 08:31")



def stage_settle(db) -> None:
    """Marks the AI turns the worker produced as delivered/read, like a real device ack."""
    org = org_row(db)
    out = (
        db.query(Message)
        .filter(Message.org_id == org.id, Message.direction == MessageDirection.outbound)
        .order_by(Message.created_at.asc())
        .all()
    )
    n = len(out)
    for i, m in enumerate(out):
        age = (datetime.utcnow() - m.created_at).total_seconds()
        if age < 120:
            m.delivery_status = "sent"
        elif age < 3600:
            m.delivery_status = "delivered"
        elif i < n - 2:
            m.delivery_status = "read"
        m.source = m.source or Message.SOURCE_APP
    jobs = db.query(OutboundJob).filter(
        OutboundJob.org_id == org.id, OutboundJob.status == OutboundStatus.queued
    ).all()
    for job in jobs:
        job.status = OutboundStatus.sent
    db.commit()
    ai = db.query(Message).filter(
        Message.org_id == org.id, Message.sender_type == SenderType.ai
    ).count()
    print(f"settle: {n} outbound rows acked, {ai} AI messages on screen")


# ── stage 5 · forty days of history, so growth is visible ────────────────────
def stage_growth(db) -> None:
    org = org_row(db)
    if db.query(Lead).filter(Lead.org_id == org.id).count() > 120:
        print("stage5: history already seeded")
        return
    _, owner, staff = team(db)
    users = db.query(User).join(Membership, Membership.user_id == User.id).filter(
        Membership.org_id == org.id
    ).all()
    acc = db.query(ChannelAccount).filter(
        ChannelAccount.org_id == org.id, ChannelAccount.channel == ChannelType.whatsapp
    ).first()
    existing_phones = {p for (p,) in db.query(Lead.phone).filter(Lead.org_id == org.id).all() if p}

    n = 0
    for i in range(190):
        day = 39 - int(i / 5)                     # ~5 leads/day, newest last
        phone = f"0912{D.RNG.randint(2000000, 8999999)}"
        if phone in existing_phones:
            continue
        existing_phones.add(phone)
        # later weeks run warmer: the agent kept the funnel moving
        roll = D.RNG.random()
        if day > 24:
            stage = "جدید" if roll < 0.34 else "پیگیری" if roll < 0.58 else "پیشنهاد" if roll < 0.74 else "خرید" if roll < 0.90 else "بسته"
        elif day > 9:
            stage = "جدید" if roll < 0.30 else "پیگیری" if roll < 0.55 else "پیشنهاد" if roll < 0.70 else "خرید" if roll < 0.85 else "بسته"
        else:
            stage = "جدید" if roll < 0.45 else "پیگیری" if roll < 0.62 else "پیشنهاد" if roll < 0.72 else "خرید" if roll < 0.80 else "بسته"
        won = stage in ("خرید", "بسته")
        lost = stage == "بسته" and D.RNG.random() < 0.35
        score = 0 if lost else D.RNG.randint(58, 96) if won else D.RNG.randint(28, 74)
        tags = D.RNG.sample(D.WON_TAGS if won else D.OPEN_TAGS, k=D.RNG.randint(1, 2))
        deal = D.RNG.choice(list(D.DEAL_WORTH.values())) * D.RNG.randint(1, 3) if won else 0
        first_line = D.RNG.randint(1, 12)
        created = utc(day, first_line)
        lead = add_lead(
            db, org, name=D.lead_name(i), phone=phone, stage=stage,
            city=D.RNG.choice(D.CITIES), tags=tags, score=score,
            assignee=D.RNG.choice(staff).id if D.RNG.random() < 0.75 else owner.id,
            source=D.RNG.choice(["whatsapp", "whatsapp", "whatsapp", "divar", "bale"]),
            created=created,
            ai_meta={
                "sentiment": "negative" if lost else "positive" if won else "neutral",
                "suggested_stage": stage,
                "confidence": round(D.RNG.uniform(0.55, 0.94), 2),
                "buying_intent": D.RNG.randint(65, 95) if won else D.RNG.randint(20, 60),
                "last_enriched_at": utc(day * 0.6).isoformat(),
                "last_message_id": "",
                "escalation": bool(lost and D.RNG.random() < 0.5),
                "deal_toman": deal,
                "memory": {"summary": D.RNG.choice(D.INTENTS), "updated_at": utc(day * 0.6).isoformat()},
            },
        )
        lead.bot_paused = bool(lead.ai_meta["escalation"])
        link_lead(db, org, acc, lead)

        lines = _history_lines(lead, won, lost)
        last = created
        for j, (direction, body, sender) in enumerate(lines):
            when = created + timedelta(hours=0.4 * j + j * j * 0.25)
            last = when
            msg = add_msg(
                db, org, acc, lead, direction=direction, body=body, sender=sender,
                created=when,
                source=Message.SOURCE_APP if direction == "outbound" else Message.SOURCE_CHANNEL,
                status="read" if direction == "outbound" else "",
                agent=None if sender == "ai" else D.RNG.choice(users),
            )
            lead.ai_meta["last_message_id"] = msg.id
            if direction == "outbound":
                add_job(db, org, acc, lead, body,
                        sender_type=SenderType(sender or "agent"), created=when)
        lead.updated_at = last
        db.add(lead)
        n += 1

        # the ledger: what the agent actually did, inside the dashboard's 7-day window
        recent = day <= 6
        if D.RNG.random() < 0.45:
            add_event(db, org, lead, "lead_enriched", {
                "tags_added": tags, "lead_score": score, "suggested_stage": stage,
                "stage_applied": True, "buying_intent": lead.ai_meta["buying_intent"],
                "confidence": lead.ai_meta["confidence"],
            }, created=last + timedelta(minutes=2))
        if D.RNG.random() < 0.6:
            add_event(db, org, lead, "auto_reply", {
                "chars": D.RNG.randint(90, 420), "confidence": round(D.RNG.uniform(0.6, 0.95), 2),
            }, created=last + timedelta(minutes=1))
        if D.RNG.random() < 0.4:
            add_event(db, org, lead, "auto_reply_queued", {
                "confidence": round(D.RNG.uniform(0.6, 0.95), 2), "provider": "openai_compatible",
            }, created=last + timedelta(minutes=1))
        if lead.ai_meta["escalation"]:
            add_event(db, org, lead, "lead_escalated", {
                "bot_paused": True, "sentiment": "negative",
            }, created=last + timedelta(minutes=4))
        if D.RNG.random() < 0.12:
            add_event(db, org, lead, "auto_reply_skip", {
                "reason": "below_min_confidence",
                "confidence": round(D.RNG.uniform(0.2, 0.45), 2), "min_confidence": 0.5,
            }, created=last + timedelta(minutes=3))
        if recent and D.RNG.random() < 0.10:
            add_event(db, org, lead, "ai_suggest_shown", {
                "stage": stage, "confidence": lead.ai_meta["confidence"],
            }, created=last + timedelta(minutes=6))
            if D.RNG.random() < 0.7:
                add_event(db, org, lead, "ai_suggest_accepted", {"stage": stage},
                          created=last + timedelta(minutes=8))
        if recent and D.RNG.random() < 0.15:
            add_event(db, org, lead, "follow_up_queued", {"step": 1}, created=last + timedelta(hours=2))
    db.commit()
    print(f"stage5: +{n} historical leads over 40 days")


def _history_lines(lead: Lead, won: bool, lost: bool) -> list[tuple[str, str, str]]:
    intent = D.RNG.choice(D.INTENTS)
    price = lead.ai_meta.get("deal_toman") or D.RNG.choice(list(D.DEAL_WORTH.values()))
    shown = f"{price - price % 10000:,}".replace(",", "٬")
    out: list[tuple[str, str, str]] = [
        ("inbound", f"سلام، {intent} رو دارید؟", "customer"),
        ("outbound", f"سلام 🌿 بله موجوده. {shown} تومان، ارسال تهران یک‌روزکاری.", "ai"),
        ("inbound", "ممنون، چطور سفارش بدم؟", "customer"),
    ]
    if won:
        out += [
            ("outbound", "لینک ثبت سفارش رو براتون می‌فرستم — فقط آدرس و شماره رو پر کنید 🌱", "ai"),
            ("inbound", "ثبت کردم، پرداخت هم انجام شد ✅", "customer"),
            ("outbound", "سفارشتون تأیید شد. فردا بین ۱۰ تا ۱۴ تحویل می‌گیرید 🌿", "agent"),
        ]
    elif lost:
        out += [
            ("outbound", "اگر هنوز تمایل دارید، همین هفته ارسالش می‌کنیم 🌱", "ai"),
            ("inbound", D.RNG.choice(["نه ممنون، از جای دیگه گرفتم", "فعلاً بی‌خیال 🙏"]), "customer"),
        ]
    else:
        out += [("inbound", D.RNG.choice(["فکر می‌کنم، بعداً پیام میدم", "قیمتش یه‌کم بالاست",
                                          "الان وقت ندارم 🙏"]), "customer")]
    return out


def stage_invoices(db) -> None:
    """What the shop pays Bidar — the /billing history (rial, like every Payment row)."""
    org = org_row(db)
    _, owner, _ = team(db)
    if db.query(Payment).filter(Payment.org_id == org.id).count():
        print("invoices already seeded")
        return
    specs = [
        ("software_lifetime", "software", 50_000_000, "paid", 118),
        ("membership_monthly", "membership", 20_000_000, "paid", 90),
        ("membership_monthly", "renew", 20_000_000, "paid", 60),
        ("membership_monthly", "renew", 20_000_000, "failed", 30),
        ("membership_monthly", "renew", 20_000_000, "paid", 29),
        ("membership_monthly", "renew", 20_000_000, "paid", 0.4),
    ]
    for plan, purpose, amount, status_, day in specs:
        when = utc(day)
        db.add(Payment(
            org_id=org.id, user_id=owner.id, purpose=purpose, plan=plan,
            product_type="membership" if plan == "membership_monthly" else "software",
            amount_irr=amount, provider="zibal",
            track_id=f"NL{D.RNG.randint(10**9, 10**10 - 1)}",
            ref_number=f"{'INV' if status_ == 'paid' else 'FAIL'}-{1404 if day > 30 else 1405}-{D.RNG.randint(1000, 9999)}",
            status=status_, created_at=when, paid_at=when + timedelta(minutes=2) if status_ == "paid" else None,
        ))
    mem = ensure_billing(db, org)
    period = db.query(MembershipPeriod).filter(MembershipPeriod.membership_id == mem.id).first()
    for _ in range(38):
        db.add(AiUsageEvent(
            org_id=org.id, user_id=owner.id, phone=mem.phone, membership_id=mem.id,
            mode="server", billing_scope="platform", source="auto_reply",
            provider="openai_compatible", model="glm-4.5-air:free", success=True,
            duration_ms=D.RNG.randint(900, 4200),
            created_at=period.period_start
            + timedelta(seconds=D.RNG.randint(0, int((datetime.utcnow() - period.period_start).total_seconds()))),
        ))
    db.commit()
    print("stage: 6 invoices + 38 server-AI usage rows")


# ── stage 6 · the operating loop: pipeline, tasks, campaigns ─────────────────
def stage_loop(db) -> None:
    org = org_row(db)
    users, owner, staff = team(db)
    acc = db.query(ChannelAccount).filter(
        ChannelAccount.org_id == org.id, ChannelAccount.channel == ChannelType.whatsapp
    ).first()
    divar = ensure_channel(db, org, channel="divar")
    bale = ensure_channel(db, org, channel="bale")
    leads = db.query(Lead).filter(Lead.org_id == org.id).all()

    # 1) the messy morning threads, now scored/tagged/staged by the agent
    targets = {
        "09121113305": (["high_intent", "qualified"], "پیگیری", 88),
        "09121113309": (["high_intent", "info_seeking"], "پیشنهاد", 81),
        "09121113308": (["follow_up", "price_sensitive"], "خرید", 76),
        "09121113312": (["price_sensitive", "ready_to_buy"], "پیگیری", 64),
        "09121113301": (["info_seeking"], "پیگیری", 72),
        "09121113315": (["high_intent", "qualified"], "پیشنهاد", 78),
        "09121113313": (["ready_to_buy"], "خرید", 69),
        "09121113303": (["complaint", "churn_risk"], "پیگیری", 41),
        "09121113328": (["high_intent", "qualified"], "پیشنهاد", 84),
        "09121113320": (["high_intent"], "پیگیری", 74),
    }
    messy = [l for l in leads if not (l.tags or [])]
    for lead in messy:
        tags, stage, score = targets.get(
            lead.phone,
            (D.RNG.sample(D.OPEN_TAGS, k=1), D.RNG.choice(["پیگیری", "پیشنهاد", "جدید"]),
             D.RNG.randint(35, 68)),
        )
        lead.tags = tags
        lead.stage = stage
        lead.lead_score = score
        lead.assignee_id = D.RNG.choice(staff).id if staff and D.RNG.random() < 0.7 else owner.id
        lead.ai_meta = {
            "sentiment": "negative" if "complaint" in tags else "positive" if score > 70 else "neutral",
            "suggested_stage": stage,
            "confidence": round(min(0.95, score / 100 + 0.05), 2),
            "buying_intent": score,
            "last_enriched_at": utc(0, 6).isoformat(),
            "last_message_id": "",
            "escalation": "complaint" in tags or "churn_risk" in tags,
            "memory": {"summary": D.RNG.choice(D.INTENTS), "updated_at": utc(0, 6).isoformat()},
        }
        lead.bot_paused = lead.ai_meta["escalation"]
        db.add(lead)
        last = (
            db.query(Message)
            .filter(Message.lead_id == lead.id)
            .order_by(Message.created_at.desc())
            .first()
        )
        if last:
            lead.ai_meta["last_message_id"] = last.id
        add_event(db, org, lead, "lead_enriched", {
            "tags_added": tags, "lead_score": score, "suggested_stage": stage,
            "stage_applied": True, "buying_intent": score, "confidence": lead.ai_meta["confidence"],
        }, created=utc(0, D.RNG.uniform(1, 9)))
        if lead.bot_paused:
            add_event(db, org, lead, "lead_escalated", {"bot_paused": True, "sentiment": "negative"},
                      created=utc(0, D.RNG.uniform(1, 6)))
    db.flush()

    # 2) the work the agent wrote down for the team
    sprint = ensure_sprint(db, org)
    if db.query(Task).filter(Task.org_id == org.id).count() < len(D.TASK_SPECS):
        by_phone = {l.phone: l for l in leads}
        for idx, (title, tag, source, due_days, status_, priority, phone) in enumerate(D.TASK_SPECS):
            lead = by_phone.get(phone or "")
            last_msg = None
            if lead:
                last_msg = (
                    db.query(Message)
                    .filter(Message.lead_id == lead.id, Message.direction == MessageDirection.inbound)
                    .order_by(Message.created_at.desc())
                    .first()
                )
            made = utc(due_days + D.RNG.uniform(0.2, 1.5))
            task = Task(
                org_id=org.id, lead_id=lead.id if lead else None, sprint_id=sprint.id,
                title=title,
                message=(f"خلاصه مکالمه توسط هوش مصنوعی : {lead.name or lead.phone} — "
                         f"{D.RNG.choice(D.INTENTS)}.\nاقدام پیشنهادی: {title}")
                if source == "ai" else title,
                assignee_id=(lead.assignee_id or owner.id) if lead else D.RNG.choice(
                    [owner.id] + [u.id for u in staff]),
                created_by_id=None if source == "ai" else owner.id,
                due_at=utc(-due_days) if source != "manual" else utc(-due_days),
                status=TaskStatus(status_), board_order=next_order(),
                source=source,
                source_message_id=(last_msg.id if (source == "ai" and last_msg) else
                                   ("setup:whatsapp" if source == "system" else "")),
                tags=[tag], priority=priority, story_points=D.RNG.choice([0.5, 1, 2, 3]),
                created_at=made, updated_at=made,
            )
            db.add(task)
        db.flush()

    # 3) campaigns that ran on their own
    for spec in D.CAMPAIGNS:
        camp = db.query(Campaign).filter(
            Campaign.org_id == org.id, Campaign.name == spec["name"]
        ).first()
        if camp:
            continue
        started = utc(D.RNG.uniform(8, 11))
        camp = Campaign(
            org_id=org.id, name=spec["name"], status="running", segment_json=spec["segment"],
            message_template=spec["message"], channel_account_id=acc.id, created_by_id=owner.id,
            started_at=started, created_at=started - timedelta(hours=5),
        )
        db.add(camp)
        db.flush()
        pool = [l for l in leads
                if set(l.tags or []) & set(spec["segment"]["tags"])
                and l.stage in spec["segment"]["stages"]
                and (l.lead_score or 0) >= spec["segment"]["min_score"]]
        for lead in pool[:140]:
            roll = D.RNG.random()
            status_ = "sent" if roll < 0.86 else ("failed" if roll < 0.95 else "skipped")
            when = started + timedelta(hours=D.RNG.uniform(0.2, 40))
            db.add(CampaignSend(
                org_id=org.id, campaign_id=camp.id, lead_id=lead.id, status=status_,
                error="" if status_ == "sent" else D.RNG.choice(
                    ["شماره روی واتساپ فعال نیست", "محدودیت ارسال دستگاه"],
                ) if status_ == "failed" else "خارج از بازهٔ مجاز",
                created_at=when, updated_at=when,
            ))
            if status_ == "sent":
                add_msg(db, org, acc, lead, direction="outbound", body=spec["message"],
                        sender="system", created=when, source=Message.SOURCE_APP,
                        status="read" if D.RNG.random() < 0.7 else "delivered")
                add_event(db, org, lead, "auto_reply", {"chars": len(spec["message"]),
                          "campaign": camp.id}, created=when + timedelta(seconds=30))
                if D.RNG.random() < 0.4:
                    add_msg(db, org, acc, lead, direction="inbound",
                            body=D.RNG.choice(["قیمت نهایی چنده؟", "بله بفرستید 🙏",
                                              "فردا صبح می‌رسم سفارش بدم", "ممنون، بعداً"]),
                            created=when + timedelta(minutes=D.RNG.randint(6, 300)))
    # 3b) growth leads that came from the other marketplaces get their own link
    for lead in leads:
        target = {"divar": divar, "bale": bale}.get(lead.source_channel)
        if target:
            link_lead(db, org, target, lead)
    db.commit()

    # 4) the audit trail the team screen leans on
    for lead in D.RNG.sample(leads, k=min(26, len(leads))):
        db.add(AuditEvent(
            org_id=org.id, user_id=None, event_type="lead_stage_auto",
            message=f"مرحلهٔ «{lead.stage}» برای {lead.name or lead.phone} توسط دستیار اعمال شد",
            meta={"lead_id": lead.id, "stage": lead.stage}, created_at=utc(D.RNG.uniform(0, 12)),
        ))
    db.commit()
    print(f"stage6: tidied {len(messy)} threads, {db.query(Task).filter(Task.org_id == org.id).count()} tasks, "
          f"{db.query(Campaign).filter(Campaign.org_id == org.id).count()} campaigns")


def stage_reindex(db) -> None:
    from app.services import crm_index

    org = org_row(db)
    made = crm_index.reindex_org(db, org.id)
    print(f"reindex: {made}")


def status(db) -> None:
    org = db.query(Organization).filter(Organization.name == ORG_NAME).first()
    if not org:
        print("journey org not found")
        return

    def n(model, **kw):
        q = db.query(func.count(model.id)).filter(model.org_id == org.id)
        for k, v in kw.items():
            q = q.filter(getattr(model, k) == v)
        return q.scalar()

    won = (
        db.query(func.count(Lead.id))
        .filter(Lead.org_id == org.id, Lead.stage.in_(["خرید", "بسته"]))
        .scalar()
    )
    print(
        {
            "org": org.id,
            "leads": n(Lead),
            "messages": n(Message),
            "pending_threads": _pending(db, org),
            "ai_messages": n(Message, sender_type=SenderType.ai),
            "leads_won": won,
            "tasks": n(Task),
            "tasks_ai": n(Task, source="ai"),
            "docs": n(KnowledgeDoc),
            "chunks": n(KnowledgeChunk),
            "jobs": n(KnowledgeWebJob),
            "campaigns": n(Campaign),
            "sends": n(CampaignSend),
            "ai_events": n(AiEvent),
            "payments": n(Payment),
            "crm_index": n(CrmIndexChunk),
            "links": n(LeadAccountLink),
        }
    )


def session_token() -> None:
    """Mint an owner session for the screenshot harness (written to disk, never printed)."""
    import json

    from app.services.security import create_access_token, create_refresh_token

    db = SessionLocal()
    org = db.query(Organization).filter(Organization.name == ORG_NAME).first()
    if not org:
        db.close()
        raise SystemExit("run a stage first")
    membership = (
        db.query(Membership)
        .filter(Membership.org_id == org.id, Membership.role == MemberRole.owner)
        .order_by(Membership.created_at.asc())
        .first()
    )
    if not membership:
        db.close()
        raise SystemExit("no owner membership on the journey org")
    role = str(getattr(membership.role, "value", membership.role))
    token = {
        "access_token": create_access_token(membership.user_id, org.id, role),
        "refresh_token": create_refresh_token(db, membership.user_id),
        "user_id": membership.user_id,
        "org_id": org.id,
        "role": role,
        "is_demo": True,
    }
    db.close()
    path = "/tmp/journey_session.json"
    with open(path, "w") as fh:
        json.dump(token, fh)
    print("session written to", path)


STAGES = {
    "1": stage_mess,
    "2": stage_profile,
    "3": stage_knowledge,
    "4": stage_pilot,
    "5": stage_growth,
    "6": stage_loop,
    "fix": stage_fixup,
    "settle": stage_settle, "handoff": stage_handoff, "night": stage_night,
    "compare": stage_compare,
    "invoices": stage_invoices,
    "reindex": stage_reindex,
    "touch": touch_online,
}


def main() -> None:
    arg = sys.argv[1] if len(sys.argv) > 1 else "status"
    if arg == "status":
        db = SessionLocal()
        status(db)
        db.close()
        return
    if arg == "token":
        session_token()
        return
    fn = STAGES.get(arg)
    if not fn:
        raise SystemExit(f"unknown stage {arg} (available: {', '.join(STAGES)})")
    db = SessionLocal()
    try:
        fn(db)
    finally:
        db.close()


if __name__ == "__main__":
    main()
