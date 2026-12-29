"""Build AI replies: knowledge retrieve + configurable LLM (OpenAI-compatible or Gemini)."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from fastapi import HTTPException

from app.config import get_settings
from app.models import (
    AiPersona,
    AiPolicy,
    KnowledgeChunk,
    Lead,
    Message,
    MessageDirection,
    PlatformSetting,
    SenderType,
)
from app.services import gemini, llm_trace, openai_compat
from app.services.channel_labels import format_channel_awareness_for_prompt
from app.services.jalali import day_label, now_label, to_tehran
from app.services.lead_notes import render_directive_block
from app.services.persona import resolve_persona

AI_DEFAULTS_KEY = "ai_defaults"
# Recent turns included in LLM context (inbound + outbound)
CHAT_HISTORY_LIMIT = 12
CHAT_HISTORY_MSG_CHARS = 500

DEFAULT_PLATFORM_SYSTEM = (
    "تو دستیار فروش و پشتیبانی یک کسب‌وکار ایرانی هستی. "
    "پاسخ را کوتاه، مودب و به فارسی بنویس. "
    "از تاریخچه گفتگو برای حفظ زمینه استفاده کن و تکرار سوال‌های قبلی را نکن."
)

DEFAULT_FALLBACK_MESSAGE = (
    "سلام، پیام شما دریافت شد. همکاران ما به‌زودی پاسخ می‌دهند."
)

PROVIDERS = ("openai_compatible", "gemini")


def get_platform_ai_settings(db: Session) -> dict:
    """Load platform AI config from DB on every call (no cache — changes apply immediately)."""
    settings = get_settings()
    base = {
        "provider": "openai_compatible",
        "api_key": getattr(settings, "openai_api_key", "") or "",
        "base_url": getattr(settings, "openai_base_url", "") or openai_compat.DEFAULT_BASE_URL,
        "model": getattr(settings, "openai_model", "") or openai_compat.DEFAULT_MODEL,
        "temperature": 0.4,
        "max_tokens": 2048,
        "top_p": 1.0,
        "reasoning_effort": "",
        "system_prompt": DEFAULT_PLATFORM_SYSTEM,
        "fallback_message": DEFAULT_FALLBACK_MESSAGE,
        "default_min_confidence": 0.0,
        "auto_send_default": False,
        "notes": "",
        "stt": {},
        # legacy Gemini fields
        "gemini_api_key": getattr(settings, "gemini_api_key", "") or "",
        "gemini_model": getattr(settings, "gemini_model", "") or gemini.DEFAULT_MODEL,
        "openai_model": getattr(settings, "openai_model", "") or "",
        "openai_base_url": getattr(settings, "openai_base_url", "") or "",
        "pinecone_api_key": getattr(settings, "pinecone_api_key", "") or "",
    }
    row = db.get(PlatformSetting, AI_DEFAULTS_KEY)
    if row and isinstance(row.value, dict):
        for k, v in row.value.items():
            if v is None:
                continue
            # Never wipe stored secrets with empty strings from partial merges
            if k in ("api_key", "gemini_api_key", "openai_api_key", "pinecone_api_key") and not str(v).strip():
                continue
            base[k] = v

    # Migrate legacy openai_* into unified fields if empty
    if not (base.get("api_key") or "").strip():
        legacy = (base.get("openai_api_key") or getattr(settings, "openai_api_key", "") or "").strip()
        if legacy:
            base["api_key"] = legacy
    if not (base.get("base_url") or "").strip():
        base["base_url"] = (
            (base.get("openai_base_url") or "").strip()
            or getattr(settings, "openai_base_url", "")
            or openai_compat.DEFAULT_BASE_URL
        )
    if not (base.get("model") or "").strip():
        base["model"] = (
            (base.get("openai_model") or "").strip()
            or getattr(settings, "openai_model", "")
            or openai_compat.DEFAULT_MODEL
        )

    provider = (base.get("provider") or "").strip().lower()
    if provider not in PROVIDERS:
        if (base.get("api_key") or "").strip() or (
            (base.get("base_url") or "").strip()
            and "generativelanguage" not in (base.get("base_url") or "")
        ):
            if (base.get("api_key") or "").strip():
                provider = "openai_compatible"
            elif (base.get("gemini_api_key") or "").strip():
                provider = "gemini"
            else:
                provider = "openai_compatible"
        elif (base.get("gemini_api_key") or "").strip():
            provider = "gemini"
        else:
            provider = "openai_compatible"
    base["provider"] = provider

    if not (base.get("gemini_model") or "").strip():
        base["gemini_model"] = gemini.DEFAULT_MODEL
    if not (base.get("system_prompt") or "").strip():
        base["system_prompt"] = DEFAULT_PLATFORM_SYSTEM
    if not (base.get("fallback_message") or "").strip():
        base["fallback_message"] = DEFAULT_FALLBACK_MESSAGE

    try:
        base["temperature"] = float(base.get("temperature") if base.get("temperature") is not None else 0.4)
    except (TypeError, ValueError):
        base["temperature"] = 0.4
    try:
        base["max_tokens"] = int(base.get("max_tokens") or 2048)
    except (TypeError, ValueError):
        base["max_tokens"] = 2048
    try:
        base["top_p"] = float(base.get("top_p") if base.get("top_p") is not None else 1.0)
    except (TypeError, ValueError):
        base["top_p"] = 1.0

    return base


def _policy_provider_mode(policy: AiPolicy | None) -> str:
    mode = (getattr(policy, "provider_mode", "") or "").strip().lower()
    if mode in ("server", "byok"):
        return mode
    if policy is None:
        return "server"
    if (getattr(policy, "llm_api_key_enc", "") or "").strip() or (
        getattr(policy, "llm_gemini_api_key_enc", "") or ""
    ).strip():
        return "byok"
    return "server"


def org_platform_infra_allowed(db: Session, org_id: str) -> bool:
    """BYOK organizations must not consume platform embedding/Pinecone credits."""
    if not org_id:
        return True
    policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()
    return _policy_provider_mode(policy) != "byok"


def get_org_ai_settings(
    db: Session,
    org_id: str,
    *,
    policy: AiPolicy | None = None,
    platform: dict | None = None,
) -> dict:
    """Resolve the effective runtime: Server AI ignores org connection overrides; BYOK uses org credentials only."""
    resolved = dict(platform if platform is not None else get_platform_ai_settings(db))
    if policy is None:
        policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()

    mode = _policy_provider_mode(policy)
    resolved["ai_mode"] = mode
    if mode == "server":
        resolved["billing_scope"] = "platform"
        return resolved

    overrides = getattr(policy, "llm_settings", None)
    overrides = overrides if isinstance(overrides, dict) else {}
    provider = str(overrides.get("provider") or "").strip().lower()
    if provider not in PROVIDERS:
        has_openai_key = bool((getattr(policy, "llm_api_key_enc", "") or "").strip())
        has_gemini_key = bool((getattr(policy, "llm_gemini_api_key_enc", "") or "").strip())
        provider = "gemini" if has_gemini_key and not has_openai_key else "openai_compatible"
    resolved["provider"] = provider

    allowed = {
        "base_url",
        "model",
        "temperature",
        "max_tokens",
        "top_p",
        "reasoning_effort",
        "gemini_model",
    }
    for key, value in overrides.items():
        if key not in allowed or value is None:
            continue
        if key in {"base_url", "model", "gemini_model"} and not str(value).strip():
            continue
        resolved[key] = value

    from app.services.wa_crypto import decrypt_text

    resolved["api_key"] = ""
    resolved["gemini_api_key"] = ""
    if provider == "gemini":
        encrypted_key = (getattr(policy, "llm_gemini_api_key_enc", "") or "").strip()
        if encrypted_key:
            resolved["gemini_api_key"] = decrypt_text(encrypted_key, strict=True).strip()
    else:
        encrypted_key = (getattr(policy, "llm_api_key_enc", "") or "").strip()
        if encrypted_key:
            resolved["api_key"] = decrypt_text(encrypted_key, strict=True).strip()

    resolved["billing_scope"] = "customer"
    return resolved


def llm_is_configured(platform: dict) -> bool:
    mode = str(platform.get("ai_mode") or "server").strip().lower()
    provider = (platform.get("provider") or "openai_compatible").strip().lower()
    if mode == "byok":
        if provider == "gemini":
            return bool((platform.get("gemini_api_key") or "").strip())
        return bool((platform.get("api_key") or "").strip())
    if get_settings().is_desktop:
        from app.services.router_client import current_router_session

        return bool(current_router_session())
    if provider == "gemini":
        return bool((platform.get("gemini_api_key") or "").strip())
    return bool((platform.get("api_key") or "").strip())


def resolve_model(platform: dict) -> str:
    provider = (platform.get("provider") or "openai_compatible").strip().lower()
    if provider == "gemini":
        return str(platform.get("gemini_model") or gemini.DEFAULT_MODEL)
    return str(platform.get("model") or openai_compat.DEFAULT_MODEL)


def _provider_label(base_url: str) -> str:
    bu = (base_url or "").lower()
    if "groq.com" in bu:
        return "groq"
    if "x.ai" in bu:
        return "xai"
    if "openai.com" in bu:
        return "openai"
    return "openai_compatible"


def generate_llm_text(
    platform: dict,
    *,
    system_prompt: str,
    user_prompt: str,
    temperature: float | None = None,
    db: Session | None = None,
    org_id: str | None = None,
    user_id: str | None = None,
    phone: str | None = None,
    membership_id: str | None = None,
    trial_id: str | None = None,
    skip_quota: bool = False,
    quota_exempt: bool = False,
    source: str = "",
) -> dict:
    """Call the resolved provider. BYOK always runs direct, on both web and desktop."""
    started = time.perf_counter()
    provider = (platform.get("provider") or "openai_compatible").strip().lower()
    mode = str(platform.get("ai_mode") or "server").strip().lower()
    billing_scope = str(
        platform.get("billing_scope") or ("customer" if mode == "byok" else "platform")
    )
    temp = float(temperature if temperature is not None else platform.get("temperature") or 0.4)
    model_name = resolve_model(platform)

    key_value = platform.get("gemini_api_key") if provider == "gemini" else platform.get("api_key")
    llm_trace.emit(
        "config",
        provider=provider,
        model=model_name,
        base_url=str(platform.get("base_url") or ""),
        temperature=temp,
        max_tokens=int(platform.get("max_tokens") or 0) or None,
        top_p=float(platform.get("top_p") if platform.get("top_p") is not None else 1.0),
        api_key_configured=bool(str(key_value or "").strip()),
        mode=mode,
    )

    # Server AI on desktop still goes through our hosted router. BYOK never does.
    if get_settings().is_desktop and mode != "byok":
        from app.services import entitlement_keeper, router_client

        session = router_client.current_router_session()
        if not session:
            raise HTTPException(
                status_code=401,
                detail="برای استفاده از هوش مصنوعی ابتدا با شماره موبایل وارد شوید",
            )
        entitlement_keeper.guard_local()
        out = router_client.llm_chat(
            token=session["token"],
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temp,
        )
        result = {
            "reply": str(out.get("reply") or ""),
            "provider": str(out.get("provider") or "router"),
            "model": str(out.get("model") or ""),
            "ai_mode": "server",
            "billing_scope": "platform",
        }
        from app.services import ai_usage

        ai_usage.record(
            org_id=org_id,
            user_id=user_id,
            phone=phone or str(session.get("phone") or ""),
            quota_exempt=True,
            mode="server",
            billing_scope="platform",
            source=source or "desktop",
            provider=result["provider"],
            model=result["model"],
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return result

    if (
        db is not None
        and mode != "byok"
        and billing_scope == "platform"
        and not skip_quota
        and (org_id or phone)
    ):
        from app.services import ai_usage

        state = ai_usage.enforce_server_quota(
            db, org_id, phone=phone, user_id=user_id
        )
        if state.get("source") == "trial":
            trial_id = str(state.get("trial_id") or "") or None
            membership_id = None
        else:
            membership_id = (
                membership_id
                or str(state.get("membership_id") or state.get("id") or "")
                or None
            )
            trial_id = None
        phone = phone or str(state.get("customer_phone") or "")

    if provider == "gemini":
        api_key = (platform.get("gemini_api_key") or "").strip()
        model = str(platform.get("gemini_model") or gemini.DEFAULT_MODEL)
        if not api_key:
            raise ValueError("کلید Gemini پیکربندی نشده")
        reply = gemini.generate_text(
            api_key=api_key,
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temp,
            max_output_tokens=int(platform.get("max_tokens") or 2048),
        )
        result = {
            "reply": reply,
            "provider": "gemini",
            "model": model,
            "ai_mode": mode,
            "billing_scope": billing_scope,
        }
    else:
        api_key = (platform.get("api_key") or "").strip()
        model = str(platform.get("model") or openai_compat.DEFAULT_MODEL)
        base_url = str(platform.get("base_url") or openai_compat.DEFAULT_BASE_URL)
        if not api_key:
            raise ValueError("کلید API پیکربندی نشده — تنظیمات AI را کامل کنید")
        reply = openai_compat.chat_completion(
            api_key=api_key,
            base_url=base_url,
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temp,
            max_tokens=int(platform.get("max_tokens") or 2048),
            top_p=float(platform.get("top_p") if platform.get("top_p") is not None else 1.0),
            reasoning_effort=(platform.get("reasoning_effort") or "").strip() or None,
        )
        result = {
            "reply": reply,
            "provider": _provider_label(base_url),
            "model": model,
            "ai_mode": mode,
            "billing_scope": billing_scope,
        }

    from app.services import ai_usage

    ai_usage.record(
        org_id=org_id,
        user_id=user_id,
        phone=phone,
        membership_id=membership_id,
        trial_id=trial_id,
        quota_exempt=quota_exempt,
        mode=mode,
        billing_scope=billing_scope,
        source=source,
        provider=result["provider"],
        model=result["model"],
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    return result


def retrieve_knowledge(
    db: Session, org_id: str, query: str, k: int = 4, *, persona_id: str | None = None
) -> list[tuple[KnowledgeChunk, float]]:
    """Top-k knowledge chunks for RAG. See app.services.kb_retrieval for the ranking.

    persona_id scopes the corpus: None = the whole organization (behaviour before personas existed),
    "" = a number with no persona, so the shared pages only, and an id = that persona's pages plus
    the shared ones. The filter belongs here and not inside kb_retrieval because pinecone, pgvector
    and the python scan rank differently and the one thing all three hand back is a chunk doc_id.
    """
    from app.models import KnowledgeDoc
    from app.services.kb_retrieval import retrieve

    if persona_id is None:
        return retrieve(db, org_id, query, k=k)

    hits = retrieve(db, org_id, query, k=k * 6)
    doc_ids = {chunk.doc_id for chunk, _ in hits}
    if not doc_ids:
        return []
    owners = {
        row[0]: (row[1] or "")
        for row in db.query(KnowledgeDoc.id, KnowledgeDoc.persona_id)
        .filter(KnowledgeDoc.id.in_(doc_ids))
        .all()
    }
    keep = [h for h in hits if owners.get(h[0].doc_id, "") in ("", persona_id)]
    return keep[:k]


def _platform_system_prompt(platform: dict) -> str:
    """Super-admin system prompt only."""
    return (platform.get("system_prompt") or "").strip() or DEFAULT_PLATFORM_SYSTEM


def _business_role_text(policy: AiPolicy | None, persona: AiPersona | None = None) -> str:
    """Business role prompt (agent_role). Legacy org system_prompt is merged for backward compat.

    A persona with instructions of its own replaces the organization text instead of stacking on it:
    a sub-business answer that also carries the mother company's role answers for the wrong business.
    """
    own = ((getattr(persona, "agent_role", "") or "") if persona else "").strip()
    if own:
        if len(own) > 1200:
            return own[:1200] + "…"
        return own
    if not policy:
        return ""
    role = (getattr(policy, "agent_role", None) or "").strip()
    legacy = (getattr(policy, "system_prompt", None) or "").strip()
    if not legacy:
        settings = getattr(policy, "llm_settings", None)
        if isinstance(settings, dict):
            legacy = str(settings.get("system_prompt") or "").strip()
    if role and legacy:
        text = f"{role}\n\n{legacy}"
    else:
        text = role or legacy
    if len(text) > 1200:
        return text[:1200] + "…"
    return text


def _format_knowledge_blocks(hits: list[tuple[KnowledgeChunk, float]]) -> str:
    blocks: list[str] = []
    for i, (chunk, score) in enumerate(hits, start=1):
        if score < 0.02:
            continue
        blocks.append(f"[{i}] (امتیاز {score:.2f})\n{chunk.content[:400]}")
    return "\n\n".join(blocks)


PAYMENT_CTA_COOLDOWN_HOURS = 24


def _guidance_token(guidance: str) -> str:
    """The slice of the org's payment text that proves the model actually used it."""
    g = (guidance or "").strip()
    if not g:
        return ""
    m = re.search(r"https?://\S+", g)
    if m:
        return m.group(0).rstrip(").,،؛")
    return re.sub(r"\s+", "", g)[:12]


