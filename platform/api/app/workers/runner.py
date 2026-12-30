"""Background workers for embed / auto_reply queues."""

from __future__ import annotations

from app.services.stdio_utf8 import configure_stdio, safe_print

configure_stdio()

import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from app.database import SessionLocal
from app.models import (
    AiPolicy,
    KnowledgeWebJob,
    Lead,
    LeadAccountLink,
    Message,
    MessageDirection,
    Organization,
    OutboundJob,
    OutboundStatus,
    SenderType,
)
from app.services.ai_reply import generate_reply, message_text
from app.services.persona import effective_policy, resolve_persona
from app.services.queue import dequeue, dequeue_due
from app.services.reply_trace import link_job_trace, trace_event

_LOCK_DIR = Path(__file__).resolve().parents[2] / "data" / "locks"
_LOCK_STALE_SEC = 300  # allow retry if a prior auto_reply crashed mid-flight


def _lock_path(message_id: str) -> Path:
    return _LOCK_DIR / f"ar_{message_id.strip()}.lock"


def _release_lock(message_id: str) -> None:
    mid = (message_id or "").strip()
    if not mid:
        return
    try:
        _lock_path(mid).unlink(missing_ok=True)
    except OSError:
        pass


def _enrich_lock_path(message_id: str) -> Path:
    return _LOCK_DIR / f"en_{message_id.strip()}.lock"


def _try_lock_enrich(message_id: str) -> bool:
    mid = (message_id or "").strip()
    if not mid:
        return True
    _LOCK_DIR.mkdir(parents=True, exist_ok=True)
    path = _enrich_lock_path(mid)
    if path.exists():
        try:
            age = time.time() - path.stat().st_mtime
            if age >= _LOCK_STALE_SEC:
                path.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(time.time()).encode("ascii", errors="ignore"))
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except OSError:
        return True


def _release_enrich_lock(message_id: str) -> None:
    mid = (message_id or "").strip()
    if not mid:
        return
    try:
        _enrich_lock_path(mid).unlink(missing_ok=True)
    except OSError:
        pass


def _try_lock_message(message_id: str) -> bool:
    """Prevent duplicate auto_reply for the same inbound message (Windows-safe)."""
    mid = (message_id or "").strip()
    if not mid:
        return False
    _LOCK_DIR.mkdir(parents=True, exist_ok=True)
    path = _lock_path(mid)
    if path.exists():
        try:
            age = time.time() - path.stat().st_mtime
            if age >= _LOCK_STALE_SEC:
                path.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(time.time()).encode("ascii", errors="ignore"))
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except OSError:
        return True  # if lock filesystem fails, still try to reply


def _outbound_target(lead: Lead, link: LeadAccountLink | None = None) -> str:
    """Prefer Divar/WA chat id over display name so the extension can open the right chat."""
    from app.services.wa_jid import resolve_outbound_target

    return resolve_outbound_target(lead, link)


def _notify_paused(lead: Lead | None, msg: Message | None) -> None:
    """
    Best-effort: tell the WA connector to stop the typing indicator for this
    chat. The connector starts composing at ingest time; whenever the reply
    pipeline decides NOT to send anything, someone must clear "typing…" or the
    customer keeps seeing it for the full composing window.
    """
    if lead is None or msg is None:
        return
    try:
        from sqlalchemy.orm import Session as _S

        db: _S = SessionLocal()
        try:
            link = (
                db.query(LeadAccountLink)
                .filter(
                    LeadAccountLink.org_id == lead.org_id,
                    LeadAccountLink.lead_id == lead.id,
                    LeadAccountLink.account_id == msg.account_id,
                )
                .first()
            ) or (
                db.query(LeadAccountLink)
                .filter(
                    LeadAccountLink.org_id == lead.org_id,
                    LeadAccountLink.lead_id == lead.id,
                )
                .first()
            )
        finally:
            db.close()
        if not link or not link.account_id:
            return
        target = _outbound_target(lead, link)
        if not target or "@" not in target:
            return
        from app.services.wa_connector_client import wa_connector_base_url
        import threading

        import httpx

        def _fire() -> None:
            try:
                httpx.post(
                    f"{wa_connector_base_url()}/presence/{link.account_id}",
                    json={"action": "paused", "jid": target},
                    timeout=3.0,
                )
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_fire, daemon=True).start()
    except Exception:  # noqa: BLE001
        pass


# Lines that carry no letters/digits at all — pure emoji/symbol decoration the
# model sometimes appends; WhatsApp renders those like stickers.
_DECORATIVE_LINE_RE = re.compile(r"^[\W_]+$", re.UNICODE)


def _strip_decorative_lines(text: str) -> str:
    if not text:
        return text
    lines = [
        ln
        for ln in text.splitlines()
        if not _DECORATIVE_LINE_RE.match(ln.strip())
    ]
    return "\n".join(lines).strip()


def _auto_reply_result(status: str, reason: str = "", job_id: str = "") -> dict:
    return {
        "status": status,
        "reason": reason or "",
        "job_id": job_id or "",
    }


