from __future__ import annotations

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, get_auth, require_roles
from app.models import (
    AiPersona,
    AiPolicy,
    CoachMessage,
    KnowledgeDoc,
    KnowledgeWebJob,
    Lead,
    MemberRole,
    Message,
    OrgCoachProfile,
)
from app.schemas import (
    AiModelsIn,
    AiPolicyIn,
    AiProviderTestIn,
    AiUserPlaygroundIn,
    KnowledgeIn,
    KnowledgeWebIn,
    KnowledgeSyncIn,
    OrgAiCredentialIn,
    PersonaIn,
    WorkspaceRulesIn,
    SuggestIn,
    SuggestOut,
    PirProfileIn,
    PirChatIn,
    PirOnboardingStartIn,
    PirOnboardingWidgetIn,
)
from app.services.ai_reply import (
    PROVIDERS,
    _policy_provider_mode,
    generate_reply,
    get_org_ai_settings,
    get_platform_ai_settings,
    llm_is_configured,
    org_platform_infra_allowed,
    playground_reply,
    retrieve_knowledge,
)
from app.services.persona import (
    effective_policy,
    persona_id_for_org,
    resolve_persona,
    workspace_stages,
)
from app.services.wa_crypto import decrypt_text, encrypt_text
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
        "payment_guidance": getattr(policy, "payment_guidance", "") or "",
        "fallback_message": getattr(policy, "fallback_message", "") or "",
        "auto_apply_stage": bool(getattr(policy, "auto_apply_stage", False)),
        "pause_bot_on_escalate": bool(getattr(policy, "pause_bot_on_escalate", True)),
        "plan_allows_auto": plan_allows_auto,
        "plan_allows_suggest": plan_allows_suggest,
    }


def _get_or_create_policy(db: Session, org_id: str) -> AiPolicy:
    policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()
    if not policy:
        policy = AiPolicy(org_id=org_id)
        db.add(policy)
        db.commit()
        db.refresh(policy)
        return policy
    settings_dict = policy.llm_settings if isinstance(policy.llm_settings, dict) else {}
    legacy_prompt = str(settings_dict.get("system_prompt") or "").strip()
    if legacy_prompt and not (policy.system_prompt or "").strip():
        policy.system_prompt = legacy_prompt
        cleaned = {k: v for k, v in settings_dict.items() if k != "system_prompt"}
        policy.llm_settings = cleaned
        db.add(policy)
        db.commit()
        db.refresh(policy)
    return policy


def _stored_provider_key(policy: AiPolicy | None, provider: str) -> str:
    if policy is None:
        return ""
    enc = (
        policy.llm_gemini_api_key_enc
        if provider == "gemini"
        else policy.llm_api_key_enc
    )
    enc = (enc or "").strip()
    if not enc:
        return ""
    try:
        return decrypt_text(enc, strict=True).strip()
    except ValueError:
        return ""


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

    policy = _get_or_create_policy(db, auth.org.id)
    limits = plan_limits(auth.org.plan, db=db)
    return _policy_out(
        policy,
        plan_allows_auto=bool(limits.get("ai_auto_send", False)),
        plan_allows_suggest=bool(limits.get("ai_suggest", True)),
    )