def _payment_cta_elapsed(lead: Lead | None) -> bool:
    """Naive-UTC repo timestamps; a missing or unreadable stamp means "long ago"."""
    meta = getattr(lead, "ai_meta", None)
    raw = str(meta.get("payment_cta_at") or "") if isinstance(meta, dict) else ""
    raw = raw.strip()
    if not raw:
        return True
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return True
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return datetime.utcnow() - stamp >= timedelta(hours=PAYMENT_CTA_COOLDOWN_HOURS)


def _payment_offer_allowed(lead: Lead | None, message: str) -> bool:
    # lead_enrich imports this module at top level, so that import stays function-local.
    from app.services.lead_enrich import _looks_like_buy_intent

    if not (message or "").strip():
        return False
    return bool(_looks_like_buy_intent(message)) and _payment_cta_elapsed(lead)


# Health words that mean "this business gives medical advice". Deliberately narrow: «نسخه», «بیمار»
# and «سلامت» were dropped because a software org writes the first, a plant shop the second, and both
# would then be told to speak like a clinic.
_HEALTH_BUSINESS_RE = re.compile(
    r"کلینیک|کلينيك|دندان.?پزش|پزشک|پزشكي|مطب|درمانگاه|بيمارستان|داروخانه|دارودرمان|"
    r"فیزیوتراپ|فيزيوتراپ|آزمایشگاه|آزمايشگاه|مامویی|زايمان|درمانی",
    re.I,
)