def handle_transcribe(payload: dict) -> dict:
    """Turn an inbound voice note into text, then let the normal reply flow run.

    Ingest defers here because the provider call costs seconds; the reply it unlocks is
    queued rather than run inline, so one voice note is still exactly one AI turn.
    """
    message_id = str(payload.get("message_id") or "")
    trace_id = str(payload.get("trace_id") or "")
    trace_event(trace_id, "transcribe_start", message_id=message_id)
    if not _try_lock_message(message_id):
        trace_event(trace_id, "transcribe_skip", reason="already_processing")
        return {"status": "skipped", "reason": "already_processing"}
    db = SessionLocal()
    try:
        from app.services import stt as stt_service
        from app.services.queue import enqueue

        msg = db.get(Message, message_id)
        if not msg:
            trace_event(trace_id, "transcribe_skip", reason="message_missing")
            return {"status": "skipped", "reason": "message_missing"}
        if (getattr(msg, "transcription", "") or "").strip():
            trace_event(trace_id, "transcribe_skip", reason="already_transcribed")
            return {"status": "skipped", "reason": "already_transcribed"}

        org_id = str(msg.org_id or payload.get("org_id") or "")
        try:
            out = stt_service.transcribe_message_bytes(db, org_id, msg)
        except Exception as exc:  # noqa: BLE001 — a failed call must not eat the message
            trace_event(trace_id, "transcribe_error", detail=str(exc)[:200])
            safe_print(f"[worker] transcribe error message={message_id}: {type(exc).__name__}")
            return {"status": "error", "reason": "provider_error"}

        if (getattr(msg, "source", "") or "") == Message.SOURCE_EDGE:
            # The note came up for one purpose, and the laptop keeps the recording itself.
            msg.media_url = ""
            db.commit()
            trace_event(
                trace_id,
                "edge_voice_scrubbed",
                message_id=msg.id,
                bytes_in=int(out.get("bytes_in") or 0),
            )

        text = str(out.get("text") or "")
        if not text:
            stt_service.record_event(
                org_id=org_id,
                lead_id=str(msg.lead_id or ""),
                message_id=msg.id,
                model=str(out.get("model") or ""),
                seconds=0.0,
                bytes_in=int(out.get("bytes_in") or 0),
                cost_toman=0.0,
                duration_ms=int(out.get("duration_ms") or 0),
                success=False,
                error=str(out.get("rejected") or "empty_transcript"),
            )
            trace_event(
                trace_id,
                "transcribe_empty",
                bytes_in=out.get("bytes_in", 0),
                reason=out.get("rejected") or "empty_transcript",
            )
            return {"status": "skipped", "reason": str(out.get("rejected") or "empty_transcript")}

        msg.transcription = text
        body = (msg.body or "").strip()
        if body.startswith("[") and body.endswith("]") and len(body) <= 24:
            msg.body = text
        db.commit()

        stt_service.record_event(
            org_id=org_id,
            lead_id=str(msg.lead_id or ""),
            message_id=msg.id,
            model=str(out.get("model") or ""),
            seconds=float(out.get("seconds") or 0.0),
            bytes_in=int(out.get("bytes_in") or 0),
            cost_toman=float(out.get("cost_toman") or 0.0),
            duration_ms=int(out.get("duration_ms") or 0),
            success=True,
        )
        trace_event(
            trace_id,
            "transcribe_ok",
            model=out.get("model"),
            seconds=out.get("seconds"),
            cost_toman=out.get("cost_toman"),
            chars=len(text),
        )
        safe_print(
            f"[worker] transcribed message={message_id} model={out.get('model')} "
            f"seconds={out.get('seconds')} cost={out.get('cost_toman')}T"
        )

        enqueue(
            "lead_enrich",
            {"org_id": org_id, "lead_id": str(msg.lead_id or ""), "message_id": msg.id, "body": text},
        )
        enqueue(
            "auto_reply",
            {
                "org_id": org_id,
                "lead_id": str(msg.lead_id or ""),
                "message_id": msg.id,
                "trace_id": trace_id,
                "chat_type": str(payload.get("chat_type") or ""),
                "group_id": str(payload.get("group_id") or ""),
                "external_chat_id": str(payload.get("external_chat_id") or ""),
            },
        )
        return {"status": "transcribed", "chars": len(text), "cost_toman": out.get("cost_toman")}
    finally:
        db.close()
        _release_lock(message_id)