def _org_ai_credentials_out(
    db: Session, org_id: str, policy: AiPolicy | None, user_id: str | None = None
) -> dict:
    from app.services import membership_billing, openai_compat

    platform = get_platform_ai_settings(db)
    mode = _policy_provider_mode(policy)
    settings = get_org_ai_settings(db, org_id, policy=policy, platform=platform)
    server_configured = llm_is_configured({**platform, "ai_mode": "server"})
    billing = membership_billing.web_billing_status(
        db, org_id=org_id, user_id=user_id
    )
    mem = billing.get("membership") or {}
    trial_info = billing.get("trial") or {}
    trial_state = trial_info.get("trial") or {}
    web_ent = billing.get("web_entitlements") or {}
    web_ai = web_ent.get("ai_server") or {}
    base = {
        "mode": mode,
        "provider_mode": mode,
        "server_configured": server_configured,
        "byok_configured": llm_is_configured(settings) if mode == "byok" else False,
        "presets": openai_compat.PROVIDER_PRESETS,
        "system_prompt": str(getattr(policy, "system_prompt", "") or ""),
        "membership_active": bool(mem.get("active")),
        "membership_status": str(mem.get("status") or "none"),
        "membership_period_end": mem.get("period_end"),
        "trial_active": bool(trial_state.get("active")),
        "trial_status": str(trial_state.get("status") or "none"),
        "trial_eligible": bool(trial_info.get("eligible")),
        "trial_can_start": bool(trial_info.get("can_start")),
        "trial_started_at": trial_state.get("started_at"),
        "trial_ends_at": trial_state.get("ends_at"),
        "trial_remaining_seconds": int(trial_state.get("remaining_seconds") or 0),
        "trial_quota_limit": int(trial_state.get("quota_limit") or 0),
        "trial_quota_used": int(trial_state.get("quota_used") or 0),
        "trial_quota_remaining": int(trial_state.get("quota_remaining") or 0),
        "ai_monthly_quota": int(web_ai.get("quota_limit") or 0),
        "ai_monthly_used": int(web_ai.get("quota_used") or 0),
        "ai_monthly_remaining": int(web_ai.get("quota_remaining") or 0),
        "server_ai_active": bool(web_ai.get("active")),
        "server_ai_source": str(web_ai.get("source") or "none"),
        "ai_byok_enabled": True,
    }
    if mode == "server":
        raw = policy.llm_settings if isinstance(getattr(policy, "llm_settings", None), dict) else {}
        return {
            **base,
            "saved_byok": {
                "provider": str(raw.get("provider") or "openai_compatible"),
                "base_url": str(raw.get("base_url") or ""),
                "model": str(raw.get("model") or ""),
                "gemini_model": str(raw.get("gemini_model") or ""),
                "temperature": raw.get("temperature", 0.4),
                "max_tokens": raw.get("max_tokens", 2048),
                "top_p": raw.get("top_p", 1.0),
                "reasoning_effort": str(raw.get("reasoning_effort") or ""),
                "has_api_key": bool((getattr(policy, "llm_api_key_enc", "") or "").strip()),
                "has_gemini_api_key": bool(
                    (getattr(policy, "llm_gemini_api_key_enc", "") or "").strip()
                ),
            },
            "provider": "openai_compatible",
            "base_url": "",
            "model": "",
            "gemini_model": "",
            "temperature": 0.4,
            "max_tokens": 2048,
            "top_p": 1.0,
            "reasoning_effort": "",
            "has_api_key": bool((getattr(policy, "llm_api_key_enc", "") or "").strip()),
            "has_gemini_api_key": bool(
                (getattr(policy, "llm_gemini_api_key_enc", "") or "").strip()
            ),
            "has_custom_settings": False,
            "has_custom_api_key": False,
            "has_custom_gemini_api_key": False,
            "platform_api_key_configured": bool((platform.get("api_key") or "").strip()),
            "platform_gemini_key_configured": bool(
                (platform.get("gemini_api_key") or "").strip()
            ),
        }
    return {
        **base,
        "provider": str(settings.get("provider") or "openai_compatible"),
        "base_url": str(settings.get("base_url") or ""),
        "model": str(settings.get("model") or ""),
        "gemini_model": str(settings.get("gemini_model") or ""),
        "temperature": settings.get("temperature", 0.4),
        "max_tokens": settings.get("max_tokens", 2048),
        "top_p": settings.get("top_p", 1.0),
        "reasoning_effort": str(settings.get("reasoning_effort") or ""),
        "has_api_key": bool((getattr(policy, "llm_api_key_enc", "") or "").strip()),
        "has_gemini_api_key": bool(
            (getattr(policy, "llm_gemini_api_key_enc", "") or "").strip()
        ),
        "has_custom_settings": bool(getattr(policy, "llm_settings", None) or {}),
        "has_custom_api_key": bool(getattr(policy, "llm_api_key_enc", "") or ""),
        "has_custom_gemini_api_key": bool(
            getattr(policy, "llm_gemini_api_key_enc", "") or ""
        ),
        "platform_api_key_configured": False,
        "platform_gemini_key_configured": False,
    }


