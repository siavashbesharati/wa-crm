from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, get_auth, require_roles
from app.models import AiPolicy, KnowledgeDoc, Lead, MemberRole, Message, OrgCoachProfile, CoachMessage
from app.schemas import (
    AiPolicyIn,
    KnowledgeIn,
    OrgAiCredentialIn,
    SuggestIn,
    SuggestOut,
    PirProfileIn,
    PirChatIn,
    PirOnboardingStartIn,
    PirOnboardingWidgetIn,
)
from app.services.ai_reply import (
    PROVIDERS,
    generate_reply,
    get_org_ai_settings,
    get_platform_ai_settings,
    llm_is_configured,
    retrieve_knowledge,
)
from app.services.wa_crypto import encrypt_text
from app.services.embeddings import chunk_text, embed_text
from app.services.group_reply import (
    GROUP_REPLY_KEYWORDS,
    normalize_group_keywords,
    normalize_group_reply_mode,
    resolve_group_reply_mode,
)
from app.services.queue import enqueue


def _policy_out(policy: AiPolicy, *, plan_allows_auto: bool = True, plan_allows_suggest: bool = True) -> dict:
    mode = resolve_group_reply_mode(policy)
    keywords = normalize_group_keywords(getattr(policy, "group_keywords", None))
    return {
        "auto_send_enabled": policy.auto_send_enabled,
        "group_auto_send_enabled": mode == GROUP_REPLY_KEYWORDS,
        "group_reply_mode": mode,
        "group_keywords": keywords,
        "min_confidence": policy.min_confidence,
        "allowed_stages": policy.allowed_stages or [],
        "business_hours_only": policy.business_hours_only,
        "hours_start": policy.hours_start,
        "hours_end": policy.hours_end,
        "agent_role": getattr(policy, "agent_role", "") or "",
        "system_prompt": getattr(policy, "system_prompt", "") or "",
        "fallback_message": getattr(policy, "fallback_message", "") or "",
        "auto_apply_stage": bool(getattr(policy, "auto_apply_stage", False)),
        "pause_bot_on_escalate": bool(getattr(policy, "pause_bot_on_escalate", True)),
        "plan_allows_auto": plan_allows_auto,
        "plan_allows_suggest": plan_allows_suggest,
    }


router = APIRouter(prefix="/ai", tags=["ai"])


@router.get("/taxonomy")
def taxonomy(_: AuthContext = Depends(get_auth)):
    from app.services.crm_taxonomy import (
        FUNNEL_STAGES,
        SENTIMENT_LABELS_FA,
        TAG_LABELS_FA,
    )

    return {
        "tags": [{"key": k, "label": v} for k, v in TAG_LABELS_FA.items()],
        "sentiments": [{"key": k, "label": v} for k, v in SENTIMENT_LABELS_FA.items()],
        "stages": list(FUNNEL_STAGES),
    }