def handle_auto_reply(payload: dict) -> dict:
    message_id = str(payload.get("message_id") or "")
    trace_id = str(payload.get("trace_id") or "")
    trace_event(trace_id, "auto_reply_start", message_id=message_id)
    if not _try_lock_message(message_id):
        trace_event(trace_id, "auto_reply_skip", reason="already_processing")
        safe_print(f"[worker] auto_reply skip: already processing message={message_id}")
        return _auto_reply_result("skipped", "already_processing")
    db = SessionLocal()
    try:
        org = db.get(Organization, payload["org_id"])
        if not org:
            trace_event(trace_id, "auto_reply_skip", reason="org_missing")
            return _auto_reply_result("skipped", "org_missing")
        lead = db.get(Lead, payload["lead_id"])
        msg = db.get(Message, payload["message_id"])
        policy = db.query(AiPolicy).filter(AiPolicy.org_id == org.id).first()
        # The workspace of the line that received the message gets a say, and it can only ever
        # narrow what the organization already allowed. At inherit this hands back `policy` itself,
        # so a number without a workspace answers exactly as it did before workspaces existed.
        persona = resolve_persona(
            db,
            org_id=org.id,
            account_id=str(msg.account_id or "") if msg else "",
            lead=lead,
        )
        gate = effective_policy(policy, persona)
        if persona is not None:
            trace_event(
                trace_id,
                "auto_reply_workspace",
                persona_id=persona.id,
                auto_send_enabled=bool(gate.auto_send_enabled),
                min_confidence=float(gate.min_confidence or 0),
            )
        if not gate or not gate.auto_send_enabled:
            trace_event(trace_id, "auto_reply_skip", reason="auto_send_disabled")
            safe_print(f"[worker] auto_reply skip: auto_send disabled org={payload.get('org_id')}")
            _notify_paused(lead, msg)
            return _auto_reply_result("skipped", "auto_send_disabled")
        if not lead or not msg or lead.bot_paused:
            if lead and lead.bot_paused:
                trace_event(trace_id, "auto_reply_skip", reason="bot_paused")
                safe_print(f"[worker] auto_reply skip: bot_paused lead={lead.id}")
                _notify_paused(lead, msg)
                return _auto_reply_result("skipped", "bot_paused")
            trace_event(trace_id, "auto_reply_skip", reason="lead_or_msg_missing")
            return _auto_reply_result("skipped", "lead_or_msg_missing")
        # A voice note is content once it has a transcript; the `[پیام صوتی]` placeholder is not.
        said = message_text(msg)
        if said in ("", "(sync)", "[]"):
            trace_event(trace_id, "auto_reply_skip", reason="empty_body")
            _notify_paused(lead, msg)
            return _auto_reply_result("skipped", "empty_body")
        if said.startswith("[") and said.endswith("]") and len(said) <= 24:
            # Media placeholder like [استیکر] — no text for RAG reply
            trace_event(trace_id, "auto_reply_skip", reason="media_placeholder")
            _notify_paused(lead, msg)
            return _auto_reply_result("skipped", "media_placeholder")
        if lead.stage not in (gate.allowed_stages or []):
            trace_event(
                trace_id,
                "auto_reply_skip",
                reason="stage_not_allowed",
                lead_stage=lead.stage,
            )
            safe_print(
                f"[worker] auto_reply skip: stage={lead.stage!r} "
                f"allowed={gate.allowed_stages} lead={lead.id}"
            )
            _notify_paused(lead, msg)
            return _auto_reply_result("skipped", "stage_not_allowed")
        from app.services.group_reply import evaluate_group_auto_reply, lead_looks_like_group

        is_group = lead_looks_like_group(
            lead,
            chat_type=str(payload.get("chat_type") or lead.chat_type or ""),
            group_id=str(payload.get("group_id") or lead.group_id or ""),
            external_chat_id=str(
                payload.get("external_chat_id") or lead.external_chat_id or ""
            ),
        )
        if is_group:
            # Group mode is an organization switch; a workspace mutes its lines, it does not
            # re-decide who may answer in a group.
            allow_group, group_reason = evaluate_group_auto_reply(policy, said)
            if not allow_group:
                trace_event(trace_id, "auto_reply_skip", reason=group_reason)
                safe_print(
                    f"[worker] auto_reply skip: {group_reason} lead={lead.id}"
                )
                _notify_paused(lead, msg)
                return _auto_reply_result("skipped", group_reason)
            trace_event(trace_id, "group_keyword_matched", reason=group_reason)

        # Idempotent: already queued an AI reply for THIS inbound message (short window).
        # Do not use open-ended created_at >= msg.created_at — later replies to other
        # messages on the same lead would permanently block older / deduped ones.
        from datetime import timedelta

        window_end = msg.created_at + timedelta(minutes=3)
        already = (
            db.query(OutboundJob)
            .filter(
                OutboundJob.org_id == org.id,
                OutboundJob.lead_id == lead.id,
                OutboundJob.sender_type == SenderType.ai,
                OutboundJob.created_at >= msg.created_at,
                OutboundJob.created_at <= window_end,
            )
            .first()
        )
        if already:
            trace_event(trace_id, "auto_reply_skip", reason="already_queued")
            _notify_paused(lead, msg)
            return _auto_reply_result("skipped", "already_queued", job_id=already.id)

        trace_event(trace_id, "ai_generate_start", lead_id=lead.id)
        result = generate_reply(
            db, org_id=org.id, lead=lead, message=said, account_id=msg.account_id or ""
        )
        reply_preview = str(result.get("reply") or "")[:120]
        trace_event(
            trace_id,
            "ai_generate_done",
            provider=result.get("provider"),
            confidence=result.get("confidence"),
            knowledge_hits=result.get("knowledge_hits", 0),
            knowledge_top_score=result.get("knowledge_top_score", 0),
            reply_preview=reply_preview,
            fallback_reason=result.get("fallback_reason") or "",
            error_detail=result.get("error_detail") or "",
        )

        from app.services.policy_gates import meets_min_confidence, within_business_hours
        from app.services.ai_events import record_ai_event

        if not within_business_hours(gate):
            record_ai_event(
                db,
                org_id=org.id,
                event_type="auto_reply_skip",
                lead_id=lead.id,
                payload={"reason": "outside_business_hours"},
            )
            db.commit()
            trace_event(trace_id, "auto_reply_skip", reason="outside_business_hours")
            safe_print(f"[worker] auto_reply skip: outside_business_hours lead={lead.id}")
            _notify_paused(lead, msg)
            return _auto_reply_result("skipped", "outside_business_hours")

        conf = float(result.get("confidence") or 0)
        # Intentional provider-fallback copy must still go out when auto_send is on.
        # Otherwise WA shows read+typing and never delivers the configured fallback text.
        is_fallback = bool(result.get("fallback_reason")) or str(
            result.get("provider") or ""
        ).strip().lower() == "fallback"
        if not is_fallback and not meets_min_confidence(gate, conf):
            record_ai_event(
                db,
                org_id=org.id,
                event_type="auto_reply_skip",
                lead_id=lead.id,
                payload={
                    "reason": "below_min_confidence",
                    "confidence": conf,
                    "min_confidence": float(gate.min_confidence or 0),
                },
            )
            # Soft signal only — do not mark needs_human (that triggers risk UI / escalation)
            tags = list(lead.tags or [])
            if "follow_up" not in tags:
                tags.append("follow_up")
                lead.tags = tags
                db.add(lead)
            db.commit()
            trace_event(
                trace_id,
                "auto_reply_skip",
                reason="below_min_confidence",
                confidence=conf,
            )
            safe_print(
                f"[worker] auto_reply skip: below_min_confidence "
                f"conf={conf} min={gate.min_confidence} lead={lead.id}"
            )
            _notify_paused(lead, msg)
            return _auto_reply_result("skipped", "below_min_confidence")

        if is_fallback:
            safe_print(
                f"[worker] auto_reply using fallback text "
                f"reason={result.get('fallback_reason')!r} lead={lead.id}"
            )
            trace_event(
                trace_id,
                "auto_reply_fallback_send",
                reason=result.get("fallback_reason") or "fallback",
                confidence=conf,
            )

        # Prefer the same channel account that received the inbound message
        link = (
            db.query(LeadAccountLink)
            .filter(
                LeadAccountLink.org_id == org.id,
                LeadAccountLink.lead_id == lead.id,
                LeadAccountLink.account_id == msg.account_id,
            )
            .first()
        )
        if not link:
            # A link on another account belongs to another channel; handing its id to this
            # line would deliver the reply to whoever holds that address there.
            trace_event(trace_id, "auto_reply_no_link", account_id=msg.account_id)
        if not msg.account_id:
            trace_event(trace_id, "auto_reply_skip", reason="no_account_link")
            safe_print(f"[worker] auto_reply skip: no account on message lead={lead.id}")
            return _auto_reply_result("skipped", "no_account_link")

        # Do NOT mutate lead_account_links here — filling external_chat_id can hit
        # UNIQUE(org, account, external_chat_id) and abort the whole reply commit.
        # _outbound_target already falls back to lead.external_chat_id / phone / name.

        account_id = msg.account_id or link.account_id
        target = _outbound_target(lead, link)
        from app.models import ChannelAccount
        from app.services.lead_identity import heal_divar_peer_ids
        from app.services.wa_jid import channel_type_label, resolve_target_jid

        acc = db.get(ChannelAccount, account_id)
        if channel_type_label(acc) == "divar":
            heal_divar_peer_ids(db, org.id, lead)
            db.flush()
        reply = _strip_decorative_lines(str(result.get("reply") or "")) or result["reply"]
        if result.get("payment_included"):
            meta = dict(lead.ai_meta or {}) if isinstance(lead.ai_meta, dict) else {}
            meta["payment_cta_at"] = datetime.utcnow().isoformat()
            lead.ai_meta = meta
            db.add(lead)
            record_ai_event(
                db,
                org_id=org.id,
                event_type="payment_guidance_offered",
                lead_id=lead.id,
                payload={"message_id": msg.id, "confidence": conf},
            )
            trace_event(trace_id, "payment_guidance_offered", lead_id=lead.id)

        # The model spent seconds on this answer. If a person took the chat in that time —
        # from the phone or the panel — ours would land after theirs and talk over them.
        answered = (
            db.query(Message)
            .filter(
                Message.org_id == org.id,
                Message.lead_id == lead.id,
                Message.direction == MessageDirection.outbound,
                Message.sender_type != SenderType.ai,
                Message.created_at > msg.created_at,
            )
            .first()
        )
        if answered:
            record_ai_event(
                db,
                org_id=org.id,
                event_type="auto_reply_skip",
                lead_id=lead.id,
                payload={"reason": "answered_by_human", "message_id": answered.id},
            )
            db.commit()
            trace_event(trace_id, "auto_reply_skip", reason="answered_by_human")
            safe_print(f"[worker] auto_reply skip: a human answered first lead={lead.id}")
            return _auto_reply_result("skipped", "answered_by_human")

        job = OutboundJob(
            org_id=org.id,
            account_id=account_id,
            lead_id=lead.id,
            target_name=target,
            target_jid=resolve_target_jid(
                lead, link, account_channel=channel_type_label(acc)
            ),
            body=reply,
            sender_type=SenderType.ai,
            status=OutboundStatus.queued,
        )
        db.add(job)
        db.add(
            Message(
                org_id=org.id,
                account_id=account_id,
                lead_id=lead.id,
                direction=MessageDirection.outbound,
                sender_type=SenderType.ai,
                body=reply,
                delivery_status="pending",
                source=Message.SOURCE_APP,
            )
        )
        try:
            db.commit()
        except Exception as commit_err:  # noqa: BLE001
            db.rollback()
            trace_event(trace_id, "auto_reply_error", error=str(commit_err))
            safe_print(f"[worker] auto_reply commit error: {commit_err}")
            return _auto_reply_result("error", str(commit_err))
        link_job_trace(job.id, trace_id)
        try:
            from app.services.sse_hub import publish_job_ready

            publish_job_ready(
                account_id, job_id=job.id, reason="ai_reply", org_id=org.id
            )
        except Exception:  # noqa: BLE001
            pass
        trace_event(
            trace_id,
            "outbound_job_queued",
            job_id=job.id,
            target=target,
            provider=result.get("provider"),
        )
        safe_print(
            f"[worker] auto_reply queued job={job.id} lead={lead.id} "
            f"target={target!r} provider={result.get('provider')} "
            f"confidence={result.get('confidence')}"
        )
        try:
            from app.services.ai_events import record_ai_event

            record_ai_event(
                db,
                org_id=org.id,
                event_type="auto_reply_queued",
                lead_id=lead.id,
                payload={
                    "job_id": job.id,
                    "confidence": result.get("confidence"),
                    "provider": result.get("provider"),
                },
            )
            db.commit()
        except Exception:  # noqa: BLE001
            pass
        return _auto_reply_result(
            "queued",
            f"provider={result.get('provider')}",
            job_id=job.id,
        )
    except Exception as e:
        trace_event(trace_id, "auto_reply_error", error=str(e))
        safe_print(f"[worker] auto_reply error: {e}")
        return _auto_reply_result("error", str(e))
    finally:
        db.close()
        _release_lock(message_id)


