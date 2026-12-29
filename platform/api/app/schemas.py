from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.services.crm_taxonomy import AUTO_REPLY_STAGES


def _coerce_exact_date(value: Any) -> Any:
    """Accept ``YYYY-MM-DD`` or an ISO datetime and keep only the date part.

    The Jalali picker emits ``2026-11-20T12:00:00`` (noon avoids timezone
    drift), but a plain ``date`` field rejects any non-zero time, so trim it.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text_value = value.strip()
        if not text_value:
            return None
        try:
            return datetime.fromisoformat(text_value.replace("Z", "+00:00")).date()
        except ValueError:
            return date.fromisoformat(text_value)
    return value


class OtpRequestIn(BaseModel):
    phone: str


class OtpVerifyIn(BaseModel):
    phone: str
    code: str
    display_name: str = ""
    org_name: str = ""
    referral_code: str = ""


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user_id: str
    org_id: str
    role: str
    is_new: bool = False
    onboarding_step: str = "done"
    is_demo: bool = False  # True when issued via /auth/demo/login (sales demo)


class TokenRefreshIn(BaseModel):
    refresh_token: str = Field(min_length=16)
    org_id: str = ""


class LogoutIn(BaseModel):
    refresh_token: str = Field(min_length=16)


class OrgOut(BaseModel):
    id: str
    name: str
    plan: str
    limits: dict[str, Any]
    onboarding_step: str = "done"
    industry: str = ""
    city: str = ""
    plan_expires_at: str | None = None
    days_remaining: int | None = None
    plan_label: str = ""


class MemberOut(BaseModel):
    id: str
    user_id: str
    phone: str
    display_name: str
    role: str
    avatar_url: str = ""


class UserProfileIn(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    display_name: str | None = None
    email: str | None = None
    birthdate: date | None = None
    job_title: str | None = None
    bio: str | None = None

    @field_validator("birthdate", mode="before")
    @classmethod
    def _exact_birthdate(cls, value: Any) -> Any:
        return _coerce_exact_date(value)


class InviteIn(BaseModel):
    phone: str
    role: str = "agent"
    display_name: str = ""


class PlanUpdateIn(BaseModel):
    plan: str


class ChannelAccountIn(BaseModel):
    channel: str = "whatsapp"
    label: str = ""
    external_id: str = ""
    phone: str = ""  # WA alias for external_id
    connector_type: str = "baileys"  # baileys | divar_api | bale_api


class ChannelLabelIn(BaseModel):
    # Sessions, ads and the edge lanes address an account by id or external_id, never by this string.
    label: str
    # None = leave the attachment alone, "" = the organization's own voice, an id = attach that persona.
    persona_id: str | None = None


class PersonaIn(BaseModel):
    name: str = ""
    agent_role: str | None = None


class WorkspaceRulesIn(BaseModel):
    """One workspace's say in how its numbers answer. Every field is optional.

    None = leave alone, "" (or -1) = follow the organization again. An empty allowed_stages list
    also means "follow the organization" — the panel never offers "answer nothing", which is what a
    stored [] means at the gate, so it can only be set through SQL.
    """

    auto_send_mode: str | None = None
    business_hours_mode: str | None = None
    hours_start: str | None = None
    hours_end: str | None = None
    min_confidence_override: float | None = None
    allowed_stages: list[str] | None = None
    fallback_message: str | None = None


class WorkspaceMoveIn(BaseModel):
    """Point these numbers at a workspace. "" sends them back to the organization's own voice."""

    account_ids: list[str] = Field(default_factory=list)
    persona_id: str = ""


class ChannelAccountOut(BaseModel):
    id: str
    channel: str
    label: str
    external_id: str
    phone: str  # WA alias
    status: str
    connector_type: str = "baileys"
    pairing_state: str = "disconnected"
    wa_jid: str = ""
    # Divar only: the connector's last wallet read, so the panel can show a balance per number
    wallet_toman: int = 0
    wallet_checked_at: datetime | None = None
    persona_id: str = ""
    hosting: str = "server"


class DivarPairStartIn(BaseModel):
    phone: str


