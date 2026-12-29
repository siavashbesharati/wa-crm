from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import AuthContext, get_auth
from app.models import (
    ChannelAccount,
    ChannelType,
    Lead,
    LeadAccountLink,
    Message,
    MessageDirection,
    OutboundJob,
    OutboundStatus,
    SenderType,
    User,
)
from app.plans import plan_limits
from app.schemas import (
    MessageIngestIn,
    MessageIngestOut,
    MessageOut,
    OutboundJobOut,
    ProductOutboundIn,
    SendMessageIn,
    WaAgentOut,
    WaAssignIn,
    WaResolveUsernameIn,
)
from app.services.bot_commands import BOT_ACK_START, ack_for_command, parse_bot_command
from app.services.reply_trace import get_trace_events, trace_event
from app.services.queue import enqueue
from app.services.wa_assignment import agent_member_info, apply_wa_assignment, match_org_member

router = APIRouter(prefix="/messages", tags=["messages"])

_PHONE_RE = re.compile(r"^\+?\d{8,15}$")
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.I,
)

# Outbound media / buttons are WhatsApp (baileys) only — other connectors
# send plain text and would silently drop the attachment.
_OUTBOUND_MEDIA_TYPES = {"image", "video", "audio", "document", "sticker"}
_MEDIA_URL_MAX_CHARS = 30_000_000  # ~22 MB binary as base64 data URL

# Edge replays: anything older than this is history, and a live message older than this
# no longer deserves an answer.
EDGE_HISTORY_MAX_AGE_SEC = 1_577_664_000  # five years
EDGE_LIVE_MAX_AGE_SEC = 900


def _sanitize_media_outbound(acc: ChannelAccount, body: SendMessageIn) -> tuple[str, str, str]:
    media_type = (body.media_type or "").strip().lower()
    media_url = (body.media_url or "").strip()
    media_name = (body.media_name or "").strip()[:200]
    if not media_type and not media_url:
        return "", "", ""
    if (acc.connector_type or "") != "baileys":
        raise HTTPException(status_code=400, detail="ارسال رسانه در این کانال فعال نیست")
    if media_type not in _OUTBOUND_MEDIA_TYPES or not media_url.startswith("data:"):
        raise HTTPException(status_code=400, detail="پیوست نامعتبر است")
    if len(media_url) > _MEDIA_URL_MAX_CHARS:
        raise HTTPException(status_code=400, detail="حجم فایل بیش از حد مجاز است (حداکثر ۲۲ مگابایت)")
    return media_type, media_url, media_name


def _sanitize_buttons_outbound(acc: ChannelAccount, body: SendMessageIn) -> str:
    buttons = body.buttons or []
    if not buttons:
        return ""
    if (acc.connector_type or "") != "baileys":
        raise HTTPException(status_code=400, detail="دکمه در این کانال فعال نیست")
    if len(buttons) > 3:
        raise HTTPException(status_code=400, detail="حداکثر ۳ دکمه مجاز است")
    out = []
    for b in buttons:
        btype = (b.type or "").strip().lower()
        label = (b.label or "").strip()[:60]
        value = (b.value or "").strip()
        if not label:
            raise HTTPException(status_code=400, detail="برچسب دکمه الزامی است")
        if btype == "url":
            if not value.lower().startswith(("http://", "https://")):
                raise HTTPException(status_code=400, detail="لینک دکمه نامعتبر است")
        elif btype == "copy":
            value = value[:60]
            if not value:
                raise HTTPException(status_code=400, detail="کد دکمه الزامی است")
        elif btype == "reply":
            value = ""
        else:
            raise HTTPException(status_code=400, detail="نوع دکمه نامعتبر است")
        out.append({"type": btype, "label": label, "value": value})
    return json.dumps(out, ensure_ascii=False)


def _sanitize_product_outbound(acc: ChannelAccount, body: SendMessageIn) -> tuple[str, str]:
    """Validate a catalog product card. Returns (product_json, card_display_body)."""
    p = body.product
    if not p:
        return "", ""
    if (acc.connector_type or "") != "baileys":
        raise HTTPException(status_code=400, detail="کاتالوگ در این کانال فعال نیست")
    if not (p.product_id or "").strip():
        raise HTTPException(status_code=400, detail="شناسه محصول نامعتبر است")
    name = (p.name or "").strip()[:100]
    if not name:
        raise HTTPException(status_code=400, detail="نام محصول الزامی است")
    price = max(0, int(p.price or 0))
    image_url = (p.image_url or "").strip()
    if image_url and not image_url.lower().startswith("https://"):
        raise HTTPException(status_code=400, detail="تصویر محصول نامعتبر است")
    product = {
        "product_id": (p.product_id or "").strip()[:128],
        "name": name,
        "description": (p.description or "").strip()[:200],
        "currency": (p.currency or "").strip()[:8],
        "price": price,
        "image_url": image_url,
        "url": (p.url or "").strip()[:500],
    }
    # Thread card: show name + price (price is ×1000 on the wire)
    price_tag = ""
    if price or product["currency"]:
        amount = price / 1000
        amount_str = f"{amount:,.0f}" if amount == int(amount) else f"{amount:,.2f}"
        price_tag = f" — {amount_str} {product['currency']}".rstrip()
    display = f"{name}{price_tag}"
    if (body.body or "").strip():
        display = f"{body.body.strip()}\n\n{display}"
    return json.dumps(product, ensure_ascii=False), display


def _sanitize_poll_outbound(acc: ChannelAccount, body: SendMessageIn) -> tuple[str, str]:
    """Validate a poll. Returns (poll_json, poll_display_body)."""
    p = body.poll
    if not p:
        return "", ""
    if (acc.connector_type or "") != "baileys":
        raise HTTPException(status_code=400, detail="نظرسنجی در این کانال فعال نیست")
    name = (p.name or "").strip()[:255]
    if not name:
        raise HTTPException(status_code=400, detail="متن نظرسنجی الزامی است")
    options = [(o or "").strip()[:100] for o in (p.options or [])]
    options = [o for o in options if o]
    if len(options) < 2:
        raise HTTPException(status_code=400, detail="حداقل دو گزینه لازم است")
    if len(options) > 12:
        raise HTTPException(status_code=400, detail="حداکثر ۱۲ گزینه مجاز است")
    selectable = min(12, max(1, int(p.selectable_count or 1)))
    selectable = min(selectable, len(options))
    poll = {"name": name, "values": options, "selectable_count": selectable}
    display = f"📊 {name}\n" + "\n".join(f"• {o}" for o in options)
    return json.dumps(poll, ensure_ascii=False), display


_MAPS_COORD_RE = re.compile(
    r"[@q=!3d4d/&?]+(-?\d{1,3}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)"
)


def _coords_from_maps_link(link: str) -> tuple[float, float] | None:
    m = _MAPS_COORD_RE.search(link)
    if not m:
        return None
    try:
        return float(m.group(1)), float(m.group(2))
    except ValueError:
        return None


def _sanitize_location_outbound(acc: ChannelAccount, body: SendMessageIn) -> tuple[str, str]:
    """Validate a map pin (or a location request). Returns (location_json, display_body)."""
    loc = body.location
    if not loc:
        return "", ""
    if (acc.connector_type or "") != "baileys":
        raise HTTPException(status_code=400, detail="موقعیت در این کانال فعال نیست")
    if loc.request:
        out = {"lat": 0.0, "lng": 0.0, "name": "", "address": "", "request": True}
        return json.dumps(out, ensure_ascii=False), "📍 درخواست ارسال موقعیت"
    lat, lng = loc.lat, loc.lng
    # Accept a pasted Google Maps link in the lat/lng fields too
    for probe in (body.body or "", loc.name or "", loc.address or ""):
        if abs(lat) < 0.01 and abs(lng) < 0.01:
            parsed = _coords_from_maps_link(probe)
            if parsed:
                lat, lng = parsed
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180) or (lat == 0 and lng == 0):
        raise HTTPException(status_code=400, detail="مختصات موقعیت نامعتبر است")
    name = (loc.name or "").strip()[:200]
    address = (loc.address or "").strip()[:300]
    out = {"lat": lat, "lng": lng, "name": name, "address": address, "request": False}
    label = name or address
    display = f"📍 {label}\nhttps://maps.google.com/?q={lat},{lng}" if label else (
        f"📍 https://maps.google.com/?q={lat},{lng}"
    )
    return json.dumps(out, ensure_ascii=False), display


_SCHED_MAX_SECONDS = 30 * 24 * 3600


def _sanitize_scheduled_outbound(body: SendMessageIn) -> int:
    """Parse scheduled_at (ISO datetime or unix seconds) — text-only scheduling.

    Returns 0 when absent; raises 400 on malformed/past/too-far values or when
    combined with media/buttons/product/poll/location (WhatsApp schedules plain
    text only).
    """
    raw = (body.scheduled_at or "").strip()
    if not raw:
        return 0
    if (body.media_url or body.buttons or body.product or body.poll or body.location):
        raise HTTPException(
            status_code=400,
            detail="زمان‌بندی فقط برای پیام متنی ساده امکان‌پذیر است",
        )
    when: float | None = None
    try:
        when = float(raw)
    except ValueError:
        try:
            iso = raw.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            when = dt.timestamp()
        except ValueError:
            when = None
    if when is None:
        raise HTTPException(status_code=400, detail="زمان نامعتبر است")
    now = time.time()
    if when < now + 60:
        raise HTTPException(status_code=400, detail="زمان‌بندی باید در آینده باشد")
    if when > now + _SCHED_MAX_SECONDS:
        raise HTTPException(status_code=400, detail="حداکثر ۳۰ روز در آینده")
    return int(when)


def _looks_like_phone(value: str | None) -> bool:
    t = re.sub(r"[\s\-()]", "", str(value or ""))
    return bool(_PHONE_RE.match(t))


def _is_wa_jid(value: str | None) -> bool:
    s = str(value or "")
    return "@g.us" in s or "@c.us" in s or "@s.whatsapp.net" in s or s.endswith("@lid")


def _is_divar_style_id(value: str | None) -> bool:
    s = str(value or "").strip()
    if not s:
        return False
    if _UUID_RE.match(s):
        return True
    # Divar chat ids are often long hex / opaque tokens (not display names)
    if re.fullmatch(r"[0-9a-f]{16,}", s, re.I):
        return True
    if re.fullmatch(r"[A-Za-z0-9_-]{20,}", s) and not re.search(r"[\s\u0600-\u06FF]", s):
        return True
    return False