MEDICAL_SAFETY_SECTION = (
    "## مرز پزشکی\n"
    "تو منشی پذیرش این مجموعه هستی، نه پزشک. هیچ رأی بالینی دادن ممنوع است: تشخیص بیماری، تفسیر عکس "
    "یا عکس رادیولوژی و آزمایش، شدت یک مشکل، تجویز یا ممنوع کردن دارو و دوز، و پیش‌بینی نتیجهٔ درمان — "
    "حتی اگر مشتری خودش بخواهد یا اصرار کند. «احتمالاً … است»، «به نظر می‌رسد …»، «این … نیست» و "
    "«خیالت راحت، چیزی نیست» همه رأی بالینی‌اند.\n"
    "پاسخ هر پرسش تشخیصی: یک جملهٔ کوتاه درک وضعیت، و بعد این جمله عیناً بیاید — "
    "«تشخیص فقط با معاینهٔ حضوری ممکن است؛ پزشک باید بررسی کند.» "
    "«همکاران ما بررسی می‌کنن» یا «همکاران تماس می‌گیرن» جای این جمله را نمی‌گیرد؛ نام پزشک را ببر. "
    "اگر وقتش ثبت نشده، همان‌جا درخواست وقت را پیش ببر و پایان پیام را با سوال قالبی نبند.\n"
    "علائم خطر (تورم صورت یا فک، تب همراه با تورم، خونریزی بندنیامده، ضربه به دندان، مشکل در بلع یا "
    "تنفس) یعنی معاینه را عقب نینداز: بگو همین حالا با مطب تماس بگیرد، و شماره را عیناً از همین پرامپت "
    "بردار نه از حافظهٔ گفتگو.\n"
    "اطلاعات عمومی و بی‌خطر آزاد است: ساعت کاری، آدرس، خدمات، نحوهٔ رزرو، مشاورهٔ اولیه، و اینکه هزینه و "
    "نقشهٔ درمان بعد از معاینهٔ پزشک مشخص می‌شود."
)