@router.get("/credentials")
def get_ai_credentials(
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    policy = _get_or_create_policy(db, auth.org.id)
    return _org_ai_credentials_out(db, auth.org.id, policy, auth.user.id)


@router.put("/credentials")
def put_ai_credentials(
    body: OrgAiCredentialIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    policy = _get_or_create_policy(db, auth.org.id)

    if body.reset_platform_defaults:
        policy.provider_mode = "server"
        policy.llm_settings = {}
        policy.llm_api_key_enc = ""
        policy.llm_gemini_api_key_enc = ""
    else:
        if body.provider is not None and body.provider not in PROVIDERS:
            raise HTTPException(status_code=400, detail="ارائه‌دهنده AI نامعتبر است")

        requested_mode = (body.mode or "").strip().lower() if body.mode is not None else None
        if requested_mode is not None and requested_mode not in ("server", "byok"):
            raise HTTPException(status_code=400, detail="حالت ارائه‌دهنده نامعتبر است")
        connection_fields_sent = any(
            v is not None
            for v in (
                body.provider,
                body.base_url,
                body.model,
                body.api_key,
                body.gemini_api_key,
                body.gemini_model,
                body.temperature,
                body.max_tokens,
                body.top_p,
                body.reasoning_effort,
                body.clear_api_key,
                body.clear_gemini_api_key,
            )
        )
        mode = requested_mode or ("byok" if connection_fields_sent else _policy_provider_mode(policy))
        policy.provider_mode = mode

        # Assistant prompt is intentionally stored on AiPolicy, never in provider settings.
        if body.system_prompt is not None:
            policy.system_prompt = body.system_prompt.strip()

        if mode == "byok":
            from app.services import openai_compat

            updates: dict = {}
            for key in (
                "provider",
                "base_url",
                "model",
                "temperature",
                "max_tokens",
                "top_p",
                "reasoning_effort",
                "gemini_model",
            ):
                value = getattr(body, key)
                if value is None:
                    continue
                if key == "base_url":
                    value = openai_compat.validate_base_url(str(value), resolve_dns=False)
                elif key in ("model", "gemini_model", "reasoning_effort"):
                    value = str(value).strip()
                updates[key] = value
            if updates:
                policy.llm_settings = {**(policy.llm_settings or {}), **updates}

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

            cfg = get_org_ai_settings(db, auth.org.id, policy=policy)
            provider = str(cfg.get("provider") or "openai_compatible")
            if provider == "gemini":
                if not (cfg.get("gemini_api_key") or "").strip():
                    raise HTTPException(status_code=400, detail="کلید Gemini را وارد کنید")
            else:
                if not (cfg.get("base_url") or "").strip():
                    raise HTTPException(status_code=400, detail="Base URL را وارد کنید")
                if not (cfg.get("model") or "").strip():
                    raise HTTPException(status_code=400, detail="نام مدل را وارد کنید")
                if not (cfg.get("api_key") or "").strip():
                    raise HTTPException(status_code=400, detail="API Key را وارد کنید")

    db.add(policy)
    db.commit()
    db.refresh(policy)
    return {"ok": True, **_org_ai_credentials_out(db, auth.org.id, policy, auth.user.id)}


@router.post("/credentials/test")
def test_ai_provider(
    body: AiProviderTestIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    import time

    from app.services import gemini, openai_compat

    policy = _get_or_create_policy(db, auth.org.id)
    mode = (body.mode or _policy_provider_mode(policy) or "server").strip().lower()
    if mode == "server":
        platform = get_platform_ai_settings(db)
        configured = llm_is_configured({**platform, "ai_mode": "server"})
        return {
            "ok": configured,
            "mode": "server",
            "configured": configured,
            "error": "" if configured else "Server AI در حال حاضر در دسترس یا وارد نشده است",
        }
    if mode != "byok":
        raise HTTPException(status_code=400, detail="حالت ارائه‌دهنده نامعتبر است")

    cfg = get_org_ai_settings(db, auth.org.id, policy=policy)
    provider = (body.provider or cfg.get("provider") or "openai_compatible").strip().lower()
    if provider not in PROVIDERS:
        raise HTTPException(status_code=400, detail="ارائه‌دهنده AI نامعتبر است")
    started = time.perf_counter()
    try:
        if provider == "gemini":
            key = (body.gemini_api_key or "").strip() or (
                decrypt_text((policy.llm_gemini_api_key_enc or "").strip(), strict=True).strip()
                if (policy.llm_gemini_api_key_enc or "").strip()
                else ""
            )
            model = (body.gemini_model or cfg.get("gemini_model") or gemini.DEFAULT_MODEL).strip()
            if not key:
                raise HTTPException(status_code=400, detail="کلید Gemini را وارد کنید")
            gemini.generate_text(
                api_key=key,
                model=model,
                system_prompt="",
                user_prompt="سلام",
                temperature=0.0,
                max_output_tokens=32,
            )
        else:
            base_url = openai_compat.validate_base_url(
                (body.base_url or cfg.get("base_url") or "").strip(), resolve_dns=True
            )
            key = (body.api_key or "").strip() or _stored_provider_key(policy, "openai_compatible")
            model = (body.model or cfg.get("model") or "").strip()
            if not key:
                raise HTTPException(status_code=400, detail="API Key را وارد کنید")
            if not model:
                raise HTTPException(status_code=400, detail="نام مدل را وارد کنید")
            openai_compat.chat_completion(
                api_key=key,
                base_url=base_url,
                model=model,
                system_prompt="",
                user_prompt="سلام",
                temperature=0.0,
                max_tokens=32,
                timeout=20.0,
            )
        return {
            "ok": True,
            "mode": "byok",
            "provider": provider,
            "model": model,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error": "",
        }
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        return {"ok": False, "mode": "byok", "provider": provider, "error": detail[:300]}
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "mode": "byok",
            "provider": provider,
            "error": f"تست اتصال ناموفق بود ({type(exc).__name__})",
        }


@router.post("/credentials/models")
def list_provider_models(
    body: AiModelsIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    from app.services import openai_compat

    policy = _get_or_create_policy(db, auth.org.id)
    provider = (body.provider or "openai_compatible").strip().lower()
    if provider == "gemini":
        return {"ok": True, "models": [], "message": "نام مدل Gemini را دستی وارد کنید"}
    if provider not in PROVIDERS:
        raise HTTPException(status_code=400, detail="ارائه‌دهنده AI نامعتبر است")
    try:
        base_url = openai_compat.validate_base_url(body.base_url, resolve_dns=True)
        key = (body.api_key or "").strip() or _stored_provider_key(policy, "openai_compatible")
        if not key:
            raise HTTPException(status_code=400, detail="API Key را وارد کنید")
        models = openai_compat.list_models(api_key=key, base_url=base_url, timeout=20.0)
        return {"ok": True, "models": models[:200], "message": ""}
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        return {"ok": False, "models": [], "message": detail[:300]}
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "models": [],
            "message": f"دریافت فهرست مدل‌ها ناموفق بود ({type(exc).__name__})",
        }


@router.post("/playground")
def user_ai_playground(
    body: AiUserPlaygroundIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    import time

    started = time.perf_counter()
    try:
        result = playground_reply(
            db,
            message=body.message.strip(),
            org_id=auth.org.id,
            lead_id=(body.lead_id or "").strip() or None,
            lead_name=(body.lead_name or "").strip() or "مشتری تست",
            lead_stage=(body.lead_stage or "").strip() or "جدید",
            system_prompt_override=(body.system_prompt_override or "").strip() or None,
            agent_role_override=(body.agent_role_override or "").strip() or None,
            temperature=float(body.temperature),
            phone=getattr(auth.user, "phone", None),
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        raise HTTPException(status_code=exc.status_code, detail=detail[:300]) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)[:300]) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502, detail=f"خطا در اجرای Playground ({type(exc).__name__})"
        ) from exc
    return {
        "ok": True,
        "reply": result.get("reply") or "",
        "confidence": result.get("confidence") or 0,
        "sources": result.get("sources") or [],
        "provider": result.get("provider") or "",
        "model": result.get("model") or "",
        "ai_mode": result.get("ai_mode") or "server",
        "billing_scope": result.get("billing_scope") or "platform",
        "knowledge_hits": int(result.get("knowledge_hits") or 0),
        "history_messages": int(result.get("history_messages") or 0),
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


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
    policy.system_prompt = (body.system_prompt or "").strip()
    policy.payment_guidance = (body.payment_guidance or "").strip()[:4000]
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


_RULE_MODES = {"", "on", "off"}
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _fa(value) -> str:
    """Persian digits — every number this panel's copy shows is written with them."""
    return str(value).translate(_FA_DIGITS)


def _org_persona(db: Session, org_id: str, persona_id: str) -> AiPersona:
    """One workspace of this organization, or a 404. Never another tenant's row."""
    persona = (
        db.query(AiPersona)
        .filter(AiPersona.id == persona_id, AiPersona.org_id == org_id)
        .first()
    )
    if not persona:
        raise HTTPException(status_code=404, detail="فضای کاری یافت نشد")
    return persona


def _hhmm_to_minutes(value: str) -> int | None:
    """Same acceptance as policy_gates._parse_hhmm, so a time that saves is a time that works."""
    raw = (value or "").strip()
    if not raw:
        return None
    parts = raw.split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except (TypeError, ValueError, IndexError):
        return None
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour * 60 + minute
    return None


def _rules_out(persona: AiPersona) -> dict:
    """The raw columns, so the form's prefill can show "follow the organization" as its own state."""
    stages = workspace_stages(persona)
    return {
        "auto_send_mode": (getattr(persona, "auto_send_mode", "") or ""),
        "business_hours_mode": (getattr(persona, "business_hours_mode", "") or ""),
        "hours_start": (getattr(persona, "hours_start", "") or ""),
        "hours_end": (getattr(persona, "hours_end", "") or ""),
        "min_confidence_override": float(getattr(persona, "min_confidence_override", -1) or -1),
        "allowed_stages": stages or [],
        "stages_follow_org": stages is None,
        "fallback_message": (getattr(persona, "fallback_message", "") or ""),
    }


def _effective_block(db: Session, org, persona: AiPersona | None) -> dict:
    """What the next inbound message of an attached number will actually be gated by.

    Computed by effective_policy — the same call the worker makes — so the panel states the result
    rather than re-deriving it from the form. The two cap flags are why "روشن" on a workspace can
    still mean silent: the organization or the plan holds the final switch.
    """
    from app.plans import plan_limits

    policy = _get_or_create_policy(db, org.id)
    gate = effective_policy(policy, persona)
    limits = plan_limits(org.plan, db=db)
    return {
        "auto_send_enabled": bool(gate.auto_send_enabled),
        "business_hours_only": bool(gate.business_hours_only),
        "hours_start": gate.hours_start or "",
        "hours_end": gate.hours_end or "",
        "min_confidence": float(gate.min_confidence or 0.45),
        "allowed_stages": list(gate.allowed_stages or []),
        "fallback_message": gate.fallback_message or "",
        "auto_apply_stage": bool(gate.auto_apply_stage),
        "auto_send_capped_by_org": not bool(policy.auto_send_enabled),
        "auto_send_capped_by_plan": not bool(limits.get("ai_auto_send", False)),
        "org_min_confidence": float(policy.min_confidence or 0.45),
        "org_allowed_stages": list(policy.allowed_stages or []),
        "org_hours_start": policy.hours_start or "",
        "org_hours_end": policy.hours_end or "",
        "org_hours_only": bool(policy.business_hours_only),
        "org_fallback_message": policy.fallback_message or "",
    }


@router.get("/personas")
def list_personas(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    """Every persona of this organization, with what hangs off it: numbers and knowledge pages."""
    from sqlalchemy import func

    from app.models import ChannelAccount

    rows = (
        db.query(AiPersona)
        .filter(AiPersona.org_id == auth.org.id)
        .order_by(AiPersona.created_at.asc())
        .all()
    )
    accounts = dict(
        db.query(ChannelAccount.persona_id, func.count(ChannelAccount.id))
        .filter(
            ChannelAccount.org_id == auth.org.id,
            ChannelAccount.persona_id.isnot(None),
            ChannelAccount.persona_id != "",
        )
        .group_by(ChannelAccount.persona_id)
        .all()
    )
    docs = dict(
        db.query(KnowledgeDoc.persona_id, func.count(KnowledgeDoc.id))
        .filter(
            KnowledgeDoc.org_id == auth.org.id,
            KnowledgeDoc.persona_id.isnot(None),
            KnowledgeDoc.persona_id != "",
        )
        .group_by(KnowledgeDoc.persona_id)
        .all()
    )
    return [
        {
            "id": p.id,
            "name": p.name,
            "agent_role": p.agent_role or "",
            "account_count": int(accounts.get(p.id) or 0),
            "doc_count": int(docs.get(p.id) or 0),
        }
        for p in rows
    ]


@router.post("/personas")
def create_persona(
    body: PersonaIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Creating one is free and attaches nothing: numbers are pointed at it afterwards."""
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="نام فضای کاری لازم است")
    if len(name) > 120:
        raise HTTPException(status_code=400, detail="نام کوتاه‌تر باشد (حداکثر ۱۲۰ نویسه)")
    persona = AiPersona(
        org_id=auth.org.id, name=name[:120], agent_role=(body.agent_role or "").strip()
    )
    db.add(persona)
    db.commit()
    db.refresh(persona)
    return {
        "id": persona.id,
        "name": persona.name,
        "agent_role": persona.agent_role or "",
        "account_count": 0,
        "doc_count": 0,
    }


@router.patch("/personas/{persona_id}")
def update_persona(
    persona_id: str,
    body: PersonaIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Renaming is harmless; editing the instructions changes how every attached number answers."""
    persona = (
        db.query(AiPersona)
        .filter(AiPersona.id == persona_id, AiPersona.org_id == auth.org.id)
        .first()
    )
    if not persona:
        raise HTTPException(status_code=404, detail="فضای کاری یافت نشد")
    name = (body.name or "").strip()
    if name:
        if len(name) > 120:
            raise HTTPException(status_code=400, detail="نام کوتاه‌تر باشد (حداکثر ۱۲۰ نویسه)")
        persona.name = name[:120]
    if body.agent_role is not None:
        persona.agent_role = (body.agent_role or "").strip()
    db.add(persona)
    db.commit()
    return {"ok": True, "id": persona.id, "name": persona.name}


@router.get("/personas/{persona_id}")
def get_persona(
    persona_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """One workspace with everything hanging off it: rules, numbers, pages — one round trip.

    The detail page is read on every visit from /workspaces?id=, so it carries the organization's
    side of each rule too (the org_* keys inside "effective"). Fetching /policy as well would make
    the panel stitch two sources into one sentence about what a number will do.
    """
    from app.models import ChannelAccount, ChannelType

    persona = _org_persona(db, auth.org.id, persona_id)
    accounts = (
        db.query(ChannelAccount)
        .filter(ChannelAccount.org_id == auth.org.id, ChannelAccount.persona_id == persona.id)
        .order_by(ChannelAccount.created_at.asc())
        .all()
    )
    docs = (
        db.query(KnowledgeDoc)
        .filter(KnowledgeDoc.org_id == auth.org.id, KnowledgeDoc.persona_id == persona.id)
        .order_by(KnowledgeDoc.created_at.desc())
        .all()
    )
    return {
        "id": persona.id,
        "name": persona.name,
        "agent_role": persona.agent_role or "",
        "rules": _rules_out(persona),
        "effective": _effective_block(db, auth.org, persona),
        "accounts": [
            {
                "id": a.id,
                "label": a.label or "",
                "channel": a.channel.value if isinstance(a.channel, ChannelType) else str(a.channel),
                "external_id": a.external_id or "",
            }
            for a in accounts
        ],
        "docs": [{"id": d.id, "title": d.title or ""} for d in docs],
        "account_count": len(accounts),
        "doc_count": len(docs),
    }


@router.patch("/personas/{persona_id}/rules")
def patch_persona_rules(
    persona_id: str,
    body: WorkspaceRulesIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Record a workspace's rules. Narrowing only — and a value that would widen is refused, not dropped.

    Rejected on write rather than clamped silently, because a customer who asked one line to answer
    around the clock and got the organization's inherited hours would believe the number was live.
    effective_policy still narrows anything edited straight in SQL; this only keeps the panel honest.
    """
    persona = _org_persona(db, auth.org.id, persona_id)
    policy = _get_or_create_policy(db, auth.org.id)

    for field, detail in (
        ("auto_send_mode", "حالت پاسخ خودکار نامعتبر است"),
        ("business_hours_mode", "حالت ساعت کاری نامعتبر است"),
    ):
        given = getattr(body, field, None)
        if given is None:
            continue
        mode = (given or "").strip().lower()
        if mode not in _RULE_MODES:
            raise HTTPException(status_code=400, detail=detail)
        setattr(persona, field, mode)

    for field in ("hours_start", "hours_end"):
        given = getattr(body, field, None)
        if given is None:
            continue
        minutes = _hhmm_to_minutes(given)
        if (given or "").strip() and minutes is None:
            raise HTTPException(status_code=400, detail="ساعت را به شکل ۰۹:۳۰ بنویسید")
        setattr(persona, field, f"{minutes // 60:02d}:{minutes % 60:02d}" if minutes is not None else "")

    # Only the case effective_policy would use the window in is checked: the workspace restricting
    # while the organization also restricts. Overnight windows wrap, so two of them cannot be
    # ordered — those pass, and the workspace simply cannot be looser than the org at send time.
    if persona.business_hours_mode == "on" and policy.business_hours_only:
        ws_start = _hhmm_to_minutes(persona.hours_start)
        ws_end = _hhmm_to_minutes(persona.hours_end)
        org_start = _hhmm_to_minutes(policy.hours_start)
        org_end = _hhmm_to_minutes(policy.hours_end)
        if None not in (ws_start, ws_end, org_start, org_end):
            wraps = ws_start > ws_end or org_start > org_end
            if not wraps and (ws_start < org_start or ws_end > org_end):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "ساعت کاری این فضای کاری باید داخل بازۀ سازمان "
                        f"({_fa(policy.hours_start)} تا {_fa(policy.hours_end)}) بماند"
                    ),
                )

    if body.min_confidence_override is not None:
        try:
            wanted = float(body.min_confidence_override)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="حداقل اطمینان باید عدد باشد") from None
        if wanted < 0:
            persona.min_confidence_override = -1.0
        else:
            org_min = float(policy.min_confidence or 0.45)
            if wanted > 1:
                raise HTTPException(
                    status_code=400, detail="حداقل اطمینان باید عددی بین ۰ و ۱ باشد"
                ) from None
            if wanted < org_min:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "یک فضای کاری فقط می‌تواند محتاط‌تر از سازمان باشد؛ "
                        f"حداقل اطمینان سازمان {_fa(org_min)} است"
                    ),
                ) from None
            persona.min_confidence_override = wanted

    if body.allowed_stages is not None:
        picked = [str(s).strip() for s in (body.allowed_stages or []) if str(s).strip()]
        org_stages = list(policy.allowed_stages or [])
        if not picked:
            persona.allowed_stages_json = ""
        else:
            unknown = [s for s in picked if s not in org_stages]
            if unknown:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "این مرحله‌ها را سازمان برای پاسخ خودکار باز نکرده است: "
                        + "، ".join(unknown[:5])
                    ),
                )
            # Stored in the organization's order so the panel's checklist stays stable.
            persona.allowed_stages_json = json.dumps(
                [s for s in org_stages if s in picked], ensure_ascii=False
            )

    if body.fallback_message is not None:
        persona.fallback_message = (body.fallback_message or "").strip()[:4000]

    db.add(persona)
    db.commit()
    return {
        "ok": True,
        "id": persona.id,
        "rules": _rules_out(persona),
        "effective": _effective_block(db, auth.org, persona),
    }


@router.delete("/personas/{persona_id}")
def delete_persona(
    persona_id: str,
    force: bool = False,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Detach and forget — but ask first while a workspace still owns anything.

    A deleted workspace's private pages fall back to persona_id "" and retrieve_knowledge keeps
    chunks owned by "", so every number of the organization could quote them — a clinic's prices and
    protocols on plant-shop lines. The safe route is one click away (move the pages in /knowledge),
    so deletion is blocked until then and ?force=1 is the caller saying "yes, share them".
    """
    from app.models import ChannelAccount

    persona = _org_persona(db, auth.org.id, persona_id)
    accounts = int(
        db.query(ChannelAccount)
        .filter(ChannelAccount.org_id == auth.org.id, ChannelAccount.persona_id == persona.id)
        .count()
    )
    docs = (
        db.query(KnowledgeDoc)
        .filter(KnowledgeDoc.org_id == auth.org.id, KnowledgeDoc.persona_id == persona.id)
        .all()
    )
    if (accounts or docs) and not force:
        titles = "، ".join((d.title or "")[:40] for d in docs[:3])
        extra = f" ({titles})" if titles else ""
        raise HTTPException(
            status_code=409,
            detail=(
                f"این فضای کاری هنوز {_fa(accounts)} شماره و {_fa(len(docs))} صفحۀ دانش دارد{extra}. "
                "اول شماره‌ها را جدا کنید و صفحه‌ها را به جای دیگری منتقل کنید؛ "
                "با حذف اجباری، صفحه‌های خصوصی دوباره برای همه باز می‌شوند."
            ),
        )
    detached = (
        db.query(ChannelAccount)
        .filter(ChannelAccount.org_id == auth.org.id, ChannelAccount.persona_id == persona.id)
        .update({"persona_id": ""}, synchronize_session=False)
    )
    shared = (
        db.query(KnowledgeDoc)
        .filter(KnowledgeDoc.org_id == auth.org.id, KnowledgeDoc.persona_id == persona.id)
        .update({"persona_id": ""}, synchronize_session=False)
    )
    db.delete(persona)
    db.commit()
    return {"ok": True, "accounts_detached": int(detached), "docs_shared": int(shared)}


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
            "persona_id": d.persona_id or "",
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
    pinecone_on = pinecone_kb.is_configured(db) and org_platform_infra_allowed(db, org_id)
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
        "persona_id": doc.persona_id or "",
        "content": content,
        "chunk_count": len(chunk_out),
        "pinecone_configured": pinecone_on,
        "pinecone_indexed_count": sum(1 for c in chunk_out if c["in_pinecone"]),
        "chunks": chunk_out,
    }


@router.get("/knowledge/import/jobs")
def list_knowledge_import_jobs(
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    jobs = (
        db.query(KnowledgeWebJob)
        .filter(KnowledgeWebJob.org_id == auth.org.id)
        .order_by(KnowledgeWebJob.created_at.desc())
        .limit(30)
        .all()
    )
    return [
        {
            "id": j.id,
            "kind": j.kind or "web",
            "url": j.url,
            "filename": j.filename,
            "title": j.title,
            "status": j.status,
            "error": j.error,
            "doc_id": j.doc_id,
            "chars": j.chars,
            "chunks": j.chunks,
            "sync_enabled": bool(j.sync_enabled),
            "interval_hours": int(j.interval_hours or 24),
            "last_synced_at": j.last_synced_at.isoformat() if j.last_synced_at else "",
            "created_at": j.created_at.isoformat() if j.created_at else "",
            "finished_at": j.finished_at.isoformat() if j.finished_at else "",
        }
        for j in jobs
    ]


@router.post("/knowledge/import/web")
def enqueue_knowledge_import_web(
    body: KnowledgeWebIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    from app.services.kb_import import validate_url

    url = (body.url or "").strip()
    if len(url) > 800:
        raise HTTPException(status_code=400, detail="آدرس خیلی طولانی است")
    try:
        validate_url(url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    existing = (
        db.query(KnowledgeWebJob)
        .filter(
            KnowledgeWebJob.org_id == auth.org.id,
            KnowledgeWebJob.url == url,
            KnowledgeWebJob.status.in_(("pending", "running")),
        )
        .first()
    )
    if existing:
        return {"ok": True, "job_id": existing.id, "deduped": True}

    job = KnowledgeWebJob(org_id=auth.org.id, kind="web", url=url)
    db.add(job)
    db.commit()
    return {"ok": True, "job_id": job.id, "deduped": False}


@router.post("/knowledge/import/excel")
def upload_knowledge_import_excel(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    from app.services.kb_import import EXCEL_MAX_BYTES

    filename = (file.filename or "").strip()[:200] or "فایل اکسل"
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="فقط فایل .xlsx پشتیبانی می‌شود")
    data = file.file.read()
    if not data:
        raise HTTPException(status_code=400, detail="فایل خالی است")
    if len(data) > EXCEL_MAX_BYTES:
        raise HTTPException(status_code=400, detail="فایل خیلی بزرگ است (حداکثر ۸ مگابایت)")

    job = KnowledgeWebJob(
        org_id=auth.org.id, kind="excel", filename=filename, file_data=data
    )
    db.add(job)
    db.commit()
    return {"ok": True, "job_id": job.id}


@router.patch("/knowledge/import/jobs/{job_id}")
def update_knowledge_import_job(
    job_id: str,
    body: KnowledgeSyncIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    job = (
        db.query(KnowledgeWebJob)
        .filter(KnowledgeWebJob.id == job_id, KnowledgeWebJob.org_id == auth.org.id)
        .first()
    )
    if not job:
        raise HTTPException(status_code=404, detail="کار یافت نشد")
    if job.kind != "web":
        raise HTTPException(status_code=400, detail="همگام‌سازی فقط برای منبع وب معنی دارد")
    if body.sync_enabled is not None:
        job.sync_enabled = bool(body.sync_enabled)
    if body.interval_hours is not None:
        if not 1 <= int(body.interval_hours) <= 720:
            raise HTTPException(status_code=400, detail="فاصله باید بین ۱ تا ۷۲۰ ساعت باشد")
        job.interval_hours = int(body.interval_hours)
    db.commit()
    return {"ok": True, "sync_enabled": bool(job.sync_enabled), "interval_hours": int(job.interval_hours or 24)}


@router.post("/knowledge/import/jobs/{job_id}/sync")
def sync_knowledge_import_job(
    job_id: str,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    job = (
        db.query(KnowledgeWebJob)
        .filter(KnowledgeWebJob.id == job_id, KnowledgeWebJob.org_id == auth.org.id)
        .first()
    )
    if not job:
        raise HTTPException(status_code=404, detail="کار یافت نشد")
    if job.kind != "web":
        raise HTTPException(status_code=400, detail="به‌روزرسانی فقط برای منبع وب معنی دارد")
    if job.status in ("pending", "running"):
        return {"ok": True, "already_queued": True}
    job.status = "pending"
    job.error = ""
    db.commit()
    return {"ok": True}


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

    from app.services.kb_retrieval import index_doc

    doc = KnowledgeDoc(
        org_id=auth.org.id,
        title=body.title,
        source="upload",
        persona_id=persona_id_for_org(db, auth.org.id, body.persona_id) or "",
    )
    db.add(doc)
    db.flush()
    index_doc(db, org_id=auth.org.id, doc_id=doc.id, content=body.content, commit=False)
    db.commit()

    pinecone_ok = False
    if pinecone_kb.is_configured(db) and org_platform_infra_allowed(db, auth.org.id):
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

    from app.services.kb_retrieval import index_doc

    doc.title = title
    # A client that sends no persona_id leaves the page with whoever owns it now.
    wanted = persona_id_for_org(db, auth.org.id, body.persona_id)
    if wanted is not None:
        doc.persona_id = wanted
    db.add(doc)
    index_doc(db, org_id=auth.org.id, doc_id=doc.id, content=content, commit=False, reason="edit")
    db.commit()
    db.refresh(doc)

    pinecone_ok = False
    if pinecone_kb.is_configured(db) and org_platform_infra_allowed(db, auth.org.id):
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
    from app.services.ai_events import record_ai_event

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
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == auth.org.id).first()
    gate = effective_policy(
        policy,
        resolve_persona(
            db,
            org_id=auth.org.id,
            account_id=(account_id or "").strip(),
            lead=lead,
        ),
    )
    if not gate or not gate.auto_send_enabled:
        return {"sent": False, "reason": "auto_send_disabled"}

    if not lead or lead.bot_paused:
        return {"sent": False, "reason": "lead_paused_or_missing"}
    if lead.stage not in (gate.allowed_stages or []):
        return {"sent": False, "reason": "stage_not_allowed"}
    from app.services.group_reply import evaluate_group_auto_reply, lead_looks_like_group

    if lead_looks_like_group(lead):
        allow_group, group_reason = evaluate_group_auto_reply(policy, message)
        if not allow_group:
            return {"sent": False, "reason": group_reason}

    result = generate_reply(
        db,
        org_id=auth.org.id,
        lead=lead,
        message=message,
        account_id=(account_id or "").strip(),
    )

    from app.services.policy_gates import meets_min_confidence, within_business_hours

    if not within_business_hours(gate):
        return {"sent": False, "reason": "outside_business_hours"}
    conf = float(result.get("confidence") or 0)
    is_fallback = bool(result.get("fallback_reason")) or str(
        result.get("provider") or ""
    ).strip().lower() == "fallback"
    if not is_fallback and not meets_min_confidence(gate, conf):
        return {"sent": False, "reason": "below_min_confidence", "confidence": result.get("confidence")}

    from app.services.thread_routing import resolve_reply_account

    account_id, _route = resolve_reply_account(db, auth.org.id, lead_id, account_id)
    if not account_id:
        return {"sent": False, "reason": "no_reply_line"}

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
            source=Message.SOURCE_APP,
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