def _sanitize_lead_phone(
    phone: str | None,
    external_chat_id: str | None,
    *,
    chat_name: str,
    source_channel: str,
    chat_type: str,
) -> str:
    """Never store WhatsApp display names or @lid ids in Lead.phone."""
    if (chat_type or "").strip().lower() == "group":
        return ""
    ch = (source_channel or "").strip().lower()
    raw = (phone or "").strip()
    ext = (external_chat_id or "").strip()
    # Reject LID local-part stored as "phone"
    if ext.endswith("@lid") and raw:
        lid_local = ext.split("@")[0].split(":")[0]
        if raw.replace("+", "") == lid_local:
            return ""
    if ch == "bale":
        from app.services.phone import try_normalize_ir_mobile

        for candidate in (raw, ext):
            ir = try_normalize_ir_mobile(candidate or "")
            if ir:
                return ir
        return ""
    if ch == "divar":
        # Peer id is a UUID on external_chat_id; Lead.phone is varchar(32) in Postgres.
        for candidate in (raw, ext):
            if candidate and _looks_like_phone(candidate):
                return re.sub(r"[\s\-()]", "", candidate)
        return ""
    if raw and _looks_like_phone(raw):
        return re.sub(r"[\s\-()]", "", raw)
    if ext and _looks_like_phone(ext):
        return re.sub(r"[\s\-()]", "", ext)
    return ""


def _heal_display_name_phone(lead: Lead) -> None:
    """Clear phone when it is clearly a copied display name."""
    phone = (lead.phone or "").strip()
    name = (lead.name or "").strip()
    if not phone:
        return
    if _looks_like_phone(phone) or _is_wa_jid(phone) or _is_divar_style_id(phone):
        return
    if phone == name or (name and phone in name and not any(ch.isdigit() for ch in phone)):
        lead.phone = ""
    elif not any(ch.isdigit() for ch in phone) and re.search(r"[\u0600-\u06FFA-Za-z]", phone):
        # Persian/Latin label with no digits — not a phone
        lead.phone = ""


def _run_auto_reply_job(payload: dict) -> dict:
    """Process auto_reply in-process so job is queued before ingest response."""
    try:
        from app.workers.runner import handle_auto_reply

        return handle_auto_reply(payload)
    except Exception as e:  # noqa: BLE001
        trace_event(str(payload.get("trace_id") or ""), "auto_reply_error", error=str(e))
        print(f"[ingest] auto_reply error: {e}")
        return {"status": "error", "reason": str(e), "job_id": ""}


def _queue_bot_command_ack(
    *,
    org_id: str,
    account_id: str,
    lead_id: str,
    target_name: str,
    body: str,
) -> str:
    """Queue stop/start/handoff ack immediately (not BackgroundTasks). Returns job id."""
    from app.database import SessionLocal
    from app.workers.runner import _outbound_target

    db = SessionLocal()
    try:
        lead = db.get(Lead, lead_id)
        if not lead:
            return ""
        link = (
            db.query(LeadAccountLink)
            .filter(
                LeadAccountLink.org_id == org_id,
                LeadAccountLink.lead_id == lead_id,
                LeadAccountLink.account_id == account_id,
            )
            .first()
        )
        target = (target_name or "").strip() or _outbound_target(lead, link)
        if not target:
            return ""
        from app.services.wa_jid import channel_type_label, resolve_target_jid

        acc = db.get(ChannelAccount, account_id)
        job = OutboundJob(
            org_id=org_id,
            account_id=account_id,
            lead_id=lead_id,
            target_name=target,
            target_jid=resolve_target_jid(
                lead, link, account_channel=channel_type_label(acc)
            ),
            body=body,
            sender_type=SenderType.system,
            status=OutboundStatus.queued,
        )
        db.add(job)
        db.add(
            Message(
                org_id=org_id,
                account_id=account_id,
                lead_id=lead_id,
                direction=MessageDirection.outbound,
                sender_type=SenderType.system,
                body=body,
                source=Message.SOURCE_APP,
            )
        )
        db.commit()
        print(f"[ingest] bot_command ack queued job={job.id} lead={lead_id}")
        try:
            from app.services.sse_hub import publish_job_ready

            publish_job_ready(account_id, job_id=job.id, reason="bot_ack", org_id=org_id)
        except Exception:  # noqa: BLE001
            pass
        return job.id
    except Exception as e:  # noqa: BLE001
        print(f"[ingest] bot_command ack error: {e}")
        return ""
    finally:
        db.close()


def _handoff_contact_text(db: Session, org_id: str) -> str:
    """
    Contact block for the handoff first message, taken verbatim from the org's
    KB contact doc (title starts with «آدرس و راه‌های تماس»). Empty when the
    org has not published one — never mint contact details here.
    """
    try:
        from app.services.kb_retrieval import retrieve

        hits = retrieve(
            db,
            org_id,
            "آدرس دفتر شماره تماس پشتیبانی سایت اینستاگرام راه‌های ارتباطی",
            k=4,
        )
        for chunk, score in hits:
            text = (chunk.content or "").strip()
            if score < 0.3 or len(text) < 30 or len(text) > 900:
                continue
            if ("تماس" in text or "آدرس" in text) and "پشتیبانی" in text:
                # Drop agent-instruction lines — the handoff message goes to the
                # customer verbatim, so only factual contact lines may remain.
                lines = [
                    ln
                    for ln in text.splitlines()
                    if not any(
                        m in ln
                        for m in ("پیشنهاد بده", "اگر مشتری", "ایجنت", "فقط وقتی")
                    )
                ]
                return "\n".join(lines).strip()
    except Exception:  # noqa: BLE001 — handoff must never fail the ingest path
        pass
    return ""


def _handoff_ack_messages(db: Session, lead: Lead) -> list[str]:
    """Two-message handoff: contact info first, then the saved/paused notice."""
    msgs: list[str] = []
    contact = _handoff_contact_text(db, lead.org_id)
    if contact:
        msgs.append(contact)
    msgs.append(
        "تمام گفتگوها و تاریخچهٔ این چت ذخیره شد و برای اپراتور ارسال شد. "
        "کارشناس ما در اسرع وقت ادامهٔ گفتگو را پیگیری می‌کند. "
        "از این لحظه ربات برای این گفتگو متوقف است؛ "
        "برای بازگشت به پاسخ خودکار «شروع» یا «start» بفرستید."
    )
    return msgs


def _apply_bot_intent(
    *,
    lead: Lead,
    bot_cmd: str | None,
    db: Session,
) -> tuple[list[str], bool]:
    """
    Server-owned chat activity flag (lead.bot_paused).
    Messages are always stored by ingest; this only flips the flag + optional ack texts.
      stop/handoff → paused=True  (AI skipped on later messages)
      start         → paused=False (AI allowed again)
    """
    if not bot_cmd:
        return [], False
    if bot_cmd in ("stop", "handoff"):
        was_paused = bool(lead.bot_paused)
        lead.bot_paused = True
        lead.updated_at = datetime.utcnow()
        if bot_cmd == "handoff":
            tags = list(lead.tags or [])
            if "handoff" not in tags:
                tags.append("handoff")
                lead.tags = tags
        db.add(lead)
        # Handoff: always send contact + operator messages (even if already paused via «توقف»).
        # Stop: ack only when newly pausing.
        if bot_cmd == "handoff":
            return _handoff_ack_messages(db, lead), True
        if not was_paused:
            return [ack_for_command(bot_cmd)], True
        return [], False
    if bot_cmd == "start":
        was_paused = bool(lead.bot_paused)
        lead.bot_paused = False
        lead.updated_at = datetime.utcnow()
        db.add(lead)
        if was_paused:
            return [BOT_ACK_START], True
        return [], False
    return [], False


def _dispatch_inbound_actions(
    *,
    org_id: str,
    lead: Lead,
    msg: Message,
    body: MessageIngestIn,
    body_text: str,
    bot_cmd: str | None,
    ack_texts: list[str],
    trace_id: str,
    background_tasks: BackgroundTasks | None,
) -> dict | None:
    """
    Central post-save handler:
      1) stop/start/handoff → queue acks only (AI not run on the command itself)
      2) normal inbound → auto-reply if chat active (bot_paused=False)
    """
    if body.direction == "inbound" and body.suppress_auto_reply:
        trace_event(trace_id, "auto_reply_skipped", reason="history_sync")
        return {"status": "skipped", "reason": "history_sync", "job_id": ""}

    chat_name = (body.chat_name or lead.name or "").strip()
    if bot_cmd and ack_texts:
        ack_job_id = ""
        for ack_body in ack_texts:
            ack_job_id = _queue_bot_command_ack(
                org_id=org_id,
                account_id=body.account_id,
                lead_id=lead.id,
                target_name=chat_name,
                body=ack_body,
            )
        trace_event(
            trace_id,
            "bot_command_ack",
            command=bot_cmd,
            job_id=ack_job_id,
            count=len(ack_texts),
        )
        return {"status": "queued", "reason": f"bot_{bot_cmd}", "job_id": ack_job_id}
    if bot_cmd in ("stop", "handoff", "start"):
        trace_event(trace_id, "bot_command_noop", command=bot_cmd, paused=lead.bot_paused)
        return {"status": "skipped", "reason": f"bot_{bot_cmd}_noop", "job_id": ""}
    return _maybe_auto_reply(
        org_id=org_id,
        lead=lead,
        msg=msg,
        body_text=body_text,
        direction=body.direction,
        trace_id=trace_id,
        background_tasks=background_tasks,
    )