class DivarPairCodeIn(BaseModel):
    code: str


class DivarPairStatusOut(BaseModel):
    account_id: str
    pairing_state: str
    status: str
    phone: str = ""
    connector_type: str = "divar_api"
    message: str = ""


class DivarAuthStateIn(BaseModel):
    cookies_json: str = ""
    pending_json: str = ""
    cursors_json: str = ""


class DivarAuthStateOut(BaseModel):
    account_id: str
    cookies_json: str = ""
    pending_json: str = ""
    cursors_json: str = ""


class BalePairStartIn(BaseModel):
    phone: str


class BalePairCodeIn(BaseModel):
    code: str


class BalePairStatusOut(BaseModel):
    account_id: str
    pairing_state: str
    status: str
    phone: str = ""
    display_name: str = ""
    user_id: str = ""
    connector_type: str = "bale_api"
    sent_code_type: int | None = None
    message: str = ""


class BaleAuthStateIn(BaseModel):
    token_json: str = ""
    pending_json: str = ""
    cursors_json: str = ""


class BaleAuthStateOut(BaseModel):
    account_id: str
    token_json: str = ""
    pending_json: str = ""
    cursors_json: str = ""


# Backward-compatible aliases
WhatsAppAccountIn = ChannelAccountIn
WhatsAppAccountOut = ChannelAccountOut


class WaPairStatusOut(BaseModel):
    account_id: str
    pairing_state: str
    status: str
    qr_payload: str = ""
    wa_jid: str = ""
    connector_type: str = "baileys"
    phone: str = ""
    # Seconds before the panel may re-request pairing (0 = ready now)
    pair_wait_sec: int = 0
    # Connector-reported refusal (e.g. "rate_limited" — WhatsApp refused the code request)
    pair_error: str = ""


class WaPairCodeStartIn(BaseModel):
    """Start Baileys pairing-code flow (8-digit code on phone)."""

    phone: str


class WaAuthStateIn(BaseModel):
    creds_json: str = ""
    keys_json: str = ""


class WaAuthStateOut(BaseModel):
    account_id: str
    creds_json: str = ""
    keys_json: str = ""


class WaPairStateIn(BaseModel):
    pairing_state: str = "disconnected"
    qr_payload: str = ""
    wa_jid: str = ""
    status: str = ""
    external_id: str = ""
    pair_error: str = ""


class WaGroupParticipantsOut(BaseModel):
    group_jid: str
    subject: str = ""
    participants: list[dict] = Field(default_factory=list)


class WaChatAssignmentIn(BaseModel):
    """Connector → API: a WhatsApp Business chat assignment changed."""
    account_id: str
    external_chat_id: str
    agent_id: str = ""
    agent_name: str = ""


class WaAgentOut(BaseModel):
    """A WhatsApp Business agent available for chat assignment."""
    id: str
    name: str
    device_id: int = 0
    is_me: bool = False
    deleted: bool = False
    # CRM member matched by phone (may be empty)
    member_id: str = ""
    member_name: str = ""


class WaAssignIn(BaseModel):
    """Panel → API: assign a WhatsApp chat to a business agent ("" clears)."""
    lead_id: str
    agent_id: str = ""


class WaContactUsernameIn(BaseModel):
    """Connector → API: a WhatsApp contact's username changed (None = removed)."""
    account_id: str
    jid: str
    username: str | None = None


class WaLabelIn(BaseModel):
    """Connector → API: one WhatsApp Business label (labels.edit)."""
    id: str
    name: str = ""
    color: str = ""
    predefined_id: str | None = None
    deleted: bool = False


class WaLabelsIn(BaseModel):
    """Connector → API: label list from labels.edit or the first app-state sync."""
    account_id: str
    labels: list[WaLabelIn]


class WaLabelAssociationIn(BaseModel):
    """Connector → API: a label attached to / removed from a chat."""
    account_id: str
    chat_id: str
    label_id: str
    action: str = "add"  # add | remove


class WaResolveUsernameIn(BaseModel):
    """Panel → API: find an account (and lead) by @username."""
    username: str
    key: str = ""  # username key when the account protects theirs