def handle_lead_enrich(payload: dict) -> dict:
    """Async CRM enrichment: tags, notes, score, optional stage/task/escalate."""
    message_id = str(payload.get("message_id") or "")
    org_id = str(payload.get("org_id") or "")
    lead_id = str(payload.get("lead_id") or "")
    if message_id and not _try_lock_enrich(message_id):
        return {"status": "skipped", "reason": "already_processing"}
    db = SessionLocal()
    try:
        org = db.get(Organization, org_id)
        lead = db.get(Lead, lead_id)
        msg = db.get(Message, message_id) if message_id else None
        if not org or not lead:
            return {"status": "skipped", "reason": "org_or_lead_missing"}
        if msg and (msg.body or "").strip() in ("", "(sync)"):
            return {"status": "skipped", "reason": "empty_body"}

        # Idempotent: skip if already enriched for this message
        meta = dict(lead.ai_meta or {}) if isinstance(lead.ai_meta, dict) else {}
        if message_id and meta.get("last_message_id") == message_id:
            return {"status": "skipped", "reason": "already_enriched"}

        policy = db.query(AiPolicy).filter(AiPolicy.org_id == org.id).first()
        # Stage auto-apply and the confidence bar behind it follow the workspace of the line that
        # received the message, the same way the reply gate does.
        gate = effective_policy(
            policy,
            resolve_persona(
                db,
                org_id=org.id,
                account_id=str(msg.account_id or "") if msg else "",
                lead=lead,
            ),
        )
        from app.services.lead_enrich import apply_enrichment_to_lead, generate_enrichment
        from app.services.ai_events import record_ai_event

        body_text = (msg.body if msg else "") or str(payload.get("body") or "")
        enrichment = generate_enrichment(
            db, org_id=org.id, lead=lead, message=body_text
        )
        applied = apply_enrichment_to_lead(
            db,
            org_id=org.id,
            lead=lead,
            enrichment=enrichment,
            message_id=message_id,
            policy=gate,
        )
        db.add(lead)
        record_ai_event(
            db,
            org_id=org.id,
            event_type="lead_enriched",
            lead_id=lead.id,
            payload={
                "tags_added": applied.get("tags_added"),
                "lead_score": applied.get("lead_score"),
                "buying_intent": applied.get("buying_intent"),
                "sentiment": applied.get("sentiment"),
                "suggested_stage": applied.get("suggested_stage"),
                "stage_applied": applied.get("stage_applied"),
                "task_id": applied.get("task_id"),
                "escalated": applied.get("escalated"),
                "confidence": applied.get("confidence"),
            },
        )
        if applied.get("escalated"):
            record_ai_event(
                db,
                org_id=org.id,
                event_type="lead_escalated",
                lead_id=lead.id,
                payload={
                    "bot_paused": applied.get("bot_paused"),
                    "task_id": applied.get("task_id"),
                    "sentiment": applied.get("sentiment"),
                },
            )
        db.commit()

        # Hot-lead org signal for floating mascot / live UI
        try:
            intent = float(applied.get("buying_intent") or 0)
            tags = set(applied.get("tags") or lead.tags or [])
            hot = intent >= 75.0 or bool({"ready_to_buy", "high_intent"}.intersection(tags))
            if hot and not applied.get("escalated"):
                from app.services.sse_hub import publish_org_event

                publish_org_event(
                    org.id,
                    "hot_lead",
                    {
                        "lead_id": lead.id,
                        "name": (lead.name or "").strip() or "لید",
                        "buying_intent": intent,
                        "lead_score": applied.get("lead_score"),
                        "tags": sorted(tags.intersection({"ready_to_buy", "high_intent", "qualified"})),
                        "stage": lead.stage or "",
                    },
                )
        except Exception:  # noqa: BLE001
            pass

        safe_print(
            f"[worker] lead_enrich ok lead={lead.id} score={applied.get('lead_score')} "
            f"intent={applied.get('buying_intent')} tags={applied.get('tags_added')} "
            f"escalated={applied.get('escalated')}"
        )
        return {"status": "ok", **applied}
    except Exception as e:  # noqa: BLE001
        db.rollback()
        safe_print(f"[worker] lead_enrich error: {e}")
        return {"status": "error", "reason": str(e)}
    finally:
        db.close()
        if message_id:
            _release_enrich_lock(message_id)