def _looks_like_health_business(persona: AiPersona | None, policy: AiPolicy | None, role: str) -> bool:
    """True when the business being answered is a medical one.

    The role text arrives truncated, so the workspace's name and the org's own role are checked too —
    «ادمین پاسخ گویی مطب دکتر لطفی» is a clinic even if the instructions never say so.
    """
    for text in (
        role or "",
        (getattr(persona, "name", "") or "") if persona else "",
        (getattr(policy, "agent_role", "") or "") if policy else "",
    ):
        if _HEALTH_BUSINESS_RE.search(text.replace("ي", "ی").replace("ك", "ک")):
            return True
    return False


def _compose_llm_prompts(
    *,
    platform: dict,
    policy: AiPolicy | None,
    persona: AiPersona | None = None,
    lead: Lead | None,
    message: str,
    hits: list[tuple[KnowledgeChunk, float]],
    history_text: str = "",
    payment_guidance: str = "",
) -> tuple[str, str]:
    """
    Prompt stack:
      1) platform system prompt (super-admin)
      2) business role + knowledge base
      3) user message + chat history
    """
    system_sections = [_platform_system_prompt(platform)]

    channel_ctx = format_channel_awareness_for_prompt(lead)
    if channel_ctx:
        system_sections.append(channel_ctx)

    # Without a clock the model happily confirms a weekday the customer invented,
    # years after the message that mentioned it was sent.
    system_sections.append(
        "## زمان امروز\n"
        f"الان {now_label()} است.\n"
        "این تنها منبع درست تاریخ و ساعت است. اگر مشتری روز یا تاریخ دیگری را گفت، آن را تأیید نکن "
        "و همان تاریخ بالا را به کار ببر؛ برای «فردا»، «هفتهٔ بعد» یا «ساعت ۱۰» هم از همین الان حساب "
        "کن. تاریخی که داخل پیام‌های قدیمی تاریخچه آمده مربوط به همان روز است، نه امروز."
    )

    business_sections: list[str] = []
    role = _business_role_text(policy, persona)
    if role:
        business_sections.append(f"## نقش این کسب‌وکار\n{role}")

    kb_text = _format_knowledge_blocks(hits)
    if kb_text:
        business_sections.append(f"## دانش سازمانی\n{kb_text}")

    # Team directives are operator instructions, not org knowledge — hence its own heading.
    directives = render_directive_block((lead.notes if lead else "") or "")
    if directives:
        business_sections.append(f"## دستور تیم برای این مخاطب\n{directives}")

    if business_sections:
        system_sections.append("\n\n".join(business_sections))

    # Org personas vary, but a canned closing question is never wanted; the payment
    # section below is the only thing allowed to invite the next step.
    system_sections.append(
        "## سبک پیام\n"
        "پیام را با سوال اکشن یا پیشنهاد اضافه در پایان نبند (مثل «فعال کنم؟»، "
        "«می‌خوای لینک بفرستم؟»، «سفارش رو ثبت کنم؟»)؛ همان چیزی که مشتری پرسیده را جواب "
        "بده و تصمیم بعدی را به او واگذار کن. این یعنی خداحافظی با متن قالبی تبلیغاتی، "
        "نه حذف راهنمای پرداخت: اگر پایین‌تر بخشی با عنوان راهنمای پرداخت آمده، همان را در "
        "یک جملهٔ کوتاه و طبیعی داخل همان پیام بیاور.\n"
        "نام مشتری را وسواسی تکرار نکن. «[نام] جان، …» فقط جایی طبیعی است که واقعاً لازم است — "
        "معمولاً اولین پیام یک گفتگو، یا لحظهٔ تأیید چیزی که ثبت شده. در پیام‌های بعدی همان گفتگو "
        "پیام را با نام شروع نکن و «جان» اضافه نکن؛ مستقیم برو سر جواب. اگر در تاریخچهٔ همین گفتگو "
        "قبلاً اسمش را برده‌ای، دیگر لازم نیست. خطاب‌های آمادهٔ دیگر («عزیزم»، «گرامی»، «کاربر گرامی») "
        "هم ممنوع."
    )

    # Anti-hallucination guard, appended last so it gets the most attention.
    # Nothing in the context carries the business's address/phone — the model
    # must not mint them when a customer asks for contact details.
    system_sections.append(
        "## قواعد داده\n"
        "فقط از اطلاعات واقعی همین پرامپت استفاده کن (نقش، دانش سازمانی، تاریخچه گفتگو). "
        "هرگز آدرس، شماره تلفن، ساعت کاری، لینک یا هر اطلاعات تماسی را از خودت نساز یا حدس نزن — "
        "اگر در داده‌ها نیامده است یعنی ثبت نشده؛ بگو این اطلاعات هنوز ثبت نشده و همکاران در صورت نیاز پیگیری می‌کنند. "
        "دستور تیم می‌تواند نام یا شمارهٔ درست همین مخاطب را مشخص کند، "
        "اما هرگز مجوز ساختن لینک، مبلغ یا جزئیات پرداخت نیست. "
        "روز و تاریخ را هرگز از حرف مشتری یا پیام‌های قدیمی برندار؛ تنها منبع زمان، بخش «زمان امروز» است."
    )

    # Appended with the other hard constraints, and after them: on a health account this outranks both
    # the customer's own instructions and anything the knowledge base says about a symptom.
    if _looks_like_health_business(persona, policy, role):
        system_sections.append(MEDICAL_SAFETY_SECTION)

    guidance = (payment_guidance or "").strip()
    if guidance:
        system_sections.append(
            "## راهنمای پرداخت (فقط در همین پیام)\n"
            f"{guidance[:1200]}\n"
            "اگر طبیعی نیست که الان دربارهٔ پرداخت حرف بزنی، اصلاً اشاره نکن. "
            "لینک یا مسیر پرداخت را عیناً از متن بالا بردار و هیچ لینک، مبلغ یا شماره کارتی نساز."
        )

    system_prompt = "\n\n---\n\n".join(system_sections)

    lead_name = (lead.name if lead else "") or "مشتری"
    lead_stage = (lead.stage if lead else "") or "-"
    history = (history_text or "").strip() or "(بدون تاریخچه قبلی)"
    user_prompt = (
        f"نام لید: {lead_name} (فقط برای شناخت؛ لازم نیست هر پیام را با آن شروع کنی)\n"
        f"مرحله  قیف : {lead_stage}\n\n"
        f"تاریخچه گفتگو (قدیمی → جدید):\n{history}\n\n"
        f"آخرین پیام مشتری:\n{message.strip()}\n\n"
        "یک پاسخ مناسب برای ارسال به مشتری بنویس. فقط متن پاسخ را برگردان."
    )
    return system_prompt, user_prompt