class HeartbeatIn(BaseModel):
    account_id: str
    device_id: str
    role: str = "agent"


class LeadIn(BaseModel):
    name: str = ""
    phone: str = ""
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    birthdate: date | None = None
    city: str = ""
    address: str = ""
    group_id: str = ""
    external_chat_id: str | None = ""
    wa_lid: str = ""
    post_token: str = ""
    source_channel: str = ""
    chat_type: str = "pv"
    stage: str | None = None
    tags: list[str] = Field(default_factory=list)
    notes: str = ""
    assignee_id: str | None = None
    bot_paused: bool | None = None
    account_id: str | None = None
    chat_name: str = ""

    @field_validator("birthdate", mode="before")
    @classmethod
    def _exact_birthdate(cls, value: Any) -> Any:
        return _coerce_exact_date(value)


class LeadChannelLinkOut(BaseModel):
    account_id: str
    channel: str = ""
    external_chat_id: str | None = None
    account_label: str = ""


class LeadOut(BaseModel):
    id: str
    name: str
    phone: str
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    birthdate: date | None = None
    avatar_url: str = ""
    city: str = ""
    address: str = ""
    group_id: str
    external_chat_id: str | None = None
    wa_lid: str = ""
    post_token: str = ""
    source_channel: str = ""
    contact_channels: list[str] = Field(default_factory=list)
    channel_links: list[LeadChannelLinkOut] = Field(default_factory=list)
    chat_type: str
    stage: str
    board_order: int = 0
    tags: list[str]
    notes: str
    lead_score: float = 0.0
    ai_meta: dict = Field(default_factory=dict)
    assignee_id: str | None
    bot_paused: bool
    last_message_at: datetime | None
    created_at: datetime
    updated_at: datetime


class LeadPatchIn(BaseModel):
    name: str | None = None
    phone: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None
    birthdate: date | None = None
    city: str | None = None
    address: str | None = None
    group_id: str | None = None
    external_chat_id: str | None = None
    wa_lid: str | None = None
    post_token: str | None = None
    source_channel: str | None = None
    chat_type: str | None = None
    stage: str | None = None
    tags: list[str] | None = None
    notes: str | None = None
    lead_score: float | None = None
    assignee_id: str | None = None
    bot_paused: bool | None = None
    board_order: int | None = None

    @field_validator("birthdate", mode="before")
    @classmethod
    def _exact_birthdate(cls, value: Any) -> Any:
        return _coerce_exact_date(value)


class LeadBoardOrderItem(BaseModel):
    id: str
    stage: str
    board_order: int


class LeadBoardReorderIn(BaseModel):
    updates: list[LeadBoardOrderItem]


class TaskIn(BaseModel):
    title: str = ""
    message: str = ""
    lead_id: str | None = None
    sprint_id: str | None = None
    assignee_id: str | None = None
    due_at: datetime | None = None
    status: str | None = None
    source: str = "manual"
    source_message_id: str = ""
    conversation_excerpt: str = ""
    priority: int = 2
    story_points: float | None = None
    remaining_work: float | None = None
    tags: list[str] = Field(default_factory=list)
    acceptance: str = ""
    start_at: datetime | None = None
    parent_id: str | None = None


class TaskPatchIn(BaseModel):
    title: str | None = None
    message: str | None = None
    lead_id: str | None = None
    sprint_id: str | None = None
    assignee_id: str | None = None
    due_at: datetime | None = None
    status: str | None = None
    priority: int | None = None
    story_points: float | None = None
    remaining_work: float | None = None
    tags: list[str] | None = None
    acceptance: str | None = None
    start_at: datetime | None = None
    parent_id: str | None = None


class TaskCommentIn(BaseModel):
    body: str = Field(min_length=1)


class TaskCommentOut(BaseModel):
    id: str
    task_id: str
    author_id: str | None
    body: str
    created_at: datetime


class TaskAttachmentOut(BaseModel):
    id: str
    task_id: str
    name: str
    mime: str
    size: int
    uploaded_by_id: str | None
    created_at: datetime
    url: str