def handle_campaign_send(payload: dict) -> dict:
    """Process one campaign: create outbound jobs for matching pending sends."""
    campaign_id = str(payload.get("campaign_id") or "")
    org_id = str(payload.get("org_id") or "")
    db = SessionLocal()
    try:
        from app.models import (
            Campaign,
            CampaignSend,
            ChannelAccount,
            LeadAccountLink,
            OutboundJob,
            OutboundStatus,
            SenderType,
        )
        from app.services.queue import enqueue
        from app.services.wa_jid import channel_type_label, resolve_outbound_target, resolve_target_jid
        from app.services.policy_gates import within_business_hours

        camp = db.get(Campaign, campaign_id)
        if not camp or camp.org_id != org_id:
            return {"status": "skipped", "reason": "campaign_missing"}
        if camp.status not in ("running", "queued"):
            return {"status": "skipped", "reason": f"status_{camp.status}"}

        # Campaign hours stay organization-level: a send there is something the owner started by
        # hand, not an automatic answer, and muting a workspace must not cancel a schedule.
        policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()
        if not within_business_hours(policy):
            # leave running; worker will retry later
            return {"status": "deferred", "reason": "outside_business_hours"}

        acc = db.get(ChannelAccount, camp.channel_account_id) if camp.channel_account_id else None
        if not acc or acc.org_id != org_id:
            camp.status = "paused"
            db.add(camp)
            db.commit()
            return {"status": "error", "reason": "account_missing"}

        pending = (
            db.query(CampaignSend)
            .filter(
                CampaignSend.campaign_id == camp.id,
                CampaignSend.status == "pending",
            )
            .limit(40)
            .all()
        )
        if not pending:
            open_n = (
                db.query(CampaignSend)
                .filter(
                    CampaignSend.campaign_id == camp.id,
                    CampaignSend.status.in_(("pending", "queued")),
                )
                .count()
            )
            if open_n == 0:
                camp.status = "done"
                camp.finished_at = datetime.utcnow()
                db.add(camp)
                db.commit()
                return {"status": "done"}
            # Jobs still with connector — wait for completions
            return {"status": "waiting_connector", "open": open_n}

        from app.services.campaign_send import render_campaign_body

        body_tpl = (camp.message_template or "").strip()
        queued = 0
        for row in pending:
            lead = db.get(Lead, row.lead_id)
            if not lead:
                row.status = "skipped"
                row.error = "lead_missing"
                db.add(row)
                continue
            if (lead.chat_type or "").lower() == "group":
                seg = camp.segment_json or {}
                if not seg.get("include_groups"):
                    row.status = "skipped"
                    row.error = "group_excluded"
                    db.add(row)
                    continue
            link = (
                db.query(LeadAccountLink)
                .filter(
                    LeadAccountLink.org_id == org_id,
                    LeadAccountLink.lead_id == lead.id,
                    LeadAccountLink.account_id == acc.id,
                )
                .first()
            )
            if not link:
                # The campaign line never carried this conversation. Reach the buyer on the
                # line they actually use instead of borrowing an id from another channel.
                from app.services.thread_routing import route_for_lead

                routed = route_for_lead(db, org_id, lead.id).reply
                if routed is not None and routed.linked:
                    link = (
                        db.query(LeadAccountLink)
                        .filter(
                            LeadAccountLink.org_id == org_id,
                            LeadAccountLink.lead_id == lead.id,
                            LeadAccountLink.account_id == routed.account_id,
                        )
                        .first()
                    )
            account_id = (link.account_id if link else None) or acc.id
            job_acc = db.get(ChannelAccount, account_id)
            target = resolve_outbound_target(lead, link)
            body = render_campaign_body(body_tpl, lead)
            job = OutboundJob(
                org_id=org_id,
                account_id=account_id,
                lead_id=lead.id,
                target_name=target,
                target_jid=resolve_target_jid(
                    lead, link, account_channel=channel_type_label(job_acc)
                ),
                body=body,
                sender_type=SenderType.agent,
                created_by_id=camp.created_by_id,
                status=OutboundStatus.queued,
            )
            db.add(job)
            db.flush()
            db.add(
                Message(
                    org_id=org_id,
                    account_id=account_id,
                    lead_id=lead.id,
                    direction=MessageDirection.outbound,
                    sender_type=SenderType.agent,
                    body=body,
                    source=Message.SOURCE_APP,
                )
            )
            row.status = "queued"
            row.job_id = job.id
            db.add(row)
            enqueue("outbound_send", {"job_id": job.id, "org_id": org_id})
            queued += 1
            try:
                from app.services.sse_hub import publish_job_ready

                publish_job_ready(
                    account_id, job_id=job.id, reason="campaign_send", org_id=org_id
                )
            except Exception:  # noqa: BLE001
                pass

        remaining = (
            db.query(CampaignSend)
            .filter(CampaignSend.campaign_id == camp.id, CampaignSend.status == "pending")
            .count()
        )
        # Keep running while connector still has queued jobs — finish only when all
        # rows are terminal (sent / failed / skipped).
        open_n = (
            db.query(CampaignSend)
            .filter(
                CampaignSend.campaign_id == camp.id,
                CampaignSend.status.in_(("pending", "queued")),
            )
            .count()
        )
        if open_n == 0:
            camp.status = "done"
            camp.finished_at = datetime.utcnow()
        else:
            camp.status = "running"
            if remaining > 0:
                enqueue("campaign_send", {"campaign_id": camp.id, "org_id": org_id})
        db.add(camp)
        db.commit()
        return {"status": "ok", "queued": queued, "remaining": remaining}
    except Exception as e:  # noqa: BLE001
        db.rollback()
        safe_print(f"[worker] campaign_send error: {e}")
        return {"status": "error", "reason": str(e)}
    finally:
        db.close()