def process_message_ingest(
    *,
    db: Session,
    org_id: str,
    body: MessageIngestIn,
    acc: ChannelAccount,
    background_tasks: BackgroundTasks | None = None,
) -> MessageIngestOut:
    """
    Incoming message handler shared by the business API and server connector routes.

    Always persists inbound text. Then decides purpose:
      - stop/handoff → set lead.bot_paused=True, optional ack, no AI
      - start        → set lead.bot_paused=False, ack, no AI on this message
      - other        → if not paused, run AI auto-reply pipeline
    Historical sync messages are persisted but do not run bot commands or auto-replies.
    """
    trace_id = (body.trace_id or "").strip()
    trace_event(
        trace_id,
        "ingest_received",
        chat=body.chat_name,
        direction=body.direction,
    )

    lead = _upsert_lead_from_ingest(db, org_id, body, acc)
    ext_msg_id = (body.external_message_id or body.wa_message_id or "").strip()
    body_text = (body.body or "").strip()
    client_msg_id = (getattr(body, "client_msg_id", "") or "").strip()[:64]
    acc_hosting = (getattr(acc, "hosting", "server") or "server").strip().lower()
    occurred_at = getattr(body, "occurred_at", None)
    if occurred_at is not None and occurred_at.tzinfo is not None:
        occurred_at = occurred_at.astimezone(timezone.utc).replace(tzinfo=None)
    if occurred_at is not None:
        drift = (datetime.utcnow() - occurred_at).total_seconds()
        if drift < -3600 or drift > EDGE_HISTORY_MAX_AGE_SEC:
            occurred_at = None

    # Baileys protocol envelopes (revoke / edit) mutate an existing row instead
    # of creating one — handle before echo / dedup logic.
    proto_type = (getattr(body, "media_type", "") or "").strip().lower()
    if proto_type in ("revoke", "edit") and ext_msg_id:
        target = (
            db.query(Message)
            .filter(
                Message.org_id == org_id,
                Message.account_id == body.account_id,
                Message.wa_message_id == ext_msg_id,
            )
            .first()
        )
        if proto_type == "revoke":
            if target:
                target.body = ""
                target.media_type = ""
                target.media_url = ""
                target.delivery_status = "revoked"
                trace_event(trace_id, "ingest_revoked", message_id=target.id)
                db.commit()
                return _to_ingest_out(target, trace_id=trace_id, bot_paused=lead.bot_paused)
            # Target never ingested (history gap) — tombstone the event so the
            # thread shows it. Keep wa_message_id empty so a late sync of the
            # real message is not shadowed by dedup.
            tomb = Message(
                org_id=org_id,
                account_id=body.account_id,
                lead_id=lead.id,
                direction=MessageDirection(body.direction),
                sender_type=SenderType(body.sender_type),
                body="[این پیام حذف شد]",
                wa_message_id="",
                delivery_status="sent" if body.direction == "outbound" else "",
                source=(
                    Message.SOURCE_PHONE if body.direction == "outbound" else Message.SOURCE_CHANNEL
                ),
            )
            db.add(tomb)
            db.commit()
            trace_event(trace_id, "ingest_revoked_tombstone", ext_message_id=ext_msg_id)
            return _to_ingest_out(tomb, trace_id=trace_id, bot_paused=lead.bot_paused)
        if target and body_text:
            target.body = body_text
            trace_event(trace_id, "ingest_edited", message_id=target.id)
            db.commit()
            return _to_ingest_out(target, trace_id=trace_id, bot_paused=lead.bot_paused)
        # Unknown edit target (or empty text) — drop the envelope.
        trace_event(trace_id, "ingest_edit_unknown", ext_message_id=ext_msg_id)
        fallback = (
            _to_out(target)
            if target
            else MessageOut(
                id="",
                account_id=body.account_id,
                lead_id=lead.id,
                direction=body.direction,
                sender_type=body.sender_type,
                body="",
                agent_id=None,
                created_at=datetime.utcnow(),
            )
        )
        return MessageIngestOut(**fallback.model_dump(), trace_id=trace_id)

    suppress_auto_reply = (
        body.direction == "inbound" and body.suppress_auto_reply
    )
    # A laptop that slept overnight must not buy a night full of answers when it wakes up.
    if acc_hosting == "edge" and occurred_at is not None and body.direction == "inbound":
        age = (datetime.utcnow() - occurred_at).total_seconds()
        if age > EDGE_LIVE_MAX_AGE_SEC:
            suppress_auto_reply = True
            # The dispatcher reads the flag off the body, not off this local.
            body.suppress_auto_reply = True
            trace_event(trace_id, "edge_stale_replay", age_sec=int(age))
    bot_cmd = (
        parse_bot_command(body_text)
        if body.direction == "inbound"
        and body_text
        and body_text != "(sync)"
        and not suppress_auto_reply
        else None
    )

    # An edge install retries a batch until we confirm it, so a repeat is dropped outright.
    # The wa_message_id dedup further down deliberately re-runs handlers, which is exactly
    # what a resend must not do — it would answer the customer twice.
    if client_msg_id:
        seen = (
            db.query(Message)
            .filter(Message.org_id == org_id, Message.client_msg_id == client_msg_id)
            .first()
        )
        if seen:
            trace_event(trace_id, "ingest_deduped_client", message_id=seen.id)
            return _to_ingest_out(seen, trace_id=trace_id, bot_paused=lead.bot_paused)

    # Never treat stop/start/handoff as echo of our outbound — resume must always apply.
    if body.direction == "inbound" and body_text and not bot_cmd:
        echo = (
            db.query(Message)
            .filter(
                Message.org_id == org_id,
                Message.lead_id == lead.id,
                Message.direction == MessageDirection.outbound,
                Message.body == body_text,
            )
            .order_by(Message.created_at.desc())
            .first()
        )
        if echo:
            trace_event(trace_id, "ingest_skipped_echo", lead_id=lead.id)
            return _to_ingest_out(echo, trace_id=trace_id, bot_paused=lead.bot_paused)

    # Deduplicate re-ingests of the same channel message — but still run handler
    # (intent / auto-reply) if the first attempt did not finish.
    if ext_msg_id:
        existing = (
            db.query(Message)
            .filter(
                Message.org_id == org_id,
                Message.account_id == body.account_id,
                Message.wa_message_id == ext_msg_id,
            )
            .first()
        )
        if existing:
            trace_event(trace_id, "ingest_deduped", message_id=existing.id)
            ack_texts, _changed = _apply_bot_intent(lead=lead, bot_cmd=bot_cmd, db=db)
            if bot_cmd:
                db.commit()
            auto_reply = _dispatch_inbound_actions(
                org_id=org_id,
                lead=lead,
                msg=existing,
                body=body,
                body_text=body_text,
                bot_cmd=bot_cmd,
                ack_texts=ack_texts,
                trace_id=trace_id,
                background_tasks=background_tasks,
            )
            return _to_ingest_out(
                existing,
                trace_id=trace_id,
                auto_reply=auto_reply,
                bot_paused=lead.bot_paused,
                bot_command=bot_cmd or "",
            )

    msg = Message(
        org_id=org_id,
        account_id=body.account_id,
        lead_id=lead.id,
        direction=MessageDirection(body.direction),
        sender_type=SenderType(body.sender_type),
        body=body.body,
        wa_message_id=ext_msg_id,
        media_type=(getattr(body, "media_type", None) or "").strip(),
        media_url=(getattr(body, "media_url", None) or "").strip(),
        delivery_status="sent" if body.direction == "outbound" else "",
        # An outbound that reaches here was never queued by Bidar — the connector
        # reflected it off the linked device (typing on the phone, or another app).
        source=(
            Message.SOURCE_EDGE
            if acc_hosting == "edge"
            else (
                Message.SOURCE_PHONE
                if body.direction == "outbound"
                else Message.SOURCE_CHANNEL
            )
        ),
        client_msg_id=client_msg_id,
        created_at=occurred_at or datetime.utcnow(),
    )
    db.add(msg)

    ack_texts, _changed = _apply_bot_intent(lead=lead, bot_cmd=bot_cmd, db=db)

    if body.direction == "inbound" and body_text and body_text != "(sync)":
        from app.services.lead_contact_capture import maybe_capture_lead_contact_from_inbound

        captured = maybe_capture_lead_contact_from_inbound(lead, body_text)
        if captured:
            trace_event(trace_id, "lead_contact_captured", **captured)
            from app.services.lead_identity import merge_if_phone_collision

            lead = merge_if_phone_collision(db, org_id, lead)
            msg.lead_id = lead.id

    db.commit()
    db.refresh(msg)
    trace_event(trace_id, "message_saved", message_id=msg.id, lead_id=lead.id)
    try:
        from app.services.crm_index import enqueue_lead_refresh

        enqueue_lead_refresh(org_id, lead.id)
    except Exception:  # noqa: BLE001
        pass
    if bot_cmd:
        trace_event(
            trace_id,
            "bot_intent_applied",
            command=bot_cmd,
            bot_paused=lead.bot_paused,
            ack=bool(ack_texts),
        )

    auto_reply = _dispatch_inbound_actions(
        org_id=org_id,
        lead=lead,
        msg=msg,
        body=body,
        body_text=body_text,
        bot_cmd=bot_cmd,
        ack_texts=ack_texts,
        trace_id=trace_id,
        background_tasks=background_tasks,
    )

    return _to_ingest_out(
        msg,
        trace_id=trace_id,
        auto_reply=auto_reply,
        bot_paused=lead.bot_paused,
        bot_command=bot_cmd or "",
    )