class TaskHistoryOut(BaseModel):
    id: str
    task_id: str
    actor_id: str | None
    field: str
    from_value: str
    to_value: str
    created_at: datetime


class ContactTaskIn(BaseModel):
    title: str = ""
    message: str = ""
    assignee_id: str | None = None
    due_at: datetime | None = None
    status: str | None = None
    source: str = "manual"
    source_message_id: str = ""
    conversation_excerpt: str = ""


class TaskOut(BaseModel):
    id: str
    title: str
    message: str
    lead_id: str | None
    lead_name: str = ""
    lead_tags: list[str] = Field(default_factory=list)
    sprint_id: str | None = None
    assignee_id: str | None
    created_by_id: str | None
    due_at: datetime | None
    status: str
    board_order: int = 0
    source: str = "manual"
    stage: str = ""
    source_message_id: str = ""
    # what the last reminder push decided, and how its job got on: reminders.push_reminder
    reminder_push: dict | None = None
    created_at: datetime
    updated_at: datetime | None = None
    priority: int = 2
    story_points: float | None = None
    remaining_work: float | None = None
    tags: list[str] = Field(default_factory=list)
    acceptance: str = ""
    start_at: datetime | None = None
    parent_id: str | None = None
    comment_count: int = 0
    attachment_count: int = 0
    child_count: int = 0


class TaskDetailOut(TaskOut):
    comments: list[TaskCommentOut] = Field(default_factory=list)
    attachments: list[TaskAttachmentOut] = Field(default_factory=list)
    history: list[TaskHistoryOut] = Field(default_factory=list)
    children: list[TaskOut] = Field(default_factory=list)
    parent_title: str = ""


class TaskBoardOrderItem(BaseModel):
    id: str
    status: str
    board_order: int


class TaskBoardReorderIn(BaseModel):
    updates: list[TaskBoardOrderItem]