def handle_follow_up(payload: dict) -> dict:
    """Delayed silent-follow-up after unanswered inbound."""
    db = SessionLocal()
    try:
        from app.services.follow_up_seq import handle_follow_up_job
        from app.services.ai_events import record_ai_event

        result = handle_follow_up_job(db, payload)
        if result.get("status") == "queued":
            record_ai_event(
                db,
                org_id=str(payload.get("org_id") or ""),
                event_type="follow_up_queued",
                lead_id=str(payload.get("lead_id") or ""),
                payload={
                    "job_id": result.get("job_id"),
                    "step": result.get("step"),
                    "next_step": result.get("next_step"),
                },
            )
        db.commit()
        safe_print(
            f"[worker] follow_up {result.get('status')} lead={payload.get('lead_id')} "
            f"step={payload.get('step')} reason={result.get('reason', '')}"
        )
        return result
    except Exception as e:  # noqa: BLE001
        db.rollback()
        safe_print(f"[worker] follow_up error: {e}")
        return {"status": "error", "reason": str(e)}
    finally:
        db.close()


_SYNC_SCAN_INTERVAL_SEC = 60
_last_sync_scan = 0.0


def _maybe_queue_due_sync() -> None:
    """Re-queue web import jobs whose auto-sync interval has elapsed.

    The same job row is reused (no history flooding): pending → running → done
    re-indexes the existing doc, and a sync failure keeps sync_enabled so the
    next interval retries it.
    """
    global _last_sync_scan
    now_ts = time.time()
    if now_ts - _last_sync_scan < _SYNC_SCAN_INTERVAL_SEC:
        return
    _last_sync_scan = now_ts
    db = SessionLocal()
    try:
        candidates = (
            db.query(KnowledgeWebJob)
            .filter(
                KnowledgeWebJob.kind == "web",
                KnowledgeWebJob.sync_enabled.is_(True),
                KnowledgeWebJob.status.in_(("done", "error")),
            )
            .limit(100)
            .all()
        )
        now = datetime.utcnow()
        due = []
        for job in candidates:
            base = job.last_synced_at or job.finished_at or job.created_at
            if base and (now - base).total_seconds() >= max(int(job.interval_hours or 24), 1) * 3600:
                due.append(job)
        if not due:
            return
        for job in due:
            job.status = "pending"
            job.error = ""
        db.commit()
        safe_print(f"[worker] kb_import auto-sync requeued {len(due)} job(s)")
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        safe_print(f"[worker] kb_import sync scan error: {exc}")
    finally:
        db.close()