@router.post("/ingest", response_model=MessageIngestOut)
def ingest(
    body: MessageIngestIn,
    background_tasks: BackgroundTasks,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    from app.services.ingest_service import process_message_ingest as shared_ingest

    return shared_ingest(db, auth.org.id, body, background_tasks)


MEDIA_TOKEN_TTL_SEC = 60 * 60 * 24


def _media_token_key(*, include_user: bool, user_id: str = "") -> bytes:
    seed = get_settings().jwt_secret
    if include_user:
        seed = f"{seed}|{user_id}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest().encode("ascii")


def _make_media_token(m: Message, user_id: str) -> str:
    exp = int(time.time()) + MEDIA_TOKEN_TTL_SEC
    sig = hmac.new(
        _media_token_key(include_user=True, user_id=user_id),
        f"{m.id}:{exp}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:32]
    return f"{exp}.{sig}"


def _media_token_url(m: Message, user_id: str) -> str:
    return f"/api/messages/{m.id}/media?t={_make_media_token(m, user_id)}"


def _media_for_out(m: Message) -> str:
    """Bytes the client fetches on demand, not on every poll: an ingest row carries its
    data: URL (the sender just produced it), a row from a list poll does not."""
    url = getattr(m, "media_url", "") or ""
    if getattr(m, "_keep_media_url", False):
        return url
    return "" if url.startswith("data:") else url


def _media_token(m: Message) -> str:
    url = getattr(m, "media_url", "") or ""
    if not url.startswith("data:") or getattr(m, "_keep_media_url", False):
        return ""
    return _media_token_url(m, getattr(m, "_token_user", "") or "")


def _verify_media_token(m: Message, token: str, user_id: str) -> None:
    exp_s, _, sig = (token or "").partition(".")
    try:
        exp = int(exp_s)
    except ValueError:
        raise HTTPException(status_code=403, detail="توکن نامعتبر است")
    if exp < time.time():
        raise HTTPException(status_code=403, detail="توکن منقضی شده است")
    want = hmac.new(
        _media_token_key(include_user=True, user_id=user_id),
        f"{m.id}:{exp}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:32]
    if not hmac.compare_digest(want, sig):
        raise HTTPException(status_code=403, detail="توکن نامعتبر است")


def _sender_name_for(m: Message, user_names: dict[str, str] | None = None) -> str:
    if m.sender_type == SenderType.agent and m.agent_id and user_names:
        return user_names.get(m.agent_id, "")
    if m.sender_type == SenderType.ai:
        return "هوش مصنوعی"
    return ""


def _to_out(m: Message, sender_name: str | None = None) -> MessageOut:
    if sender_name is None:
        sender_name = _sender_name_for(m)
    return MessageOut(
        id=m.id,
        account_id=m.account_id,
        lead_id=m.lead_id,
        direction=m.direction.value,
        sender_type=m.sender_type.value,
        body=m.body,
        agent_id=m.agent_id,
        sender_name=sender_name,
        created_at=m.created_at,
        media_type=getattr(m, "media_type", "") or "",
        media_url=_media_for_out(m),
        media_token=_media_token(m),
        transcription=getattr(m, "transcription", "") or "",
        delivery_status=getattr(m, "delivery_status", "") or "",
        wa_message_id=getattr(m, "wa_message_id", "") or "",
        source=getattr(m, "source", "") or "",
    )


def _to_ingest_out(
    m: Message,
    *,
    trace_id: str = "",
    auto_reply: dict | None = None,
    bot_paused: bool | None = None,
    bot_command: str = "",
) -> MessageIngestOut:
    ar = auto_reply or {}
    # The ingest response is the one place the bytes earned their trip: the caller (a
    # connector, an edge install) just produced them and may render the bubble directly.
    m._keep_media_url = True
    base = _to_out(m)
    return MessageIngestOut(
        **base.model_dump(),
        trace_id=trace_id,
        auto_reply_status=str(ar.get("status") or ""),
        auto_reply_reason=str(ar.get("reason") or ""),
        job_id=str(ar.get("job_id") or ""),
        bot_paused=bot_paused,
        bot_command=bot_command or "",
    )


def _ingest_is_group(body: MessageIngestIn, external_chat_id: str | None) -> bool:
    body_type = (body.chat_type or "").strip().lower()
    ext = (external_chat_id or "").strip()
    return (
        body_type == "group"
        or bool((body.group_id or "").strip())
        or ext.endswith("@g.us")
        or ext.startswith("gname:")
        or ext.startswith("bale:group:")
    )


def _lead_is_group(lead: Lead) -> bool:
    ct = (lead.chat_type or "").strip().lower()
    if ct == "group":
        return True
    gid = (lead.group_id or "").strip()
    ext = (lead.external_chat_id or "").strip()
    return gid.endswith("@g.us") or ext.endswith("@g.us") or ext.startswith("gname:")


def _touch_lead_from_ingest(
    lead: Lead,
    *,
    phone: str | None,
    external_chat_id: str | None,
    post_token: str,
    source_channel: str,
    body: MessageIngestIn,
    chat_name: str,
) -> None:
    ingest_group = _ingest_is_group(body, external_chat_id)
    lead_group = _lead_is_group(lead)

    # Never convert a private lead into a group (or the reverse) via touch —
    # wrong matches used to flip PV contacts when someone spoke in a group.
    if ingest_group and not lead_group:
        # Only allow fill of missing metadata if this lead is clearly the same group id
        same_group = False
        gid = (body.group_id or external_chat_id or "").strip()
        if gid and (
            (lead.group_id or "").strip() == gid
            or (lead.external_chat_id or "").strip() == gid
        ):
            same_group = True
        if not same_group:
            lead.last_message_at = datetime.utcnow()
            lead.updated_at = datetime.utcnow()
            return
    if (not ingest_group) and lead_group:
        lead.last_message_at = datetime.utcnow()
        lead.updated_at = datetime.utcnow()
        return

    inferred_type = "group" if ingest_group else ((body.chat_type or lead.chat_type or "pv").strip().lower() or "pv")

    safe_phone = _sanitize_lead_phone(
        phone,
        external_chat_id,
        chat_name=chat_name,
        source_channel=source_channel,
        chat_type=inferred_type,
    )
    if not ingest_group:
        if safe_phone and not _looks_like_phone(lead.phone or "") and not _is_divar_style_id(lead.phone or ""):
            lead.phone = safe_phone
        elif safe_phone and not lead.phone:
            lead.phone = safe_phone

    if ingest_group:
        lead.chat_type = "group"
        if body.group_id:
            lead.group_id = body.group_id
        elif (external_chat_id or "").endswith("@g.us"):
            lead.group_id = external_chat_id or lead.group_id
        # Groups must not keep a display-name phone
        if lead.phone and not _looks_like_phone(lead.phone):
            lead.phone = ""
        # Prefer human group title when chat_name is not the raw jid
        if (
            chat_name
            and chat_name != external_chat_id
            and not chat_name.endswith("@g.us")
            and (not lead.name or lead.name == external_chat_id or (lead.name or "").endswith("@g.us"))
        ):
            lead.name = chat_name[:200]
    else:
        if not lead.chat_type or lead.chat_type == "group":
            # Do not demote an established group here; guarded above
            lead.chat_type = "pv"
        elif (body.chat_type or "").strip().lower() == "bot" and lead.chat_type != "bot":
            # Bale bots (username ends with "bot") — deterministic per peer, safe to label
            lead.chat_type = "bot"

    if external_chat_id and not lead.external_chat_id:
        # Avoid locking display names into external_chat_id when we have a better id later
        if not (
            external_chat_id == chat_name
            and not _looks_like_phone(external_chat_id)
            and not _is_wa_jid(external_chat_id)
            and not str(external_chat_id).startswith("gname:")
            and (source_channel or "").lower() == "whatsapp"
        ):
            lead.external_chat_id = external_chat_id
    if post_token and not lead.post_token:
        lead.post_token = post_token
    ch_slug = (source_channel or "").strip().lower()
    if ch_slug:
        meta = dict(lead.ai_meta or {}) if isinstance(lead.ai_meta, dict) else {}
        channels = {str(c).strip().lower() for c in (meta.get("contact_channels") or []) if c}
        channels.add(ch_slug)
        meta["contact_channels"] = sorted(channels)
        lead.ai_meta = meta
        if not lead.source_channel:
            lead.source_channel = source_channel
    if not ingest_group:
        # Prefer human name over raw UUID chat id
        if body.ad_title and (not lead.name or lead.name == chat_name or lead.name == external_chat_id):
            lead.name = body.ad_title[:200]
        elif (
            chat_name
            and chat_name != external_chat_id
            and (
                not lead.name
                or lead.name == external_chat_id
                or (lead.name or "").startswith("bale:")
                or (lead.name or "").endswith("@lid")
                or (lead.name or "").endswith("@s.whatsapp.net")
            )
        ):
            lead.name = chat_name[:200]
        if (source_channel or "").strip().lower() == "bale":
            from app.services.bale_identity import heal_bale_lead

            if external_chat_id and str(external_chat_id).startswith("bale:"):
                lead.external_chat_id = external_chat_id
            heal_bale_lead(lead)
        _heal_display_name_phone(lead)
    lead.last_message_at = datetime.utcnow()
    lead.updated_at = datetime.utcnow()


def _ext_id_taken(
    db: Session,
    *,
    org_id: str,
    account_id: str,
    external_chat_id: str,
    exclude_link_id: str | None = None,
) -> LeadAccountLink | None:
    q = db.query(LeadAccountLink).filter(
        LeadAccountLink.org_id == org_id,
        LeadAccountLink.account_id == account_id,
        LeadAccountLink.external_chat_id == external_chat_id,
    )
    if exclude_link_id:
        q = q.filter(LeadAccountLink.id != exclude_link_id)
    return q.first()


def _chat_name_taken(
    db: Session,
    *,
    org_id: str,
    account_id: str,
    chat_name: str,
    exclude_link_id: str | None = None,
) -> LeadAccountLink | None:
    q = db.query(LeadAccountLink).filter(
        LeadAccountLink.org_id == org_id,
        LeadAccountLink.account_id == account_id,
        LeadAccountLink.chat_name == chat_name,
    )
    if exclude_link_id:
        q = q.filter(LeadAccountLink.id != exclude_link_id)
    return q.first()


def _is_divar_peer_id(value: str | None) -> bool:
    from app.services.lead_identity import is_divar_peer_id as _is_divar

    return _is_divar(value)


def _safe_fill_link_ids(
    db: Session,
    link: LeadAccountLink,
    *,
    org_id: str,
    account_id: str,
    chat_name: str,
    external_chat_id: str | None,
) -> None:
    """Fill missing link fields without violating UNIQUE(org, account, chat/ext)."""
    ext = (external_chat_id or "").strip() or None
    name = (chat_name or "").strip()
    if ext and _is_divar_peer_id(ext):
        # Divar conversation id must stay on the account link for outbound send
        link.external_chat_id = ext
    elif ext and not (link.external_chat_id or "").strip():
        if not _ext_id_taken(
            db, org_id=org_id, account_id=account_id, external_chat_id=ext, exclude_link_id=link.id
        ):
            link.external_chat_id = ext
    if name and (not (link.chat_name or "").strip() or link.chat_name == (link.external_chat_id or "")):
        if not _chat_name_taken(
            db, org_id=org_id, account_id=account_id, chat_name=name, exclude_link_id=link.id
        ):
            link.chat_name = name
    db.add(link)


def _ensure_account_link(
    db: Session,
    *,
    org_id: str,
    lead_id: str,
    account_id: str,
    chat_name: str,
    external_chat_id: str | None,
) -> LeadAccountLink:
    """
    Attach lead ↔ channel account. Reuse unique chat/ext slots instead of inserting
    duplicates (avoids IntegrityError that used to abort auto-reply).
    """
    link = (
        db.query(LeadAccountLink)
        .filter(
            LeadAccountLink.org_id == org_id,
            LeadAccountLink.lead_id == lead_id,
            LeadAccountLink.account_id == account_id,
        )
        .first()
    )
    if link:
        _safe_fill_link_ids(
            db,
            link,
            org_id=org_id,
            account_id=account_id,
            chat_name=chat_name,
            external_chat_id=external_chat_id,
        )
        return link

    # Reuse an existing chat slot (unique on org+account+chat_name / external_chat_id)
    if chat_name:
        link = _chat_name_taken(db, org_id=org_id, account_id=account_id, chat_name=chat_name)
    else:
        link = None
    if not link and external_chat_id:
        link = _ext_id_taken(
            db, org_id=org_id, account_id=account_id, external_chat_id=external_chat_id
        )
    if link:
        link.lead_id = lead_id
        _safe_fill_link_ids(
            db,
            link,
            org_id=org_id,
            account_id=account_id,
            chat_name=chat_name,
            external_chat_id=external_chat_id,
        )
        return link

    # Avoid unique clash: omit fields already owned by another row
    safe_ext = external_chat_id
    safe_name = chat_name or ""
    if safe_ext and _ext_id_taken(db, org_id=org_id, account_id=account_id, external_chat_id=safe_ext):
        safe_ext = None
    if safe_name and _chat_name_taken(db, org_id=org_id, account_id=account_id, chat_name=safe_name):
        safe_name = f"{safe_name}·{lead_id[:8]}"

    link = LeadAccountLink(
        org_id=org_id,
        lead_id=lead_id,
        account_id=account_id,
        chat_name=safe_name,
        external_chat_id=safe_ext,
    )
    db.add(link)
    return link


def _upsert_lead_from_ingest(db: Session, org_id: str, body: MessageIngestIn, acc: ChannelAccount) -> Lead:
    from app.services.lead_identity import (
        apply_wa_identity,
        find_wa_identity_candidates,
        is_lid_jid,
        merge_lead_into,
        normalize_lid,
        pick_winner,
        prefer_pn_external,
    )

    external_chat_id = (body.external_chat_id or "").strip() or None
    phone = (body.phone or "").strip() or None
    chat_name = (body.chat_name or body.ad_title or "").strip() or "بدون نام"
    post_token = (body.post_token or "").strip()
    source_channel = acc.channel.value if isinstance(acc.channel, ChannelType) else str(acc.channel)
    ingest_group = _ingest_is_group(body, external_chat_id)
    wa_lid = normalize_lid(getattr(body, "wa_lid", None) or "")
    if not wa_lid and external_chat_id and is_lid_jid(external_chat_id):
        wa_lid = normalize_lid(external_chat_id)

    # WhatsApp must not use display name as external id / phone
    if (
        source_channel == "whatsapp"
        and external_chat_id
        and external_chat_id == chat_name
        and not _looks_like_phone(external_chat_id)
        and not _is_wa_jid(external_chat_id)
    ):
        external_chat_id = None
    if phone and not _looks_like_phone(phone) and source_channel == "whatsapp":
        phone = None
    is_bale = source_channel == "bale" or str(external_chat_id or "").startswith("bale:")

    # Group messages never carry the sender phone into lead.phone matching
    if ingest_group:
        phone = None
        wa_lid = ""
    elif is_bale:
        from app.services.phone import try_normalize_ir_mobile

        # Bale user ids are not mobiles — never rewrite them to @s.whatsapp.net
        phone = try_normalize_ir_mobile(phone or "") or None
    elif source_channel == "divar" or _is_divar_peer_id(external_chat_id):
        pass  # Divar ingest always carries conversation UUID — keep it
    else:
        # Prefer stable PN jid as external_chat_id when phone is known (WhatsApp)
        preferred = prefer_pn_external(phone, external_chat_id, wa_lid or None)
        if preferred:
            external_chat_id = preferred

    def _link_lead_ok(link_row: LeadAccountLink) -> Lead | None:
        lead_row = db.get(Lead, link_row.lead_id)
        if not lead_row:
            return None
        # Isolate PV ↔ group: never reuse the wrong chat type
        if ingest_group and not _lead_is_group(lead_row):
            return None
        if (not ingest_group) and _lead_is_group(lead_row):
            return None
        return lead_row

    def _find_link_by_ext(ext: str | None) -> LeadAccountLink | None:
        if not ext:
            return None
        return (
            db.query(LeadAccountLink)
            .filter(
                LeadAccountLink.org_id == org_id,
                LeadAccountLink.account_id == body.account_id,
                LeadAccountLink.external_chat_id == ext,
            )
            .first()
        )

    link = _find_link_by_ext(external_chat_id)
    if is_bale and not link:
        from app.services.bale_identity import bale_lookup_ids

        for alt in bale_lookup_ids(external_chat_id):
            if alt == external_chat_id:
                continue
            link = _find_link_by_ext(alt)
            if link:
                break
    # Also match legacy LID-keyed links when ingest now carries PN + lid
    if not link and wa_lid and wa_lid != external_chat_id:
        link = _find_link_by_ext(wa_lid)
    # For groups, do NOT fall back to chat_name (often was sender pushName historically).
    # For PV, chat_name match is OK only against non-group leads.
    if not link and chat_name and not ingest_group:
        candidates = (
            db.query(LeadAccountLink)
            .filter(
                LeadAccountLink.org_id == org_id,
                LeadAccountLink.account_id == body.account_id,
                LeadAccountLink.chat_name == chat_name,
            )
            .all()
        )
        for cand in candidates:
            if _link_lead_ok(cand):
                link = cand
                break

    lead: Lead | None = None
    if link:
        lead = _link_lead_ok(link)

    if ingest_group:
        if not lead and external_chat_id:
            cand = (
                db.query(Lead)
                .filter(Lead.org_id == org_id, Lead.external_chat_id == external_chat_id)
                .first()
            )
            if cand and _lead_is_group(cand):
                lead = cand
        if not lead and body.group_id:
            lead = (
                db.query(Lead)
                .filter(
                    Lead.org_id == org_id,
                    Lead.group_id == body.group_id,
                    Lead.chat_type == "group",
                )
                .first()
            )
        if not lead and external_chat_id and external_chat_id.endswith("@g.us"):
            lead = (
                db.query(Lead)
                .filter(
                    Lead.org_id == org_id,
                    Lead.group_id == external_chat_id,
                    Lead.chat_type == "group",
                )
                .first()
            )
    else:
        by_id: dict[str, Lead] = {}
        if is_bale:
            from app.services.bale_identity import bale_lookup_ids

            if lead:
                by_id[lead.id] = lead
            for alt in bale_lookup_ids(external_chat_id):
                cand = (
                    db.query(Lead)
                    .filter(Lead.org_id == org_id, Lead.external_chat_id == alt)
                    .first()
                )
                if cand and not _lead_is_group(cand):
                    by_id[cand.id] = cand
            if phone:
                from app.services.phone import phone_aliases

                phone_matches = (
                    db.query(Lead)
                    .filter(
                        Lead.org_id == org_id,
                        Lead.phone.in_(phone_aliases(phone)),
                    )
                    .all()
                )
                for cand in phone_matches:
                    if not _lead_is_group(cand):
                        by_id[cand.id] = cand
                for cand in find_wa_identity_candidates(
                    db,
                    org_id=org_id,
                    external_chat_id=None,
                    phone=phone,
                    wa_lid=None,
                ):
                    by_id[cand.id] = cand
        else:
            # Collect all LID/PN/phone matches and merge duplicates into one lead
            id_cands = find_wa_identity_candidates(
                db,
                org_id=org_id,
                external_chat_id=external_chat_id,
                phone=phone,
                wa_lid=wa_lid or None,
            )
            by_id = {c.id: c for c in id_cands}
            if lead:
                by_id[lead.id] = lead
            # Name match only for PV, and only when name isn't a raw jid
            if (
                not by_id
                and chat_name
                and chat_name != external_chat_id
                and not chat_name.endswith("@g.us")
                and not chat_name.endswith("@lid")
                and not chat_name.endswith("@s.whatsapp.net")
            ):
                cand = (
                    db.query(Lead)
                    .filter(Lead.org_id == org_id, Lead.name == chat_name)
                    .first()
                )
                if cand and not _lead_is_group(cand):
                    by_id[cand.id] = cand

        members = list(by_id.values())
        if len(members) > 1:
            winner = pick_winner(db, members)
            for m in members:
                if m.id != winner.id:
                    merge_lead_into(db, winner=winner, loser=m)
            lead = winner
            # Re-fetch link after merge (loser links may have moved)
            link = _find_link_by_ext(external_chat_id) or _find_link_by_ext(wa_lid) or link
        elif len(members) == 1:
            lead = members[0]

    if not lead:
        display = (body.ad_title or chat_name)[:200]
        if display == external_chat_id and phone:
            display = phone[:200]
        if display.endswith("@lid") and phone:
            display = phone[:200]
        if is_bale and (
            not display
            or display == external_chat_id
            or str(display).startswith("bale:")
            or str(display).endswith("@s.whatsapp.net")
        ):
            human = (body.ad_title or chat_name or "").strip()
            if human and human != external_chat_id and not human.startswith("bale:"):
                display = human[:200]
            else:
                display = "مخاطب بله"
        if ingest_group and (display.endswith("@g.us") or display == external_chat_id):
            # Keep jid as placeholder name until a human title is known
            display = (external_chat_id or chat_name or "گروه")[:200]
        raw_type = (body.chat_type or "").strip().lower()
        inferred_type = "group" if ingest_group else ("bot" if raw_type == "bot" else "pv")
        phone_val = ""
        if not ingest_group:
            phone_val = _sanitize_lead_phone(
                phone,
                external_chat_id,
                chat_name=chat_name,
                source_channel=source_channel,
                chat_type=inferred_type,
            )
        lead = Lead(
            org_id=org_id,
            name=display,
            phone=phone_val,
            group_id=(body.group_id or (external_chat_id if (external_chat_id or "").endswith("@g.us") else "") or "")
            if inferred_type == "group"
            else "",
            external_chat_id=external_chat_id,
            wa_lid=wa_lid or "",
            post_token=post_token,
            source_channel=source_channel,
            chat_type=inferred_type,
            last_message_at=datetime.utcnow(),
        )
        db.add(lead)
        db.flush()
    else:
        _touch_lead_from_ingest(
            lead,
            phone=phone,
            external_chat_id=external_chat_id,
            post_token=post_token,
            source_channel=source_channel,
            body=body,
            chat_name=chat_name,
        )
        if not ingest_group:
            if is_bale:
                from app.services.bale_identity import heal_bale_lead

                heal_bale_lead(lead)
            else:
                apply_wa_identity(
                    lead,
                    phone=phone,
                    external_chat_id=external_chat_id,
                    wa_lid=wa_lid or None,
                    chat_name=chat_name,
                    source_channel=source_channel,
                )
        db.add(lead)

    # Link chat_name for groups should be stable (jid or title), not sender name
    link_chat_name = chat_name
    if ingest_group and external_chat_id:
        link_chat_name = external_chat_id

    # Prefer PN on the account link; upgrade legacy @lid link ids in place
    link_ext = external_chat_id
    if is_bale and external_chat_id and str(external_chat_id).startswith("bale:"):
        from app.services.bale_identity import heal_bale_link

        link_ext = external_chat_id
        if link:
            heal_bale_link(link, external_chat_id)
            db.add(link)
    elif not ingest_group and link and wa_lid and (link.external_chat_id or "") == wa_lid:
        if external_chat_id and not is_lid_jid(external_chat_id):
            taken = _ext_id_taken(
                db,
                org_id=org_id,
                account_id=body.account_id,
                external_chat_id=external_chat_id,
                exclude_link_id=link.id,
            )
            if not taken:
                link.external_chat_id = external_chat_id
                db.add(link)
                link_ext = external_chat_id

    created_link = _ensure_account_link(
        db,
        org_id=org_id,
        lead_id=lead.id,
        account_id=body.account_id,
        chat_name=link_chat_name,
        external_chat_id=link_ext,
    )
    if is_bale and external_chat_id and str(external_chat_id).startswith("bale:"):
        from app.services.bale_identity import heal_bale_link

        heal_bale_link(created_link, external_chat_id)

    from app.services.lead_identity import merge_if_phone_collision, sync_lead_contact_channels
    from app.services.phone import try_normalize_ir_mobile

    from app.services.lead_identity import heal_divar_peer_ids

    if source_channel == "divar":
        heal_divar_peer_ids(db, org_id, lead, incoming_ext=external_chat_id)
    if not ingest_group and try_normalize_ir_mobile(lead.phone or ""):
        lead = merge_if_phone_collision(db, org_id, lead)
    else:
        sync_lead_contact_channels(db, org_id, lead)
    if source_channel == "divar":
        heal_divar_peer_ids(db, org_id, lead, incoming_ext=external_chat_id)
    return lead


def _queue_voice_transcribe(
    *, org_id: str, lead: Lead, msg: Message, trace_id: str
) -> bool:
    """Hand a voice note to the worker: transcription is a provider call, not an inline one.

    Auto-reply runs inside the ingest request, so a 10-20 s whisper round trip here would stall
    the connector's inbound handler. The worker transcribes, then queues the reply itself.
    """
    from app.database import SessionLocal
    from app.services import stt as stt_service

    probe = SessionLocal()
    try:
        if not stt_service.voice_note_pending(probe, msg):
            return False
    finally:
        probe.close()

    enqueue(
        "transcribe",
        {
            "org_id": org_id,
            "lead_id": lead.id,
            "message_id": msg.id,
            "trace_id": trace_id,
            "chat_type": (lead.chat_type or "pv"),
            "group_id": (lead.group_id or ""),
            "external_chat_id": (lead.external_chat_id or ""),
        },
    )
    trace_event(trace_id, "voice_transcribe_queued", message_id=msg.id, lead_id=lead.id)
    return True


def _maybe_auto_reply(
    *,
    org_id: str,
    lead: Lead,
    msg: Message,
    body_text: str,
    direction: str,
    trace_id: str,
    background_tasks: BackgroundTasks | None = None,
) -> dict | None:
    """Run sync auto-reply for inbound text; returns status dict or None if not applicable."""
    if direction != "inbound" or not body_text or body_text == "(sync)":
        return None
    if get_settings().is_desktop:
        # In the desktop edition the hosted server owns the reply. Answering here as well
        # would hand the customer two answers for one message.
        return None
    bot_cmd = parse_bot_command(body_text)
    if bot_cmd:
        return None

    if _queue_voice_transcribe(org_id=org_id, lead=lead, msg=msg, trace_id=trace_id):
        return {"status": "queued", "reason": "voice_transcribe", "job_id": ""}

    enrich_payload = {
        "org_id": org_id,
        "lead_id": lead.id,
        "message_id": msg.id,
        "body": body_text,
    }
    enqueue("lead_enrich", enrich_payload)
    if background_tasks is not None:
        def _run_enrich() -> None:
            try:
                from app.workers.runner import handle_lead_enrich

                handle_lead_enrich(enrich_payload)
            except Exception:  # noqa: BLE001
                pass

        background_tasks.add_task(_run_enrich)

    payload = {
        "org_id": org_id,
        "lead_id": lead.id,
        "message_id": msg.id,
        "trace_id": trace_id,
        "chat_type": (lead.chat_type or "pv"),
        "group_id": (lead.group_id or ""),
        "external_chat_id": (lead.external_chat_id or ""),
    }
    trace_event(trace_id, "auto_reply_scheduled", message_id=msg.id)
    auto_reply = _run_auto_reply_job(payload)
    trace_event(
        trace_id,
        "auto_reply_finished",
        status=(auto_reply or {}).get("status"),
        reason=(auto_reply or {}).get("reason"),
        job_id=(auto_reply or {}).get("job_id"),
    )
    try:
        from app.database import SessionLocal
        from app.services.follow_up_seq import (
            mark_follow_up_plan,
            schedule_follow_up,
            should_schedule_after_auto_reply,
        )

        if should_schedule_after_auto_reply(auto_reply):
            planned = schedule_follow_up(
                org_id=org_id,
                lead_id=lead.id,
                trigger_message_id=msg.id,
                step=0,
                reason=str((auto_reply or {}).get("reason") or "no_reply"),
            )
            if planned:
                db = SessionLocal()
                try:
                    row = db.get(Lead, lead.id)
                    if row:
                        mark_follow_up_plan(row, planned, status="scheduled")
                        db.add(row)
                        db.commit()
                        lead.ai_meta = row.ai_meta
                finally:
                    db.close()
    except Exception:  # noqa: BLE001
        pass
    return auto_reply


@router.get("/trace/{trace_id}")
def get_reply_trace(
    trace_id: str,
    since: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_auth),
):
    _ = auth
    events = get_trace_events(trace_id, since=since)
    return {"trace_id": trace_id, "since": since, "events": events}


@router.get("/presence")
def get_chat_presence(
    lead_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Typing / recording state for an open inbox thread."""
    from app.services.chat_presence import get_presence

    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == auth.org.id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="لید یافت نشد")
    return get_presence(org_id=auth.org.id, lead_id=lead.id)


def _wa_link_and_jid(
    *,
    db: Session,
    org_id: str,
    lead_id: str,
    account_id: str | None = None,
) -> tuple[Lead, ChannelAccount, LeadAccountLink | None, str]:
    from app.services.wa_jid import channel_type_label, resolve_target_jid

    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == org_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="لید یافت نشد")

    links = (
        db.query(LeadAccountLink)
        .filter(LeadAccountLink.org_id == org_id, LeadAccountLink.lead_id == lead.id)
        .all()
    )
    acc: ChannelAccount | None = None
    link: LeadAccountLink | None = None
    if account_id:
        acc = (
            db.query(ChannelAccount)
            .filter(ChannelAccount.id == account_id, ChannelAccount.org_id == org_id)
            .first()
        )
        link = next((x for x in links if x.account_id == account_id), None)
    if not acc:
        for x in links:
            cand = db.get(ChannelAccount, x.account_id)
            if cand and (cand.connector_type or "baileys") == "baileys":
                acc = cand
                link = x
                break
    if not acc:
        raise HTTPException(status_code=404, detail="اکانت واتساپ یافت نشد")

    jid = resolve_target_jid(lead, link, account_channel=channel_type_label(acc))
    if not jid:
        raise HTTPException(status_code=400, detail="شناسه چت واتساپ موجود نیست")
    return lead, acc, link, jid


def _connector_presence(account_id: str, *, action: str, jid: str = "") -> dict:
    import httpx

    from app.services.wa_connector_client import wa_connector_base_url

    try:
        r = httpx.post(
            f"{wa_connector_base_url()}/presence/{account_id}",
            json={"action": action, "jid": jid},
            timeout=5.0,
        )
        if r.status_code >= 400:
            return {"ok": False, "error": r.text}
        return r.json() if r.content else {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _connector_send(account_id: str, payload: dict) -> dict:
    import httpx

    from app.services.wa_connector_client import wa_connector_base_url

    try:
        r = httpx.post(
            f"{wa_connector_base_url()}/send/{account_id}",
            json=payload,
            timeout=15.0,
        )
        if r.status_code >= 400:
            return {"ok": False, "error": r.text}
        return r.json() if r.content else {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _connector_catalog(account_id: str) -> dict:
    import httpx

    from app.services.wa_connector_client import wa_connector_base_url

    try:
        r = httpx.get(
            f"{wa_connector_base_url()}/catalog/{account_id}",
            timeout=25.0,
        )
        if r.status_code >= 400:
            return {"ok": False, "error": r.text}
        return r.json() if r.content else {"ok": False, "error": "empty response"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _connector_agents(account_id: str) -> dict:
    import httpx

    from app.services.wa_connector_client import wa_connector_base_url

    try:
        r = httpx.get(
            f"{wa_connector_base_url()}/agents/{account_id}",
            timeout=15.0,
        )
        if r.status_code >= 400:
            return {"ok": False, "error": r.text}
        return r.json() if r.content else {"ok": False, "error": "empty response"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _connector_assign(account_id: str, jid: str, agent_id: str) -> dict:
    import httpx

    from app.services.wa_connector_client import wa_connector_base_url

    try:
        r = httpx.post(
            f"{wa_connector_base_url()}/assign/{account_id}",
            json={"jid": jid, "agent_id": agent_id},
            timeout=15.0,
        )
        if r.status_code >= 400:
            return {"ok": False, "error": r.text}
        return r.json() if r.content else {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _connector_resolve_username(account_id: str, username: str, key: str = "") -> dict:
    import httpx

    from app.services.wa_connector_client import wa_connector_base_url

    try:
        r = httpx.post(
            f"{wa_connector_base_url()}/resolve-username/{account_id}",
            json={"username": username, "key": key},
            timeout=15.0,
        )
        if r.status_code >= 400:
            return {"ok": False, "error": r.text}
        return r.json() if r.content else {"ok": False, "error": "empty response"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _wa_message_for_action(
    message_id: str,
    auth: AuthContext,
    db: Session,
) -> Message:
    """Load an org-scoped WhatsApp message for react/edit/revoke actions."""
    m = (
        db.query(Message)
        .filter(
            Message.id == message_id,
            Message.org_id == auth.org.id,
        )
        .first()
    )
    if not m:
        raise HTTPException(status_code=404, detail="پیام یافت نشد")
    if not (m.wa_message_id or "").strip():
        raise HTTPException(status_code=400, detail="این پیام واتساپی نیست")
    return m


@router.post("/presence/subscribe")
def subscribe_chat_presence(
    body: dict,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Ask Baileys to subscribe to presence updates for this lead's chat."""
    lead_id = str(body.get("lead_id") or "").strip()
    account_id = str(body.get("account_id") or "").strip() or None
    if not lead_id:
        raise HTTPException(status_code=400, detail="lead_id لازم است")
    _, acc, _, jid = _wa_link_and_jid(
        db=db, org_id=auth.org.id, lead_id=lead_id, account_id=account_id
    )
    result = _connector_presence(acc.id, action="subscribe", jid=jid)
    return {"ok": bool(result.get("ok", True)), "jid": jid, "connector": result}


@router.post("/typing")
def broadcast_typing(
    body: dict,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Broadcast composing / paused / recording to WhatsApp for an open inbox thread."""
    lead_id = str(body.get("lead_id") or "").strip()
    account_id = str(body.get("account_id") or "").strip() or None
    state = str(body.get("state") or body.get("action") or "composing").strip().lower()
    if not lead_id:
        raise HTTPException(status_code=400, detail="lead_id لازم است")
    if state not in ("composing", "recording", "paused", "available", "unavailable"):
        raise HTTPException(status_code=400, detail="state نامعتبر")
    _, acc, _, jid = _wa_link_and_jid(
        db=db, org_id=auth.org.id, lead_id=lead_id, account_id=account_id
    )
    result = _connector_presence(acc.id, action=state, jid=jid)
    return {"ok": bool(result.get("ok", True)), "state": state, "jid": jid, "connector": result}


@router.post("/{message_id}/react")
def react_to_message(
    message_id: str,
    body: dict,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """React to a WhatsApp message with an emoji (1:1 chats only)."""
    emoji = str(body.get("emoji") or "").strip()
    if not emoji or len(emoji) > 16:
        raise HTTPException(status_code=400, detail="ایموجی نامعتبر است")
    m = _wa_message_for_action(message_id, auth, db)
    _, acc, _, jid = _wa_link_and_jid(
        db=db, org_id=auth.org.id, lead_id=m.lead_id, account_id=m.account_id or None
    )
    if (jid or "").endswith("@g.us"):
        raise HTTPException(status_code=400, detail="واکنش در گروه‌ها پشتیبانی نمی‌شود")
    wa_id = (m.wa_message_id or "").strip().removeprefix("wa:")
    from_me = (m.direction or "") == "outbound"
    result = _connector_send(
        acc.id,
        {
            "action": "react",
            "jid": jid,
            "message_id": wa_id,
            "from_me": from_me,
            "emoji": emoji,
        },
    )
    if not result.get("ok"):
        raise HTTPException(status_code=502, detail=result.get("error") or "خطای کانکتور")
    return {"ok": True, "message_id": m.id, "emoji": emoji}


@router.post("/{message_id}/edit")
def edit_message_text(
    message_id: str,
    body: dict,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Edit the text of an outbound WhatsApp message (delete-for-me not needed)."""
    new_text = str(body.get("body") or "").strip()
    if not new_text:
        raise HTTPException(status_code=400, detail="متن پیام لازم است")
    if len(new_text) > 8000:
        raise HTTPException(status_code=400, detail="متن پیام بیش از حد بلند است")
    m = _wa_message_for_action(message_id, auth, db)
    if (m.direction or "") != "outbound":
        raise HTTPException(status_code=400, detail="فقط پیام‌های خروجی قابل ویرایش هستند")
    if (m.media_type or "").strip():
        raise HTTPException(status_code=400, detail="ویرایش پیام رسانه‌ای پشتیبانی نمی‌شود")
    _, acc, _, jid = _wa_link_and_jid(
        db=db, org_id=auth.org.id, lead_id=m.lead_id, account_id=m.account_id or None
    )
    wa_id = (m.wa_message_id or "").strip().removeprefix("wa:")
    result = _connector_send(
        acc.id,
        {
            "action": "edit",
            "jid": jid,
            "message_id": wa_id,
            "from_me": True,
            "body": new_text,
        },
    )
    if not result.get("ok"):
        raise HTTPException(status_code=502, detail=result.get("error") or "خطای کانکتور")
    # Optimistic update — the Baileys echo re-confirms via the protocol handler.
    m.body = new_text
    db.commit()
    return _to_out(m)


@router.post("/{message_id}/revoke")
def revoke_message(
    message_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Delete-for-everyone on an outbound WhatsApp message."""
    m = _wa_message_for_action(message_id, auth, db)
    if (m.direction or "") != "outbound":
        raise HTTPException(status_code=400, detail="فقط پیام‌های خروجی قابل حذف هستند")
    _, acc, _, jid = _wa_link_and_jid(
        db=db, org_id=auth.org.id, lead_id=m.lead_id, account_id=m.account_id or None
    )
    wa_id = (m.wa_message_id or "").strip().removeprefix("wa:")
    result = _connector_send(
        acc.id,
        {
            "action": "revoke",
            "jid": jid,
            "message_id": wa_id,
            "from_me": True,
        },
    )
    if not result.get("ok"):
        raise HTTPException(status_code=502, detail=result.get("error") or "خطای کانکتور")
    m.body = ""
    m.media_type = ""
    m.media_url = ""
    m.delivery_status = "revoked"
    db.commit()
    return _to_out(m)


@router.get("/catalog")
def get_wa_catalog(
    lead_id: str | None = None,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Product catalog of the linked WhatsApp Business account (via connector)."""
    if lead_id:
        _, acc, _, _jid = _wa_link_and_jid(
            db=db, org_id=auth.org.id, lead_id=lead_id
        )
    else:
        acc = (
            db.query(ChannelAccount)
            .filter(
                ChannelAccount.org_id == auth.org.id,
                ChannelAccount.connector_type == "baileys",
            )
            .first()
        )
        if not acc:
            raise HTTPException(status_code=404, detail="اکانت واتساپ یافت نشد")
    result = _connector_catalog(acc.id)
    if not result.get("ok"):
        return {
            "ok": False,
            "products": [],
            "error": result.get("error") or "کاتالوگ خوانده نشد",
        }
    return {"ok": True, "products": result.get("products") or [], "error": ""}


@router.get("/wa-agents")
def list_wa_agents(
    lead_id: str | None = None,
    account_id: str | None = None,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """WhatsApp Business agents (chat assignment) — matched to CRM members."""
    if lead_id:
        _lead, acc, _link, _jid = _wa_link_and_jid(
            db=db, org_id=auth.org.id, lead_id=lead_id, account_id=account_id
        )
    elif account_id:
        acc = (
            db.query(ChannelAccount)
            .filter(ChannelAccount.id == account_id, ChannelAccount.org_id == auth.org.id)
            .first()
        )
        if not acc:
            raise HTTPException(status_code=404, detail="اکانت واتساپ یافت نشد")
    else:
        acc = (
            db.query(ChannelAccount)
            .filter(
                ChannelAccount.org_id == auth.org.id,
                ChannelAccount.connector_type == "baileys",
            )
            .first()
        )
        if not acc:
            raise HTTPException(status_code=404, detail="اکانت واتساپ یافت نشد")
    result = _connector_agents(acc.id)
    if not result.get("ok"):
        return {"ok": False, "agents": [], "error": result.get("error") or "خواندن عامل‌ها ناموفق بود"}
    out = []
    for a in result.get("agents") or []:
        if not isinstance(a, dict):
            continue
        agent_id = str(a.get("id") or "")
        if not agent_id:
            continue
        member_id, member_name = agent_member_info(db, auth.org.id, agent_id)
        out.append(
            WaAgentOut(
                id=agent_id,
                name=str(a.get("name") or ""),
                device_id=int(a.get("deviceId") or 0),
                is_me=bool(a.get("isMe")),
                deleted=bool(a.get("deleted")),
                member_id=member_id,
                member_name=member_name,
            )
        )
    return {"ok": True, "agents": out, "error": ""}


@router.post("/wa-assign")
def assign_wa_chat(
    body: WaAssignIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Assign a WhatsApp chat to a business agent ("" clears). Mirrors onto the lead."""
    lead, acc, _link, jid = _wa_link_and_jid(db=db, org_id=auth.org.id, lead_id=body.lead_id)
    if "@g.us" in jid:
        raise HTTPException(status_code=400, detail="اختصاص چت گروهی پشتیبانی نمی‌شود")
    agent_id = (body.agent_id or "").strip()
    agent_name = ""
    if agent_id:
        # Resolve the display name from the connector's agent list when possible
        result = _connector_agents(acc.id)
        for a in result.get("agents") or []:
            if isinstance(a, dict) and str(a.get("id") or "") == agent_id:
                agent_name = str(a.get("name") or "")
                break
    result = _connector_assign(acc.id, jid, agent_id)
    if not result.get("ok"):
        raise HTTPException(status_code=502, detail=result.get("error") or "اختصاص چت ناموفق بود")
    member = match_org_member(db, auth.org.id, agent_id) if agent_id else None
    apply_wa_assignment(lead, agent_id, agent_name, member)
    db.add(lead)
    db.commit()
    return {
        "ok": True,
        "agent_id": agent_id,
        "agent_name": agent_name,
        "member_id": member.id if member else "",
        "assignee_id": lead.assignee_id,
    }


@router.post("/wa-resolve")
def wa_resolve_username(
    body: WaResolveUsernameIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Find (or create) the lead behind a WhatsApp @username."""
    acc = (
        db.query(ChannelAccount)
        .filter(
            ChannelAccount.org_id == auth.org.id,
            ChannelAccount.connector_type == "baileys",
        )
        .first()
    )
    if not acc:
        raise HTTPException(status_code=404, detail="اکانت واتساپ یافت نشد")
    username = (body.username or "").strip().lstrip("@")
    if not username:
        raise HTTPException(status_code=400, detail="نام‌کاربری را وارد کنید")
    result = _connector_resolve_username(acc.id, username, (body.key or "").strip())
    if not result.get("ok"):
        raise HTTPException(status_code=502, detail=result.get("error") or "یافتن نام‌کاربری ناموفق بود")
    if not result.get("found"):
        return {"ok": True, "found": False}
    if result.get("key_required"):
        return {"ok": True, "found": True, "key_required": True}
    lid = str(result.get("lid") or "").strip()
    if not lid:
        return {"ok": False, "error": "شناسه حساب پاسخ نداشت"}
    resolved_name = str(result.get("username") or username)
    link = (
        db.query(LeadAccountLink)
        .filter(
            LeadAccountLink.org_id == auth.org.id,
            LeadAccountLink.external_chat_id == lid,
        )
        .first()
    )
    lead = db.get(Lead, link.lead_id) if link else None
    if not lead:
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == auth.org.id, Lead.wa_lid == lid)
            .first()
        )
    created = False
    if not lead:
        lead = Lead(
            org_id=auth.org.id,
            name=f"@{resolved_name}",
            phone="",
            external_chat_id=lid,
            wa_lid=lid,
            source_channel="whatsapp",
            chat_type="pv",
        )
        db.add(lead)
        db.flush()
        created = True
    meta = dict(lead.ai_meta or {})
    meta["wa_username"] = resolved_name
    lead.ai_meta = meta
    db.add(lead)
    _ensure_account_link(
        db,
        org_id=auth.org.id,
        lead_id=lead.id,
        account_id=acc.id,
        chat_name=f"@{resolved_name}",
        external_chat_id=lid,
    )
    db.commit()
    return {
        "ok": True,
        "found": True,
        "lead_id": lead.id,
        "created": created,
        "username": resolved_name,
        "lid": lid,
    }


@router.get("/inbox", response_model=list[MessageOut])
def inbox(
    lead_id: str | None = None,
    account_id: str | None = None,
    after: str = Query(default="", description="message id — delta mode: only newer rows plus ack changes"),
    changed_since: datetime | None = Query(default=None),
    full: bool = Query(default=False, description="ignore the after cursor and answer like a cold open"),
    limit: int = Query(default=100, le=500),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    q = db.query(Message).filter(Message.org_id == auth.org.id)
    if lead_id:
        q = q.filter(Message.lead_id == lead_id)
    if account_id:
        q = q.filter(Message.account_id == account_id)
    delta = bool(after) and not full
    anchor = None
    if delta:
        anchor = (
            db.query(Message)
            .filter(Message.id == after, Message.org_id == auth.org.id)
            .first()
        )
        if anchor is None:
            raise HTTPException(status_code=404, detail="پیام مرجع پیدا نشد")
    if delta:
        # The open inbox polls this every few seconds. Ship what moved since the cursor:
        # rows created after it, plus rows whose delivery ladder moved (a status_at the
        # poll has not seen). Full history stays behind the cold-open path.
        new_rows = (
            q.filter(Message.created_at > anchor.created_at)
            .order_by(Message.created_at.asc())
            .limit(limit)
            .all()
        )
        since = changed_since or anchor.created_at
        changed = (
            q.filter(
                Message.status_at.isnot(None),
                Message.status_at > since,
                Message.created_at <= anchor.created_at,
            )
            .order_by(Message.created_at.desc())
            .limit(limit)
            .all()
        )
        seen: set[str] = set()
        rows: list[Message] = []
        for r in [*changed, *reversed(new_rows)]:
            if r.id not in seen:
                seen.add(r.id)
                rows.append(r)
        rows.sort(key=lambda r: (r.created_at, r.id))
        has_more = len(new_rows) >= limit
    else:
        rows = q.order_by(Message.created_at.desc()).limit(limit).all()
        rows.reverse()
        has_more = len(rows) >= limit

    agent_ids = {r.agent_id for r in rows if r.agent_id}
    user_names: dict[str, str] = {}
    if agent_ids:
        for u in db.query(User).filter(User.id.in_(agent_ids)).all():
            user_names[u.id] = (u.display_name or "").strip() or (u.phone or "")
    for r in rows:
        r._token_user = auth.user.id
    out = JSONResponse(
        [
            _to_out(r, sender_name=_sender_name_for(r, user_names)).model_dump(mode="json")
            for r in rows
        ]
    )
    if delta:
        newest = rows[-1] if rows else anchor
        out.headers["X-Inbox-Newest"] = newest.id
        out.headers["X-Inbox-Has-More"] = "1" if has_more else "0"
    return out


@router.get("/{message_id}/media")
def message_media(
    message_id: str,
    t: str = Query(default=""),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """The bytes behind a bubble, one row per request, cacheable by the browser.

    Auth is double-keyed on purpose: a Bearer token *or* a token minted for this exact
    message by *this* user (see `_make_media_token`), because an <img>/<audio> tag cannot
    send the Authorization header.
    """
    m = (
        db.query(Message)
        .filter(Message.id == message_id, Message.org_id == auth.org.id)
        .first()
    )
    if m is None:
        raise HTTPException(status_code=404, detail="پیام پیدا نشد")
    url = (m.media_url or "").strip()
    if not url.startswith("data:"):
        raise HTTPException(status_code=404, detail="رسانه‌ای برای این پیام ذخیره نشده")
    _verify_media_token(m, t, auth.user.id)
    header, _, b64 = url.partition(",")
    mime = header[5:].split(";", 1)[0].strip().lower() or "application/octet-stream"
    try:
        data = base64.b64decode(b64, validate=False)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=500, detail="مدیا خراب است")
    return Response(
        content=data,
        media_type=mime,
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/threads")
def threads(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    """Aggregated inbox threads across all channel accounts in the org."""
    has_conversation = (
        db.query(Message.id)
        .filter(Message.org_id == auth.org.id, Message.lead_id == Lead.id)
        .exists()
    )
    leads = (
        db.query(Lead)
        .filter(Lead.org_id == auth.org.id, has_conversation)
        .order_by(Lead.updated_at.desc())
        .limit(200)
        .all()
    )
    from app.services.bale_identity import heal_bale_lead, heal_bale_link
    from app.services.lead_identity import heal_lead_row_external_id, sync_lead_contact_channels
    from app.services.thread_routing import ThreadRoute, build_routes

    healed = False
    gathered: list[tuple] = []

    for lead in leads:
        if heal_bale_lead(lead):
            db.add(lead)
            healed = True
        sync_lead_contact_channels(db, auth.org.id, lead)
        if heal_lead_row_external_id(lead):
            db.add(lead)
            healed = True
        last = (
            db.query(Message)
            .filter(Message.org_id == auth.org.id, Message.lead_id == lead.id)
            .order_by(Message.created_at.desc())
            .first()
        )
        links = (
            db.query(LeadAccountLink, ChannelAccount)
            .join(ChannelAccount, ChannelAccount.id == LeadAccountLink.account_id)
            .filter(LeadAccountLink.org_id == auth.org.id, LeadAccountLink.lead_id == lead.id)
            .all()
        )
        bale_ext = (lead.external_chat_id or "").strip()
        if bale_ext.startswith("bale:"):
            for row, _acc in links:
                if heal_bale_link(row, bale_ext):
                    db.add(row)
                    healed = True
        gathered.append((lead, last, links))
    if healed:
        db.commit()

    # Routing comes from the messages themselves, so it is read after the heals land.
    routes = build_routes(db, auth.org.id, [lead.id for lead, _, _ in gathered])

    out = []
    for lead, last, links in gathered:
        ai_meta = dict(getattr(lead, "ai_meta", None) or {})
        contact_channels = list(ai_meta.get("contact_channels") or [])
        if not contact_channels and lead.source_channel:
            contact_channels = [lead.source_channel]
        route = routes.get(lead.id) or ThreadRoute()
        link_by_account = {link.account_id: link for link, _acc in links}

        def _link_field(account_id, name, fallback):
            link = link_by_account.get(account_id)
            return getattr(link, name) if link is not None else fallback

        out.append(
            {
                "lead": {
                    "id": lead.id,
                    "name": lead.name,
                    "phone": lead.phone,
                    "group_id": lead.group_id,
                    "external_chat_id": lead.external_chat_id,
                    "post_token": lead.post_token,
                    "source_channel": lead.source_channel,
                    "contact_channels": contact_channels,
                    "stage": lead.stage,
                    "assignee_id": lead.assignee_id,
                    "tags": lead.tags or [],
                    "lead_score": float(getattr(lead, "lead_score", 0) or 0),
                    "ai_meta": dict(getattr(lead, "ai_meta", None) or {}),
                    "bot_paused": bool(lead.bot_paused),
                    "notes": lead.notes or "",
                },
                "accounts": [
                    {
                        "account_id": acc.account_id,
                        "chat_name": _link_field(acc.account_id, "chat_name", ""),
                        "external_chat_id": _link_field(
                            acc.account_id, "external_chat_id", None
                        ),
                        "channel": acc.channel,
                        "account_label": acc.account_label,
                        "linked": acc.linked,
                        "message_count": acc.message_count,
                        "last_at": acc.last_at.isoformat() if acc.last_at else "",
                        "inbound_last_at": (
                            acc.inbound_last_at.isoformat() if acc.inbound_last_at else ""
                        ),
                    }
                    for acc in route.accounts
                ],
                "reply_account_id": route.reply_account_id,
                "reply_channel": (route.reply.channel if route.reply else ""),
                "reply_account_label": (route.reply.account_label if route.reply else ""),
                "reply_reason": route.reply_reason,
                "last_message": _to_out(last) if last else None,
            }
        )

    showcase_ids = {
        row[0]
        for row in db.query(Message.lead_id)
        .filter(
            Message.org_id == auth.org.id,
            Message.wa_message_id.like("demo-chat-%"),
        )
        .distinct()
        .all()
    }

    def _thread_rank(item: dict) -> tuple:
        lead_id = item["lead"]["id"]
        has_showcase = lead_id in showcase_ids
        last = item["last_message"]
        has_last = last is not None
        last_at = ""
        if last is not None and getattr(last, "created_at", None):
            last_at = str(last.created_at)
        # Lower rank tuple sorts first; reverse=True → showcase on top, then newest
        return (0 if has_showcase else (1 if has_last else 2), last_at)

    out.sort(key=_thread_rank, reverse=True)
    return out


@router.post("/send", response_model=OutboundJobOut)
def send_message(body: SendMessageIn, auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    limits = plan_limits(auth.org.plan)
    if body.sender_type == "ai" and not limits["ai_auto_send"]:
        raise HTTPException(status_code=402, detail="پلن شما ارسال خودکار AI ندارد")

    from app.services.thread_routing import resolve_reply_account
    from app.services.wa_jid import channel_type_label, resolve_target_jid

    lead = None
    if body.lead_id:
        lead = db.query(Lead).filter(Lead.id == body.lead_id, Lead.org_id == auth.org.id).first()

    account_id = body.account_id or ""
    if lead is not None:
        # The panel may send a stale pick; the conversation decides the line it is answered on.
        account_id, _route = resolve_reply_account(db, auth.org.id, lead.id, account_id)
        if not account_id:
            raise HTTPException(
                status_code=400,
                detail="این گفتگو هنوز روی هیچ خطی در دسترس نیست؛ ابتدا پیامی از مشتری دریافت شود",
            )

    acc = (
        db.query(ChannelAccount)
        .filter(ChannelAccount.id == account_id, ChannelAccount.org_id == auth.org.id)
        .first()
    )
    if not acc:
        raise HTTPException(status_code=404, detail="اکانت کانال یافت نشد")
    if (getattr(acc, "hosting", "server") or "server").strip().lower() == "edge":
        # This line is paired on the customer's own machine and this phase has no channel
        # from the panel to it, so the message would sit queued until the laptop woke up.
        raise HTTPException(
            status_code=409,
            detail="این خط روی رایانهٔ خود مشتری اجرا می‌شود؛ ارسال از پنل برای آن باز نیست",
        )

    link = None
    if lead is not None:
        link = (
            db.query(LeadAccountLink)
            .filter(
                LeadAccountLink.org_id == auth.org.id,
                LeadAccountLink.lead_id == lead.id,
                LeadAccountLink.account_id == account_id,
            )
            .first()
        )

    target_jid = resolve_target_jid(lead, link, account_channel=channel_type_label(acc))
    if lead is not None and not target_jid:
        # resolve_target_jid only returns an address shaped for this channel, so empty means
        # this lead genuinely has no reachable id on the line we were about to send from.
        raise HTTPException(
            status_code=400,
            detail=f"این مخاطب روی «{channel_type_label(acc)}» آدرس قابل‌ارسال ندارد",
        )
    media_type, media_url, media_name = _sanitize_media_outbound(acc, body)
    buttons_json = _sanitize_buttons_outbound(acc, body)
    product_json = ""
    poll_json = ""
    location_json = ""
    scheduled_at = _sanitize_scheduled_outbound(body)
    message_body = body.body
    message_media_type = media_type
    message_media_url = media_url
    message_delivery = "pending"
    if body.product:
        product_json, product_display = _sanitize_product_outbound(acc, body)
        # Product cards render from product_json on the panel; the Message row
        # keeps a human-readable display body so threads stay readable.
        message_body = product_display
        message_media_type = "product"
        message_media_url = (body.product.image_url or "").strip()
    if body.poll:
        poll_json, poll_display = _sanitize_poll_outbound(acc, body)
        # Polls render as plain text (📊-prefixed) so links/lines stay readable
        message_body = poll_display
        message_media_type = ""
    if body.location:
        location_json, location_display = _sanitize_location_outbound(acc, body)
        message_body = location_display
        message_media_type = ""
    if scheduled_at:
        message_delivery = "scheduled"
    job = OutboundJob(
        org_id=auth.org.id,
        account_id=account_id,
        lead_id=body.lead_id,
        target_name=body.target_name,
        target_jid=target_jid,
        body=body.body,
        media_type=media_type,
        media_url=media_url,
        media_name=media_name,
        buttons_json=buttons_json,
        product_json=product_json,
        poll_json=poll_json,
        location_json=location_json,
        scheduled_at=scheduled_at,
        sender_type=SenderType(body.sender_type),
        created_by_id=auth.user.id,
        status=OutboundStatus.queued,
    )
    db.add(job)
    db.flush()

    if body.lead_id:
        db.add(
            Message(
                org_id=auth.org.id,
                account_id=account_id,
                lead_id=body.lead_id,
                direction=MessageDirection.outbound,
                sender_type=SenderType(body.sender_type),
                body=message_body,
                media_type=message_media_type,
                media_url=message_media_url,
                agent_id=auth.user.id if body.sender_type == "agent" else None,
                delivery_status=message_delivery,
                source=Message.SOURCE_APP,
            )
        )

    db.commit()
    db.refresh(job)
    try:
        from app.services.sse_hub import publish_job_ready

        publish_job_ready(
            account_id, job_id=job.id, reason="manual_send", org_id=auth.org.id
        )
    except Exception:  # noqa: BLE001
        pass
    enqueue("outbound_send", {"job_id": job.id, "org_id": auth.org.id})
    return OutboundJobOut(
        id=job.id,
        account_id=job.account_id,
        lead_id=job.lead_id,
        target_name=job.target_name,
        body=job.body,
        sender_type=job.sender_type.value,
        status=job.status.value,
        target_jid=getattr(job, "target_jid", "") or "",
    )