class SprintIn(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    goal: str = ""
    starts_on: date | None = None
    ends_on: date | None = None


class SprintPatchIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    goal: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None


class SprintOut(BaseModel):
    id: str
    title: str
    goal: str
    starts_on: date | None
    ends_on: date | None
    created_at: datetime


class MessageIngestIn(BaseModel):
    account_id: str
    chat_name: str
    body: str
    direction: str = "inbound"
    phone: str = ""
    group_id: str = ""
    external_chat_id: str = ""
    # WhatsApp @lid when known (even if external_chat_id is PN)
    wa_lid: str = ""
    post_token: str = ""
    ad_title: str = ""
    chat_type: str = "pv"
    wa_message_id: str = ""
    external_message_id: str = ""
    sender_type: str = "customer"
    trace_id: str = ""
    media_type: str = ""
    media_url: str = ""
    suppress_auto_reply: bool = False
    # Edge installs replay rows they stored earlier. Without these the server stamps them
    # with sync time and cannot tell a resend from a new message.
    occurred_at: datetime | None = None
    client_msg_id: str = ""


class EdgeInstallRegisterIn(BaseModel):
    install_id: str = Field(default="", max_length=64)
    hostname: str = Field(default="", max_length=120)
    app_version: str = Field(default="", max_length=40)


class EdgeAccountSyncIn(BaseModel):
    account_id: str = Field(min_length=1, max_length=36)
    channel: str = Field(min_length=1, max_length=20)
    external_id: str = Field(default="", max_length=120)
    label: str = Field(default="", max_length=120)
    wa_jid: str = Field(default="", max_length=120)
    status: str = Field(default="", max_length=40)
    pairing_state: str = Field(default="", max_length=40)


class EdgeSyncIn(BaseModel):
    client_batch_id: str = Field(min_length=1, max_length=64)
    # history = backfill, never answers; live = a message that just arrived.
    mode: str = "live"
    items: list[MessageIngestIn] = Field(default_factory=list, max_length=200)


class EdgeHeartbeatIn(BaseModel):
    services: dict[str, str] = Field(default_factory=dict)
    backlog: int = 0
    app_version: str = Field(default="", max_length=40)
    last_error: str = Field(default="", max_length=300)


class MessageOut(BaseModel):
    id: str
    account_id: str
    lead_id: str
    direction: str
    sender_type: str
    body: str
    agent_id: str | None
    sender_name: str = ""  # operator name for agent msgs, "هوش مصنوعی" for AI
    created_at: datetime
    media_type: str = ""
    media_url: str = ""
    transcription: str = ""
    delivery_status: str = ""
    wa_message_id: str = ""
    # app | phone | channel — see Message.SOURCE_*
    source: str = ""


class MessageIngestOut(MessageOut):
    trace_id: str = ""
    auto_reply_status: str = ""  # queued | skipped | error
    auto_reply_reason: str = ""
    job_id: str = ""
    bot_paused: bool | None = None
    bot_command: str = ""  # stop | start | handoff | ""


class OutboundButtonIn(BaseModel):
    """One native-flow button on an outbound WhatsApp message."""
    type: str  # url | copy | reply
    label: str
    value: str = ""


class ProductOutboundIn(BaseModel):
    """A catalog product to send as a WhatsApp product card."""
    product_id: str
    name: str
    description: str = ""
    currency: str = ""
    # price × 1000, exactly as WhatsApp reports it
    price: int = 0
    image_url: str = ""
    url: str = ""


class PollOutboundIn(BaseModel):
    """A WhatsApp poll: one question, 2-12 options."""
    name: str
    options: list[str]
    selectable_count: int = 1


class LocationOutboundIn(BaseModel):
    """A map pin — or request=True to ask the customer to share theirs."""
    lat: float = 0.0
    lng: float = 0.0
    name: str = ""
    address: str = ""
    request: bool = False


class SendMessageIn(BaseModel):
    # empty = route it from the conversation; a wrong explicit line is dropped, not obeyed
    account_id: str = ""
    lead_id: str | None = None
    target_name: str
    body: str
    sender_type: str = "agent"
    media_type: str = ""  # image|video|audio|document|sticker
    media_url: str = ""  # data: URL (or http(s))
    media_name: str = ""
    buttons: list[OutboundButtonIn] | None = None
    product: ProductOutboundIn | None = None
    poll: PollOutboundIn | None = None
    location: LocationOutboundIn | None = None
    # ISO datetime or unix seconds — schedule the text via WhatsApp itself
    scheduled_at: str = ""


class OutboundJobOut(BaseModel):
    id: str
    account_id: str
    lead_id: str | None
    target_name: str
    body: str
    sender_type: str
    status: str
    target_jid: str = ""


class KnowledgeIn(BaseModel):
    title: str
    content: str
    # None on an update = keep the page's current owner; "" = shared with every number.
    persona_id: str | None = None


class KnowledgeWebIn(BaseModel):
    url: str


class KnowledgeSyncIn(BaseModel):
    sync_enabled: bool | None = None
    interval_hours: int | None = None


class SuggestIn(BaseModel):
    lead_id: str
    message: str


class SuggestOut(BaseModel):
    reply: str
    confidence: float
    sources: list[str]


class AiPolicyIn(BaseModel):
    auto_send_enabled: bool = False
    group_auto_send_enabled: bool = False
    # off = no group AI (default); keywords = reply only when a keyword matches
    group_reply_mode: str = "off"
    group_keywords: list[str] = Field(default_factory=list)
    min_confidence: float = 0.45
    allowed_stages: list[str] = Field(default_factory=lambda: list(AUTO_REPLY_STAGES))
    business_hours_only: bool = False
    hours_start: str = "09:00"
    hours_end: str = "18:00"
    agent_role: str = ""
    system_prompt: str = ""
    # Empty = payment guidance is never offered
    payment_guidance: str = ""
    # Empty string = use platform global fallback_message
    fallback_message: str = ""
    auto_apply_stage: bool = False
    pause_bot_on_escalate: bool = True


class OrgAiCredentialIn(BaseModel):
    mode: str | None = None
    api_key: str | None = Field(default=None, min_length=1, max_length=8192)
    gemini_api_key: str | None = Field(default=None, min_length=1, max_length=8192)
    clear_api_key: bool = False
    clear_gemini_api_key: bool = False
    reset_platform_defaults: bool = False
    provider: str | None = None
    base_url: str | None = Field(default=None, max_length=2000)
    model: str | None = Field(default=None, max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=64, le=8192)
    top_p: float | None = Field(default=None, ge=0, le=1)
    reasoning_effort: str | None = Field(default=None, pattern=r"^(|low|medium|high)$")
    gemini_model: str | None = Field(default=None, max_length=200)
    system_prompt: str | None = Field(default=None, max_length=12000)


class AiProviderTestIn(BaseModel):
    mode: str | None = None
    provider: str | None = None
    base_url: str | None = Field(default=None, max_length=2000)
    model: str | None = Field(default=None, max_length=200)
    api_key: str | None = Field(default=None, max_length=8192)
    gemini_api_key: str | None = Field(default=None, max_length=8192)
    gemini_model: str | None = Field(default=None, max_length=200)


class AiModelsIn(BaseModel):
    provider: str = "openai_compatible"
    base_url: str = Field(min_length=1, max_length=2000)
    api_key: str | None = Field(default=None, max_length=8192)


class AiUserPlaygroundIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    lead_id: str = ""
    lead_name: str = "مشتری تست"
    lead_stage: str = "جدید"
    temperature: float = Field(default=0.4, ge=0.0, le=1.5)
    system_prompt_override: str = Field(default="", max_length=12000)
    agent_role_override: str = Field(default="", max_length=2000)


class CampaignSegmentIn(BaseModel):
    tags: list[str] = Field(default_factory=list)
    stages: list[str] = Field(default_factory=list)
    min_score: float = 0
    include_groups: bool = False


class CampaignIn(BaseModel):
    name: str
    message_template: str = ""
    channel_account_id: str | None = None
    segment: CampaignSegmentIn = Field(default_factory=CampaignSegmentIn)


class CampaignOut(BaseModel):
    id: str
    name: str
    status: str
    segment: dict
    message_template: str
    channel_account_id: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    sends_total: int = 0
    sends_queued: int = 0
    sends_sent: int = 0
    sends_failed: int = 0
    sends_skipped: int = 0
    audience_count: int = 0


class PirProfileIn(BaseModel):
    niche: str = ""
    audience: str = ""
    tone: str = ""
    goals: list[str] = []
    offers: str = ""
    banned_phrases: str = ""
    wizard_completed: bool = False
    apply_prompts: bool = True


class PirProfileOut(BaseModel):
    niche: str = ""
    audience: str = ""
    tone: str = ""
    goals: list[str] = []
    offers: str = ""
    banned_phrases: str = ""
    wizard_completed: bool = False
    updated_at: datetime | None = None


class PirChatIn(BaseModel):
    message: str
    thread_id: str | None = None


class PirThreadOut(BaseModel):
    id: str
    title: str
    preview: str = ""
    updated_at: datetime | None = None
    message_count: int = 0


class PirChatMessageOut(BaseModel):
    id: str
    role: str
    body: str
    created_at: datetime
    thread_id: str = ""
    meta: dict = Field(default_factory=dict)


class PirChatOut(BaseModel):
    reply: str
    message: PirChatMessageOut
    thread_id: str = ""
    provider: str = ""
    model: str = ""
    onboarding: dict | None = None
    widget: dict | None = None


class PirOnboardingStartIn(BaseModel):
    force: bool = False


class PirOnboardingWidgetIn(BaseModel):
    thread_id: str = ""
    action: str = Field(min_length=2, max_length=40)
    value: str = ""


# ---- Divar ads (panel intent -> connector walk -> explicit publish) ----
class DivarAdCreateIn(BaseModel):
    account_id: str
    title: str = Field(min_length=3, max_length=200)
    description: str = ""
    category: str = ""
    price: int = 0
    city_id: int = 0
    district_id: int = 0
    latitude: float = 0.0
    longitude: float = 0.0
    # category attributes are per-category and arrive from the page, so they stay an open map
    attributes: dict = Field(default_factory=dict)
    photos: list[str] = Field(default_factory=list)
    other_places: list[str] = Field(default_factory=list)
    call_enabled: bool = True
    chat_enabled: bool = True
    call_method: str = "DIRECT_CALL"
    protected_payment: bool = False


class DivarAdUpdateIn(BaseModel):
    title: str | None = None
    description: str | None = None
    category: str | None = None
    price: int | None = None
    city_id: int | None = None
    district_id: int | None = None
    latitude: float | None = None
    longitude: float | None = None
    attributes: dict | None = None
    photos: list[str] | None = None
    other_places: list[str] | None = None
    contact: dict | None = None


class DivarAdPublishIn(BaseModel):
    # the number the operator was shown; a tariff that moved since the render fails instead of spending
    tariff_amount: int = 0
    confirm: bool = False


class DivarAdPayIn(BaseModel):
    """The money gate. Both echoes are checked against the row before a connector is allowed to charge."""

    # the price ids Divar quoted for this order — a new id means a different product, not a re-pay
    cost_ids: list[int] = Field(default_factory=list)
    tariff_amount: int = 0
    confirm: bool = False


class DivarAdOut(BaseModel):
    id: str
    account_id: str
    status: str
    title: str = ""
    description: str = ""
    category: str = ""
    price: int = 0
    city_id: int = 0
    district_id: int = 0
    latitude: float = 0.0
    longitude: float = 0.0
    attributes: dict = Field(default_factory=dict)
    photos: list = Field(default_factory=list)
    other_places: list = Field(default_factory=list)
    contact: dict = Field(default_factory=dict)
    page: int = 0
    step_label: str = ""
    blockers: list = Field(default_factory=list)
    tariff_amount: int = 0
    tariff_note: str = ""
    post_token: str = ""
    manage_token: str = ""
    ad_url: str = ""
    divar_state: str = ""
    state_checked_at: datetime | None = None
    paid_toman: int = 0
    paid_at: datetime | None = None
    # the wizard's own questions, so the operator can answer them in the panel and re-queue
    needs: list = Field(default_factory=list)
    # what the operator has to repeat back to be allowed to pay
    cost_ids: list = Field(default_factory=list)
    error: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None


class DivarAdClaimOut(BaseModel):
    """One ad handed to a connector: the operator's values plus whatever Divar already said."""

    id: str
    account_id: str
    action: str = "prepare"          # prepare = walk to the last page and stop, publish = fire it
    title: str = ""
    description: str = ""
    category: str = ""
    price: int = 0
    city_id: int = 0
    district_id: int = 0
    latitude: float = 0.0
    longitude: float = 0.0
    attributes: dict = Field(default_factory=dict)
    photos: list = Field(default_factory=list)
    other_places: list = Field(default_factory=list)
    contact: dict = Field(default_factory=dict)
    tokens: dict = Field(default_factory=dict)
    page: int = 0
    # the number a human repeated back when confirming; publish re-checks it against the stored page
    tariff_amount: int = 0
    # "" | refresh | archive — a settled row can still be asked for a re-read or a take-down
    intent: str = ""
    # what the row is right now, so a refresh report can answer "unchanged" instead of guessing
    status: str = ""
    # payment leg: the order /start minted and the price ids it was quoted against
    post_token: str = ""
    manage_token: str = ""
    order_id: str = ""
    cost_ids: list = Field(default_factory=list)


class DivarAdResultIn(BaseModel):
    status: str
    page: int = 0
    step_label: str = ""
    blockers: list = Field(default_factory=list)
    tariff_amount: int = 0
    tariff_note: str = ""
    tokens: dict | None = None
    photos: list | None = None
    post_token: str = ""
    manage_token: str = ""
    ad_url: str = ""
    divar_state: str = ""
    order_id: str = ""
    cost_ids: list | None = None
    paid_toman: int = 0
    # the wizard questions this page asked and the connector could not answer itself
    needs: list | None = None
    error: str = ""


class DivarAccountMetaIn(BaseModel):
    """What a connector learned about the account itself, next to the chat session it keeps alive."""

    wallet_toman: int | None = None
    pairing_state: str = ""
    status: str = ""