def _next_kb_web_job() -> str:
    """Oldest pending KB web job; reclaim jobs stuck running (worker restart mid-fetch)."""
    db = SessionLocal()
    try:
        cutoff = datetime.utcnow() - timedelta(minutes=10)
        stuck = (
            db.query(KnowledgeWebJob)
            .filter(KnowledgeWebJob.status == "running", KnowledgeWebJob.created_at < cutoff)
            .all()
        )
        if stuck:
            for row in stuck:
                row.status = "pending"
            db.commit()
        row = (
            db.query(KnowledgeWebJob.id)
            .filter(KnowledgeWebJob.status == "pending")
            .order_by(KnowledgeWebJob.created_at.asc())
            .first()
        )
        return row[0] if row else ""
    except Exception:  # noqa: BLE001
        return ""
    finally:
        db.close()


def handle_kb_import(job_id: str) -> None:
    from app.services.kb_import import process_import_job

    db = SessionLocal()
    try:
        status = process_import_job(db, job_id=job_id)
        safe_print(f"[worker] kb_import job={job_id} status={status}")
    except Exception as exc:  # noqa: BLE001
        safe_print(f"[worker] kb_import job={job_id} error: {exc}")
        db.rollback()
        try:
            job = db.get(KnowledgeWebJob, job_id)
            if job and job.status not in ("done", "error"):
                job.status = "error"
                job.error = str(exc)[:500]
                job.finished_at = datetime.utcnow()
                db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
    finally:
        db.close()