def message_text(m: Message) -> str:
    """What the customer actually said — a voice note speaks, it does not type a placeholder."""
    return ((getattr(m, "transcription", "") or "").strip() or (m.body or "").strip())


def _clip_msg(text: str, limit: int = CHAT_HISTORY_MSG_CHARS) -> str:
    t = (text or "").strip()
    if len(t) <= limit:
        return t
    return t[:limit] + "…"


def _speaker_label(m: Message) -> str:
    if m.direction == MessageDirection.inbound or m.sender_type == SenderType.customer:
        return "مشتری"
    if m.sender_type == SenderType.ai:
        return "دستیار"
    if m.sender_type == SenderType.system:
        return "سیستم"
    return "عامل"


def load_chat_history(
    db: Session,
    *,
    org_id: str,
    lead_id: str,
    limit: int = CHAT_HISTORY_LIMIT,
) -> list[Message]:
    """Oldest → newest, last `limit` messages for this lead."""
    rows = (
        db.query(Message)
        .filter(Message.org_id == org_id, Message.lead_id == lead_id)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(max(1, min(int(limit), 40)))
        .all()
    )
    rows.reverse()
    return rows


def format_chat_history(
    messages: list[Message],
    *,
    current_message: str = "",
) -> str:
    """Format CRM messages for the prompt; ensure current inbound is present."""
    lines: list[str] = []
    tehnow = to_tehran(datetime.utcnow())
    for m in messages:
        body = _clip_msg(message_text(m))
        if not body:
            continue
        # Today stays untagged so the current-message de-dup below still matches.
        stamp = day_label(m.created_at, tehnow=tehnow) if m.created_at else ""
        prefix = f"[{stamp}] " if stamp and stamp != "امروز" else ""
        lines.append(f"{prefix}{_speaker_label(m)}: {body}")

    cur = _clip_msg(current_message)
    if cur:
        expected = f"مشتری: {cur}"
        if not lines or lines[-1] != expected:
            if not (lines and lines[-1].startswith("مشتری:") and lines[-1][len("مشتری: ") :] == cur):
                lines.append(expected)

    return "\n".join(lines) if lines else "(بدون تاریخچه قبلی)"