@router.get("/policy")
def get_policy(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    from app.plans import plan_limits

    policy = db.query(AiPolicy).filter(AiPolicy.org_id == auth.org.id).first()
    if not policy:
        policy = AiPolicy(org_id=auth.org.id)
        db.add(policy)
        db.commit()
        db.refresh(policy)
    limits = plan_limits(auth.org.plan, db=db)
    return _policy_out(
        policy,
        plan_allows_auto=bool(limits.get("ai_auto_send", False)),
        plan_allows_suggest=bool(limits.get("ai_suggest", True)),
    )


def _org_ai_credentials_out(db: Session, org_id: str, policy: AiPolicy | None) -> dict:
    from app.services import openai_compat

    platform = get_platform_ai_settings(db)
    settings = get_org_ai_settings(db, org_id, policy=policy, platform=platform)
    provider = str(settings.get("provider") or "openai_compatible")
    return {
        "provider": provider,
        "base_url": str(settings.get("base_url") or ""),
        "model": str(settings.get("model") or ""),
        "gemini_model": str(settings.get("gemini_model") or ""),
        "temperature": settings.get("temperature", 0.4),
        "max_tokens": settings.get("max_tokens", 2048),
        "top_p": settings.get("top_p", 1.0),
        "reasoning_effort": str(settings.get("reasoning_effort") or ""),
        "system_prompt": str(settings.get("system_prompt") or ""),
        "has_custom_settings": bool(getattr(policy, "llm_settings", None) or {}),
        "has_custom_api_key": bool(getattr(policy, "llm_api_key_enc", "") or ""),
        "has_custom_gemini_api_key": bool(
            getattr(policy, "llm_gemini_api_key_enc", "") or ""
        ),
        "platform_api_key_configured": bool((platform.get("api_key") or "").strip()),
        "platform_gemini_key_configured": bool(
            (platform.get("gemini_api_key") or "").strip()
        ),
        "presets": openai_compat.PROVIDER_PRESETS,
    }


@router.get("/credentials")
def get_ai_credentials(
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    policy = db.query(AiPolicy).filter(AiPolicy.org_id == auth.org.id).first()
    return _org_ai_credentials_out(db, auth.org.id, policy)


@router.put("/credentials")
def put_ai_credentials(
    body: OrgAiCredentialIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    policy = db.query(AiPolicy).filter(AiPolicy.org_id == auth.org.id).first()
    if not policy:
        policy = AiPolicy(org_id=auth.org.id)

    if body.reset_platform_defaults:
        policy.llm_settings = {}
        policy.llm_api_key_enc = ""
        policy.llm_gemini_api_key_enc = ""
    else:
        if body.provider is not None and body.provider not in PROVIDERS:
            raise HTTPException(status_code=400, detail="ارائه‌دهنده AI نامعتبر است")
        for key in (
            "provider",
            "base_url",
            "model",
            "temperature",
            "max_tokens",
            "top_p",
            "reasoning_effort",
            "gemini_model",
            "system_prompt",
        ):
            value = getattr(body, key)
            if value is not None:
                if key == "base_url":
                    value = value.strip().rstrip("/")
                elif key in ("model", "gemini_model", "reasoning_effort"):
                    value = value.strip()
                policy.llm_settings = {**(policy.llm_settings or {}), key: value}

        api_key = (body.api_key or "").strip()
        gemini_api_key = (body.gemini_api_key or "").strip()
        if body.clear_api_key and api_key:
            raise HTTPException(status_code=400, detail="کلید جدید و حذف کلید هم‌زمان مجاز نیست")
        if body.clear_gemini_api_key and gemini_api_key:
            raise HTTPException(
                status_code=400, detail="کلید جدید و حذف کلید هم‌زمان مجاز نیست"
            )
        if body.clear_api_key:
            policy.llm_api_key_enc = ""
        elif api_key:
            policy.llm_api_key_enc = encrypt_text(api_key)
        if body.clear_gemini_api_key:
            policy.llm_gemini_api_key_enc = ""
        elif gemini_api_key:
            policy.llm_gemini_api_key_enc = encrypt_text(gemini_api_key)

    db.add(policy)
    db.commit()
    db.refresh(policy)
    return {"ok": True, **_org_ai_credentials_out(db, auth.org.id, policy)}


@router.put("/policy")
def put_policy(
    body: AiPolicyIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    policy = db.query(AiPolicy).filter(AiPolicy.org_id == auth.org.id).first()
    if not policy:
        policy = AiPolicy(org_id=auth.org.id)
    policy.auto_send_enabled = body.auto_send_enabled
    mode = normalize_group_reply_mode(
        body.group_reply_mode,
        legacy_enabled=bool(body.group_auto_send_enabled),
    )
    if not body.auto_send_enabled:
        mode = "off"
    keywords = normalize_group_keywords(body.group_keywords)
    if mode == GROUP_REPLY_KEYWORDS and not keywords:
        # Keywords mode without keywords → treat as off (safe default)
        mode = "off"
    policy.group_reply_mode = mode
    policy.group_keywords = keywords
    policy.group_auto_send_enabled = mode == GROUP_REPLY_KEYWORDS
    policy.min_confidence = body.min_confidence
    policy.allowed_stages = body.allowed_stages
    policy.business_hours_only = body.business_hours_only
    policy.hours_start = body.hours_start
    policy.hours_end = body.hours_end
    policy.agent_role = (body.agent_role or "").strip()
    policy.fallback_message = (body.fallback_message or "").strip()
    policy.auto_apply_stage = bool(body.auto_apply_stage)
    policy.pause_bot_on_escalate = bool(body.pause_bot_on_escalate)
    db.add(policy)
    db.commit()
    from app.plans import plan_limits

    limits = plan_limits(auth.org.plan, db=db)
    return {
        "ok": True,
        **_policy_out(
            policy,
            plan_allows_auto=bool(limits.get("ai_auto_send", False)),
            plan_allows_suggest=bool(limits.get("ai_suggest", True)),
        ),
    }


@router.get("/knowledge")
def list_docs(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    from app.models import KnowledgeChunk
    from sqlalchemy import func

    docs = (
        db.query(KnowledgeDoc)
        .filter(KnowledgeDoc.org_id == auth.org.id)
        .order_by(KnowledgeDoc.created_at.desc())
        .all()
    )
    counts = dict(
        db.query(KnowledgeChunk.doc_id, func.count(KnowledgeChunk.id))
        .filter(KnowledgeChunk.org_id == auth.org.id)
        .group_by(KnowledgeChunk.doc_id)
        .all()
    )
    return [
        {
            "id": d.id,
            "title": d.title,
            "source": d.source,
            "created_at": d.created_at.isoformat(),
            "chunk_count": int(counts.get(d.id) or 0),
        }
        for d in docs
    ]


def _knowledge_detail(db: Session, *, org_id: str, doc: KnowledgeDoc) -> dict:
    from app.models import KnowledgeChunk
    from app.services import pinecone_kb

    chunks = (
        db.query(KnowledgeChunk)
        .filter(KnowledgeChunk.org_id == org_id, KnowledgeChunk.doc_id == doc.id)
        .order_by(KnowledgeChunk.created_at.asc())
        .all()
    )
    content = "\n\n".join((c.content or "").strip() for c in chunks if (c.content or "").strip())
    pinecone_on = pinecone_kb.is_configured(db)
    pinecone_map: dict = {}
    if pinecone_on and chunks:
        pinecone_map = pinecone_kb.fetch_chunk_status(
            org_id=org_id,
            chunk_ids=[c.id for c in chunks],
            db=db,
        )

    chunk_out = []
    for c in chunks:
        emb = c.embedding if isinstance(c.embedding, list) else []
        pc = pinecone_map.get(c.id) or {}
        chunk_out.append(
            {
                "id": c.id,
                "content": c.content or "",
                "char_count": len(c.content or ""),
                "local_embedding_dim": len(emb),
                "local_embedding_preview": [round(float(x), 4) for x in emb[:8]],
                "in_pinecone": bool(pc.get("in_pinecone")),
                "pinecone_vector_dim": pc.get("vector_dim"),
                "pinecone_vector_preview": pc.get("vector_preview") or [],
                "pinecone_text_preview": (pc.get("chunk_text") or "")[:200],
            }
        )

    return {
        "id": doc.id,
        "title": doc.title,
        "source": doc.source,
        "created_at": doc.created_at.isoformat() if doc.created_at else "",
        "content": content,
        "chunk_count": len(chunk_out),
        "pinecone_configured": pinecone_on,
        "pinecone_indexed_count": sum(1 for c in chunk_out if c["in_pinecone"]),
        "chunks": chunk_out,
    }


@router.get("/knowledge/{doc_id}")
def get_knowledge(
    doc_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    doc = (
        db.query(KnowledgeDoc)
        .filter(KnowledgeDoc.id == doc_id, KnowledgeDoc.org_id == auth.org.id)
        .first()
    )
    if not doc:
        raise HTTPException(status_code=404, detail="سند یافت نشد")
    return _knowledge_detail(db, org_id=auth.org.id, doc=doc)


@router.post("/knowledge")
def upload_knowledge(
    body: KnowledgeIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    from app.models import KnowledgeChunk
    from app.services import pinecone_kb

    doc = KnowledgeDoc(org_id=auth.org.id, title=body.title, source="upload")
    db.add(doc)
    db.flush()
    for part in chunk_text(body.content):
        db.add(
            KnowledgeChunk(
                org_id=auth.org.id,
                doc_id=doc.id,
                content=part,
                embedding=embed_text(part),
            )
        )
    db.commit()

    pinecone_ok = False
    if pinecone_kb.is_configured(db):
        try:
            pinecone_kb.upsert_doc_from_db(db, org_id=auth.org.id, doc_id=doc.id)
            pinecone_ok = True
        except Exception:  # noqa: BLE001
            pinecone_ok = False

    # Worker retries Pinecone upsert when immediate push failed (or key was missing)
    enqueue(
        "embed",
        {"doc_id": doc.id, "org_id": auth.org.id, "pinecone_ok": pinecone_ok},
    )
    return {"ok": True, "doc_id": doc.id, "pinecone": pinecone_ok}


@router.put("/knowledge/{doc_id}")
def update_knowledge(
    doc_id: str,
    body: KnowledgeIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Replace document text, rebuild chunks, and reindex Pinecone."""
    from app.models import KnowledgeChunk
    from app.services import pinecone_kb

    title = (body.title or "").strip()
    content = (body.content or "").strip()
    if len(title) < 2:
        raise HTTPException(status_code=400, detail="عنوان لازم است")
    if len(content) < 10:
        raise HTTPException(status_code=400, detail="متن دانش خیلی کوتاه است")

    doc = (
        db.query(KnowledgeDoc)
        .filter(KnowledgeDoc.id == doc_id, KnowledgeDoc.org_id == auth.org.id)
        .first()
    )
    if not doc:
        raise HTTPException(status_code=404, detail="سند یافت نشد")

    # Remove old vectors before chunk ids change
    try:
        pinecone_kb.delete_doc(org_id=auth.org.id, doc_id=doc.id, db=db)
    except Exception:  # noqa: BLE001
        pass

    db.query(KnowledgeChunk).filter(
        KnowledgeChunk.org_id == auth.org.id, KnowledgeChunk.doc_id == doc.id
    ).delete(synchronize_session=False)

    doc.title = title
    db.add(doc)
    for part in chunk_text(content):
        db.add(
            KnowledgeChunk(
                org_id=auth.org.id,
                doc_id=doc.id,
                content=part,
                embedding=embed_text(part),
            )
        )
    db.commit()
    db.refresh(doc)

    pinecone_ok = False
    if pinecone_kb.is_configured(db):
        try:
            pinecone_kb.upsert_doc_from_db(db, org_id=auth.org.id, doc_id=doc.id)
            pinecone_ok = True
        except Exception:  # noqa: BLE001
            pinecone_ok = False

    enqueue(
        "embed",
        {"doc_id": doc.id, "org_id": auth.org.id, "pinecone_ok": pinecone_ok},
    )
    detail = _knowledge_detail(db, org_id=auth.org.id, doc=doc)
    return {"ok": True, "pinecone": pinecone_ok, "doc": detail}


@router.delete("/knowledge/{doc_id}")
def delete_knowledge(
    doc_id: str,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    from app.models import KnowledgeChunk
    from app.services import pinecone_kb

    doc = (
        db.query(KnowledgeDoc)
        .filter(KnowledgeDoc.id == doc_id, KnowledgeDoc.org_id == auth.org.id)
        .first()
    )
    if not doc:
        raise HTTPException(status_code=404, detail="سند یافت نشد")

    try:
        pinecone_kb.delete_doc(org_id=auth.org.id, doc_id=doc.id, db=db)
    except Exception:  # noqa: BLE001
        pass

    db.query(KnowledgeChunk).filter(
        KnowledgeChunk.org_id == auth.org.id, KnowledgeChunk.doc_id == doc.id
    ).delete(synchronize_session=False)
    db.delete(doc)
    db.commit()
    return {"ok": True, "deleted": True}


# Back-compat export for workers that imported retrieve from here
retrieve = retrieve_knowledge


@router.post("/suggest", response_model=SuggestOut)
def suggest(body: SuggestIn, auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    from app.plans import plan_limits
    from app.services.ai_events import record_ai_event

    limits = plan_limits(auth.org.plan, db=db)
    if not limits.get("ai_suggest", True):
        raise HTTPException(status_code=402, detail="پلن شما پیشنهاد AI ندارد")

    lead = db.query(Lead).filter(Lead.id == body.lead_id, Lead.org_id == auth.org.id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="لید یافت نشد")

    result = generate_reply(db, org_id=auth.org.id, lead=lead, message=body.message)
    record_ai_event(
        db,
        org_id=auth.org.id,
        event_type="ai_suggest_shown",
        lead_id=lead.id,
        payload={"confidence": result.get("confidence"), "provider": result.get("provider")},
        commit=True,
    )
    return SuggestOut(
        reply=result["reply"],
        confidence=float(result["confidence"]),
        sources=list(result.get("sources") or []),
    )


@router.post("/suggest/accept")
def suggest_accept(
    body: SuggestIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Log that an agent accepted a suggested reply."""
    from app.services.ai_events import record_ai_event

    lead = db.query(Lead).filter(Lead.id == body.lead_id, Lead.org_id == auth.org.id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="لید یافت نشد")
    record_ai_event(
        db,
        org_id=auth.org.id,
        event_type="ai_suggest_accepted",
        lead_id=lead.id,
        payload={"message_len": len(body.message or "")},
        commit=True,
    )
    return {"ok": True}


@router.post("/auto-reply/run")
def run_auto_reply_for_lead(
    lead_id: str,
    message: str,
    account_id: str,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    """Manual trigger used by workers/tests; respects policy."""
    policy = db.query(AiPolicy).filter(AiPolicy.org_id == auth.org.id).first()
    if not policy or not policy.auto_send_enabled:
        return {"sent": False, "reason": "auto_send_disabled"}

    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == auth.org.id).first()
    if not lead or lead.bot_paused:
        return {"sent": False, "reason": "lead_paused_or_missing"}
    if lead.stage not in (policy.allowed_stages or []):
        return {"sent": False, "reason": "stage_not_allowed"}
    from app.services.group_reply import evaluate_group_auto_reply, lead_looks_like_group

    if lead_looks_like_group(lead):
        allow_group, group_reason = evaluate_group_auto_reply(policy, message)
        if not allow_group:
            return {"sent": False, "reason": group_reason}

    result = generate_reply(db, org_id=auth.org.id, lead=lead, message=message)

    from app.services.policy_gates import meets_min_confidence, within_business_hours

    if not within_business_hours(policy):
        return {"sent": False, "reason": "outside_business_hours"}
    conf = float(result.get("confidence") or 0)
    is_fallback = bool(result.get("fallback_reason")) or str(
        result.get("provider") or ""
    ).strip().lower() == "fallback"
    if not is_fallback and not meets_min_confidence(policy, conf):
        return {"sent": False, "reason": "below_min_confidence", "confidence": result.get("confidence")}

    from app.models import LeadAccountLink, MessageDirection, OutboundJob, OutboundStatus, SenderType
    from app.services.queue import enqueue as enqueue_job
    from app.workers.runner import _outbound_target

    link = (
        db.query(LeadAccountLink)
        .filter(
            LeadAccountLink.org_id == auth.org.id,
            LeadAccountLink.lead_id == lead_id,
            LeadAccountLink.account_id == account_id,
        )
        .first()
    )
    target = _outbound_target(lead, link)

    from app.models import ChannelAccount
    from app.services.wa_jid import channel_type_label, resolve_target_jid

    acc = db.get(ChannelAccount, account_id)
    job = OutboundJob(
        org_id=auth.org.id,
        account_id=account_id,
        lead_id=lead_id,
        target_name=target,
        target_jid=resolve_target_jid(lead, link, account_channel=channel_type_label(acc)),
        body=result["reply"],
        sender_type=SenderType.ai,
        created_by_id=auth.user.id,
        status=OutboundStatus.queued,
    )
    db.add(job)
    db.add(
        Message(
            org_id=auth.org.id,
            account_id=account_id,
            lead_id=lead_id,
            direction=MessageDirection.outbound,
            sender_type=SenderType.ai,
            body=result["reply"],
            delivery_status="pending",
        )
    )
    db.commit()
    db.refresh(job)
    try:
        from app.services.sse_hub import publish_job_ready

        publish_job_ready(
            account_id, job_id=job.id, reason="ai_suggest_send", org_id=auth.org.id
        )
    except Exception:  # noqa: BLE001
        pass
    enqueue_job("outbound_send", {"job_id": job.id, "org_id": auth.org.id})
    return {
        "sent": True,
        "job_id": job.id,
        "confidence": result["confidence"],
        "provider": result.get("provider"),
    }


# --- پیر خرابات (internal coach) ---


def _pir_profile_out(row) -> dict:
    from app.services.pir_kharabat import profile_to_dict

    return profile_to_dict(row)


@router.get("/pir/profile")
def get_pir_profile(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    row = db.query(OrgCoachProfile).filter(OrgCoachProfile.org_id == auth.org.id).first()
    return _pir_profile_out(row)


@router.get("/pir/mood")
def get_pir_mood(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    """Floating «آقای میوژن» pose: normal | happy | exhaust | alert."""
    from app.services.pir_kharabat import compute_mascot_mood

    return compute_mascot_mood(db, auth.org.id)


@router.get("/pir/analytics/{kind}")
def get_pir_analytics(
    kind: str,
    limit: int = 10,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Smoke/debug: org-scoped rankings for آقای میوژن analytics tools."""
    from app.services import org_analytics as oa

    key = (kind or "").strip().lower()
    if key not in oa.ANALYTICS_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"kind باید یکی از این‌ها باشد: {', '.join(sorted(oa.ANALYTICS_KINDS))}",
        )
    lim = max(1, min(int(limit or 10), 20))
    results = oa.run_analytics(db, auth.org.id, [key], limit=lim)
    return {
        "kind": key,
        "org_id": auth.org.id,
        "limit": lim,
        "rows": results.get(key) or [],
        "report": oa.format_analytics_report(results),
    }


@router.get("/pir/agent/brief")
def get_pir_agent_brief(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    """Morning brief for the authenticated org only (no cross-tenant data)."""
    from app.services.pashmak_agent import build_morning_brief, format_brief_report

    brief = build_morning_brief(db, auth.org.id)
    return {"org_id": auth.org.id, "brief": brief, "report": format_brief_report(brief)}


@router.post("/pir/agent/run")
def post_pir_agent_run(
    body: PirChatIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    """Run agent tools for a natural-language command — always scoped to auth.org.id."""
    from app.services.pashmak_agent import run_agent_for_message

    message = (body.message or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="پیام لازم است")
    report = run_agent_for_message(
        db, org_id=auth.org.id, message=message, user_id=auth.user.id
    )
    db.commit()
    return {"org_id": auth.org.id, "report": report or "اقدام تشخیص داده نشد."}


@router.put("/pir/profile")
def put_pir_profile(
    body: PirProfileIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    from datetime import datetime

    from app.services.pir_kharabat import (
        _normalize_goals,
        apply_prompts_to_policy,
        profile_to_dict,
    )

    row = db.query(OrgCoachProfile).filter(OrgCoachProfile.org_id == auth.org.id).first()
    if not row:
        row = OrgCoachProfile(org_id=auth.org.id)
        db.add(row)

    row.niche = (body.niche or "").strip()[:120]
    row.audience = (body.audience or "").strip()
    row.tone = (body.tone or "").strip()[:40]
    row.goals = _normalize_goals(list(body.goals or []))
    row.offers = (body.offers or "").strip()
    row.banned_phrases = (body.banned_phrases or "").strip()
    from app.services import onboarding_flow as flow

    state = flow.state_of(row)
    mid_flow = state.get("flow") == flow.FLOW_ID and state.get("step") != "complete"
    row.wizard_completed = False if mid_flow else bool(body.wizard_completed)
    row.updated_at = datetime.utcnow()
    db.add(row)

    apply_prompts = body.apply_prompts
    if apply_prompts is None:
        apply_prompts = bool(row.wizard_completed)
    if apply_prompts:
        apply_prompts_to_policy(db, org_id=auth.org.id, profile=row)

    db.commit()
    db.refresh(row)
    return profile_to_dict(row)


@router.get("/pir/threads")
def get_pir_threads(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    from app.services.pir_kharabat import list_threads

    return {"threads": list_threads(db, auth.org.id)}


@router.get("/pir/messages")
def get_pir_messages(
    thread_id: str | None = None,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    from app.services.pir_kharabat import list_messages

    tid = (thread_id or "").strip() or None
    rows = list_messages(db, auth.org.id, thread_id=tid)
    return {
        "thread_id": tid or auth.org.id,
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "body": m.body or "",
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "thread_id": (m.thread_id or "").strip(),
                "meta": getattr(m, "meta", None) or {},
            }
            for m in rows
        ],
    }


@router.delete("/pir/messages")
def delete_pir_messages(
    thread_id: str | None = None,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    from app.services.pir_kharabat import clear_messages

    n = clear_messages(db, auth.org.id, thread_id=thread_id)
    db.commit()
    return {"ok": True, "deleted": n}


@router.post("/pir/chat")
def pir_chat(
    body: PirChatIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    from app.services import onboarding_flow
    from app.services.pir_kharabat import run_coach_turn

    message = (body.message or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="پیام لازم است")

    profile = _coach_profile(db, auth.org.id, create=False)
    state = onboarding_flow.state_of(profile)

    try:
        if state.get("flow") == onboarding_flow.FLOW_ID and state.get("step") != "complete":
            result = onboarding_flow.answer(
                db, auth, profile, state, message
            )
            db.commit()
            return _pir_turn_out(result)

        result = run_coach_turn(
            db,
            org=auth.org,
            profile=profile,
            user_id=auth.user.id,
            message=message,
            thread_id=body.thread_id,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise HTTPException(status_code=500, detail=f"خطای ایجنت: {exc}") from exc

    return _pir_turn_out(result)


def _coach_profile(db: Session, org_id: str, *, create: bool = False) -> OrgCoachProfile | None:
    row = db.query(OrgCoachProfile).filter(OrgCoachProfile.org_id == org_id).first()
    if not row and create:
        row = OrgCoachProfile(org_id=org_id)
        db.add(row)
        db.flush()
    return row


def _pir_turn_out(result: dict) -> dict:
    msg = result["message"]
    return {
        "reply": result["reply"],
        "provider": result.get("provider") or "",
        "model": result.get("model") or "",
        "thread_id": result.get("thread_id") or "",
        "onboarding": result.get("onboarding"),
        "widget": result.get("widget"),
        "message": {
            "id": msg.id,
            "role": msg.role,
            "body": msg.body,
            "created_at": msg.created_at,
            "thread_id": getattr(msg, "thread_id", "") or "",
            "meta": getattr(msg, "meta", None) or {},
        },
    }


@router.get("/pir/onboarding")
def get_pir_onboarding(
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """State of the conversational onboarding — replaces GET /orgs/onboarding."""
    from app.plans import list_plans_public
    from app.services import onboarding_flow as flow

    profile = _coach_profile(db, auth.org.id, create=False)
    state = flow.state_of(profile)
    active = flow.is_active(auth.org, profile)
    step = state.get("step") or ""
    return {
        "active": active,
        "flow": flow.FLOW_ID if state.get("flow") == flow.FLOW_ID else "",
        "step": step if active else "done",
        "index": flow.STEP_INDEX.get(step, 0) + 1 if active else flow.TOTAL,
        "total": flow.TOTAL,
        "thread_id": state.get("thread_id") or "",
        "gate": getattr(auth.org, "onboarding_step", "done") or "done",
        "answers": list((state.get("answers") or {}).keys()),
        "progress": flow.progress(state) if active else [],
        "org": {
            "name": auth.org.name,
            "plan": auth.org.plan,
            "industry": getattr(auth.org, "industry", "") or "",
            "city": getattr(auth.org, "city", "") or "",
        },
        "user": {"id": auth.user.id, "phone": auth.user.phone, "display_name": auth.user.display_name},
        "role": auth.role.value,
        "plans": list_plans_public(),
    }


@router.post("/pir/onboarding/start")
def post_pir_onboarding_start(
    body: PirOnboardingStartIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    from app.services import onboarding_flow as flow

    profile = _coach_profile(db, auth.org.id, create=True)
    state = flow.state_of(profile)
    force = bool(body.force) and auth.role == MemberRole.owner
    if force:
        state = {}
        profile.onboarding_state = {}
        db.flush()
    if not state:
        profile.onboarding_state = flow.default_state()
    db.add(profile)
    try:
        result = flow.start(db, auth, profile, force=force)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise HTTPException(status_code=500, detail=f"خطای آنبوردینگ: {exc}") from exc
    return _pir_turn_out(result)


@router.post("/pir/onboarding/widget")
def post_pir_onboarding_widget(
    body: PirOnboardingWidgetIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    from app.services import onboarding_flow as flow

    profile = _coach_profile(db, auth.org.id, create=False)
    state = flow.state_of(profile)
    if state.get("flow") != flow.FLOW_ID:
        raise HTTPException(status_code=400, detail="آنبوردینگ فعال نیست")
    try:
        result = flow.widget_action(db, auth, profile, state, body.action, body.value or "")
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise HTTPException(status_code=500, detail=f"خطای آنبوردینگ: {exc}") from exc
    return _pir_turn_out(result)


@router.post("/pir/onboarding/upload")
async def post_pir_onboarding_upload(
    thread_id: str = Form(""),
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    from app.services import onboarding_flow as flow

    profile = _coach_profile(db, auth.org.id, create=False)
    state = flow.state_of(profile)
    if state.get("flow") != flow.FLOW_ID:
        raise HTTPException(status_code=400, detail="آنبوردینگ فعال نیست")
    blob = await file.read()
    if len(blob) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="حجم فایل بیشتر از ۸ مگابایت است")
    text = flow.ingest_file_text(file.filename or "", blob)
    if not text:
        raise HTTPException(
            status_code=400,
            detail="این نوع فایل خوانده نمی‌شود — متن، Markdown یا CSV بفرستید",
        )
    result = flow.widget_action(db, auth, profile, state, "kb.upload", text)
    db.commit()
    return _pir_turn_out(result)