def main() -> None:
    safe_print("[worker] started")
    while True:
        job = dequeue("auto_reply")
        if job:
            handle_auto_reply(job)
            continue
        enrich_job = dequeue("lead_enrich")
        if enrich_job:
            handle_lead_enrich(enrich_job)
            continue
        # A voice note costs seconds of provider time; it sits behind typed replies.
        voice_job = dequeue("transcribe")
        if voice_job:
            handle_transcribe(voice_job)
            continue
        follow_job = dequeue_due("follow_up")
        if follow_job:
            handle_follow_up(follow_job)
            continue
        camp_job = dequeue("campaign_send")
        if camp_job:
            handle_campaign_send(camp_job)
            continue
        # drain embed — retry Pinecone upsert when upload-time push failed
        embed_job = dequeue("embed")
        if embed_job:
            doc_id = str(embed_job.get("doc_id") or "")
            org_id = str(embed_job.get("org_id") or "")
            already_ok = bool(embed_job.get("pinecone_ok"))
            if already_ok:
                safe_print(f"[worker] embed ack (pinecone ok) doc={doc_id}")
                continue
            if not doc_id or not org_id:
                safe_print(f"[worker] embed skip incomplete job={embed_job}")
                continue
            db = SessionLocal()
            try:
                from app.services import pinecone_kb
                from app.services.ai_reply import org_platform_infra_allowed

                if not pinecone_kb.is_configured(db) or not org_platform_infra_allowed(db, org_id):
                    safe_print(f"[worker] embed skip (no pinecone key or BYOK) doc={doc_id}")
                else:
                    n = pinecone_kb.upsert_doc_from_db(db, org_id=org_id, doc_id=doc_id)
                    safe_print(f"[worker] pinecone upsert doc={doc_id} chunks={n}")
            except Exception as exc:  # noqa: BLE001
                safe_print(f"[worker] pinecone upsert failed doc={doc_id}: {exc}")
            finally:
                db.close()
            continue

        crm_job = dequeue("crm_index")
        if crm_job:
            db = SessionLocal()
            try:
                from app.services.crm_index import handle_crm_index_job

                result = handle_crm_index_job(db, crm_job)
                safe_print(
                    f"[worker] crm_index "
                    f"org={crm_job.get('org_id')} type={crm_job.get('entity_type')} "
                    f"id={crm_job.get('entity_id')} result={result}"
                )
            except Exception as exc:  # noqa: BLE001
                safe_print(f"[worker] crm_index failed: {exc}")
            finally:
                db.close()
            continue

        # Nightly-ish team snapshot reconcile (cheap poll via Redis queue)
        reconcile = dequeue_due("crm_reconcile")
        if reconcile:
            org_id = str(reconcile.get("org_id") or "").strip()
            if org_id:
                db = SessionLocal()
                try:
                    from app.services.crm_index import upsert_team_snapshot

                    n = upsert_team_snapshot(db, org_id)
                    safe_print(f"[worker] crm_reconcile org={org_id} team={n}")
                except Exception as exc:  # noqa: BLE001
                    safe_print(f"[worker] crm_reconcile failed: {exc}")
                finally:
                    db.close()
            continue

        _maybe_queue_due_sync()
        web_id = _next_kb_web_job()
        if web_id:
            handle_kb_import(web_id)
            continue

        time.sleep(1)


if __name__ == "__main__":
    main()