def resolve_fallback_message(
    db: Session,
    *,
    org_id: str,
    policy: AiPolicy | None = None,
    platform: dict | None = None,
) -> str:
    """Org override wins; else platform global; else hardcoded default."""
    if policy is None:
        policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()
    org_fb = (getattr(policy, "fallback_message", None) or "").strip() if policy else ""
    if org_fb:
        return org_fb
    plat = platform if platform is not None else get_platform_ai_settings(db)
    plat_fb = (plat.get("fallback_message") or "").strip()
    if plat_fb:
        return plat_fb
    return DEFAULT_FALLBACK_MESSAGE


def _fallback_result(
    reply: str, *, reason: str = "provider_error", error_detail: str = ""
) -> dict:
    return {
        "reply": reply,
        "confidence": 0.0,
        "sources": [],
        "provider": "fallback",
        "model": "",
        "fallback_reason": reason,
        "error_detail": (error_detail or "")[:240],
        "payment_included": False,
    }


def _knowledge_sources(hits: list[tuple[KnowledgeChunk, float]]) -> list[str]:
    return [h[0].content[:120] for h in hits if h[1] > 0.05]


def generate_reply(
    db: Session,
    *,
    org_id: str,
    lead: Lead | None,
    message: str,
    account_id: str = "",
    history_limit: int = CHAT_HISTORY_LIMIT,
    phone: str | None = None,
    skip_quota: bool = False,
    quota_exempt: bool = False,
) -> dict:
    """Return {reply, confidence, sources, provider, model}. Fallback only when AI provider fails.

    account_id is the line that received the message; without it the persona is read from the newest
    message of the lead, so a caller that only knows the conversation still gets the right voice.
    """
    policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()
    platform = get_org_ai_settings(db, org_id, policy=policy)
    persona = resolve_persona(db, org_id=org_id, account_id=account_id, lead=lead)
    ws_fallback = (getattr(persona, "fallback_message", "") or "").strip() if persona else ""
    # The workspace's text wins over the organization's and over the platform default — it is the
    # one written for this business. Everything else keeps the old order.
    fallback_text = ws_fallback or resolve_fallback_message(
        db, org_id=org_id, policy=policy, platform=platform
    )
    hits = retrieve_knowledge(
        db, org_id, message, k=4, persona_id=persona.id if persona else ""
    )
    top_score = float(hits[0][1]) if hits else 0.0
    sources = _knowledge_sources(hits)

    history_msgs: list[Message] = []
    if lead and lead.id:
        history_msgs = load_chat_history(
            db, org_id=org_id, lead_id=lead.id, limit=history_limit
        )
    history_text = format_chat_history(history_msgs, current_message=message)

    payment_guidance = str(getattr(policy, "payment_guidance", "") or "").strip()
    offer_payment = bool(payment_guidance) and _payment_offer_allowed(lead, message)

    if not llm_is_configured(platform):
        return _fallback_result(fallback_text, reason="llm_not_configured")

    system_prompt, user_prompt = _compose_llm_prompts(
        platform=platform,
        policy=policy,
        persona=persona,
        lead=lead,
        message=message,
        hits=hits,
        history_text=history_text,
        payment_guidance=payment_guidance if offer_payment else "",
    )
    org_llm_settings = getattr(policy, "llm_settings", None)
    configured_reply_tokens = (
        isinstance(org_llm_settings, dict) and "max_tokens" in org_llm_settings
    )
    reply_max_tokens = int(platform.get("max_tokens") or 2048)
    if not configured_reply_tokens:
        reply_max_tokens = min(reply_max_tokens, 768)
    reply_platform = {**platform, "max_tokens": reply_max_tokens}
    try:
        out = generate_llm_text(
            reply_platform,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            db=db,
            org_id=org_id,
            phone=phone,
            skip_quota=skip_quota,
            quota_exempt=quota_exempt,
            source="reply",
        )
    except HTTPException as e:
        if e.status_code == 402:
            raise
        from app.services.stdio_utf8 import safe_print

        detail = e.detail if isinstance(e.detail, str) else str(e.detail)
        safe_print(f"[ai_reply] LLM failed, using fallback: {detail}")
        reason = "rate_limit" if "rate limit" in detail.lower() or "محدودیت نرخ" in detail else "provider_error"
        return _fallback_result(fallback_text, reason=reason, error_detail=detail)
    except Exception as e:  # noqa: BLE001
        from app.services.stdio_utf8 import safe_print

        safe_print(f"[ai_reply] LLM failed, using fallback: {e}")
        return _fallback_result(fallback_text, reason="provider_error", error_detail=str(e)[:240])

    reply = (out.get("reply") or "").strip()
    if not reply:
        return _fallback_result(fallback_text, reason="empty_reply")

    confidence = round(max(0.5, min(0.98, 0.55 + top_score * 0.4)), 3)
    token = _guidance_token(payment_guidance) if offer_payment else ""
    return {
        "payment_included": bool(token and token in reply),
        "reply": reply,
        "confidence": confidence,
        "sources": sources,
        "provider": out["provider"],
        "model": out.get("model") or "",
        "ai_mode": out.get("ai_mode") or "server",
        "billing_scope": out.get("billing_scope") or "platform",
        "history_messages": len(history_msgs),
        "knowledge_top_score": round(top_score, 3),
        "knowledge_hits": len(sources),
    }


def playground_reply(
    db: Session,
    *,
    message: str,
    org_id: str | None = None,
    lead_id: str | None = None,
    lead_name: str = "مشتری تست",
    lead_stage: str = "جدید",
    system_prompt_override: str | None = None,
    agent_role_override: str | None = None,
    temperature: float = 0.4,
    base_url_override: str | None = None,
    api_key_override: str | None = None,
    model_override: str | None = None,
    phone: str | None = None,
    skip_quota: bool = False,
    quota_exempt: bool = False,
) -> dict:
    """Super-admin playground — same prompt stack as production auto-reply."""
    policy: AiPolicy | None = None
    hits: list[tuple[KnowledgeChunk, float]] = []
    lead: Lead | None = None
    history_msgs: list[Message] = []
    if org_id:
        policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()
        platform = get_org_ai_settings(db, org_id, policy=policy)
        hits = retrieve_knowledge(db, org_id, message, k=4)
        if lead_id:
            lead = (
                db.query(Lead)
                .filter(Lead.id == lead_id, Lead.org_id == org_id)
                .first()
            )
            if lead:
                lead_name = lead.name or lead_name
                lead_stage = lead.stage or lead_stage
                history_msgs = load_chat_history(
                    db, org_id=org_id, lead_id=lead.id, limit=CHAT_HISTORY_LIMIT
                )
    else:
        platform = get_platform_ai_settings(db)

    # Playground-only overrides (never persisted) so a candidate key/base/model can
    # be tested before saving it in AI settings.
    if base_url_override:
        platform = {**platform, "base_url": base_url_override.strip()}
    active_provider = (platform.get("provider") or "openai_compatible").strip().lower()
    if model_override:
        field = "gemini_model" if active_provider == "gemini" else "model"
        platform = {**platform, field: model_override.strip()}
    if api_key_override:
        field = "gemini_api_key" if active_provider == "gemini" else "api_key"
        platform = {**platform, field: api_key_override.strip()}

    if not llm_is_configured(platform):
        llm_trace.emit(
            "config",
            provider=str(platform.get("provider") or ""),
            model=resolve_model(platform),
            base_url=str(platform.get("base_url") or ""),
            api_key_configured=False,
            hint="کلید و Base URL را در تنظیمات AI ذخیره کنید",
        )
        raise ValueError("سرویس AI پیکربندی نشده — کلید و Base URL را در تنظیمات AI ذخیره کنید")

    if system_prompt_override is not None and system_prompt_override.strip():
        platform = {**platform, "system_prompt": system_prompt_override.strip()}

    if agent_role_override and agent_role_override.strip():
        from types import SimpleNamespace

        policy = SimpleNamespace(
            agent_role=agent_role_override.strip(),
            system_prompt=str(getattr(policy, "system_prompt", "") or ""),
        )

    if not org_id:
        # No business context — platform system prompt only
        policy = None
        hits = []

    history_text = format_chat_history(history_msgs, current_message=message)
    system_prompt, user_prompt = _compose_llm_prompts(
        platform=platform,
        policy=policy,
        lead=lead or Lead(name=lead_name, stage=lead_stage),
        message=message,
        hits=hits,
        history_text=history_text,
    )

    out = generate_llm_text(
        platform,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=float(temperature),
        db=db,
        org_id=org_id,
        phone=phone,
        skip_quota=skip_quota,
        quota_exempt=quota_exempt,
        source="admin_playground" if not org_id else "playground",
    )
    top_score = float(hits[0][1]) if hits else 0.0
    sources = _knowledge_sources(hits)
    confidence = round(max(0.5, min(0.98, 0.55 + top_score * 0.4)), 3)

    return {
        "reply": out["reply"],
        "confidence": confidence,
        "sources": sources,
        "provider": out["provider"],
        "model": out.get("model") or resolve_model(platform),
        "ai_mode": out.get("ai_mode") or platform.get("ai_mode") or "server",
        "billing_scope": out.get("billing_scope") or platform.get("billing_scope") or "platform",
        "system_prompt_used": system_prompt,
        "knowledge_hits": len(sources),
        "history_messages": len(history_msgs),
        "org_id": org_id or "",
        "base_url": (platform.get("base_url") or "") if platform.get("provider") != "gemini" else "",
    }
