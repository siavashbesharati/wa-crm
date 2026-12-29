from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Date,
    Enum,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.services.crm_taxonomy import AUTO_REPLY_STAGES


def uid() -> str:
    return str(uuid.uuid4())


def now() -> datetime:
    return datetime.utcnow()


class MemberRole(str, enum.Enum):
    owner = "owner"
    admin = "admin"
    agent = "agent"
    viewer = "viewer"


class ConnectorRole(str, enum.Enum):
    baileys = "baileys"
    divar = "divar"
    bale = "bale"


class ChannelType(str, enum.Enum):
    whatsapp = "whatsapp"
    divar = "divar"
    bale = "bale"


class TaskStatus(str, enum.Enum):
    open = "open"
    in_progress = "in_progress"
    done = "done"
    cancelled = "cancelled"


class MessageDirection(str, enum.Enum):
    inbound = "inbound"
    outbound = "outbound"


class SenderType(str, enum.Enum):
    customer = "customer"
    agent = "agent"
    ai = "ai"
    system = "system"


class OutboundStatus(str, enum.Enum):
    queued = "queued"
    claimed = "claimed"
    sent = "sent"
    failed = "failed"


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(200))
    plan: Mapped[str] = mapped_column(String(40), default="starter")
    status: Mapped[str] = mapped_column(String(40), default="active")  # active | suspended
    # profile → plan → payment → guides → done
    onboarding_step: Mapped[str] = mapped_column(String(40), default="done")
    industry: Mapped[str] = mapped_column(String(120), default="")
    city: Mapped[str] = mapped_column(String(120), default="")
    plan_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # When True, worker keeps CRM vector index fresh for آقای میوژن RAG
    crm_index_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    memberships = relationship("Membership", back_populates="organization")
    channel_accounts = relationship("ChannelAccount", back_populates="organization")
    payments = relationship("Payment", back_populates="organization")


class Payment(Base):
    """Gateway payment (mock or Zibal) for onboarding / renew / upgrade."""

    __tablename__ = "payments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    purpose: Mapped[str] = mapped_column(String(40), default="onboarding")  # software|membership|legacy
    plan: Mapped[str] = mapped_column(String(40), default="starter")  # product id
    product_type: Mapped[str] = mapped_column(String(20), default="")  # software|membership|legacy
    amount_irr: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str] = mapped_column(String(40), default="mock")  # mock|zibal
    track_id: Mapped[str] = mapped_column(String(80), default="", index=True)
    ref_number: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(40), default="pending")  # pending|paid|failed
    raw_request: Mapped[str] = mapped_column(Text, default="")
    raw_callback: Mapped[str] = mapped_column(Text, default="")
    raw_verify: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    organization = relationship("Organization", back_populates="payments")


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    phone: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120), default="")
    first_name: Mapped[str] = mapped_column(String(80), default="")
    last_name: Mapped[str] = mapped_column(String(80), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    birthdate: Mapped[date | None] = mapped_column(Date, nullable=True)
    job_title: Mapped[str] = mapped_column(String(120), default="")
    bio: Mapped[str] = mapped_column(Text, default="")
    avatar_mime: Mapped[str] = mapped_column(String(120), default="")
    avatar_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    avatar_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    # Affiliate/referral: every user has a shareable code; referred_by marks who invited them.
    referral_code: Mapped[str | None] = mapped_column(String(12), nullable=True)
    referred_by_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    memberships = relationship("Membership", back_populates="user")


class PlatformSetting(Base):
    """Key/value store for platform-wide (super-admin) settings."""

    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class BlogPost(Base):
    __tablename__ = "blog_posts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    title: Mapped[str] = mapped_column(String(240))
    slug: Mapped[str] = mapped_column(String(240), unique=True, index=True)
    excerpt: Mapped[str] = mapped_column(Text, default="")
    content: Mapped[str] = mapped_column(Text, default="")
    seo_title: Mapped[str] = mapped_column(String(240), default="")
    seo_description: Mapped[str] = mapped_column(String(320), default="")
    focus_keyword: Mapped[str] = mapped_column(String(120), default="")
    cover_image_url: Mapped[str] = mapped_column(Text, default="")
    cover_image_alt: Mapped[str] = mapped_column(String(240), default="")
    cover_image_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    cover_image_mime: Mapped[str] = mapped_column(String(120), default="")
    canonical_url: Mapped[str] = mapped_column(Text, default="")
    is_indexable: Mapped[bool] = mapped_column(Boolean, default=True)
    faq: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class BlogAuthorProfile(Base):
    __tablename__ = "blog_author_profiles"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), default="تیم بیدار")
    job_title: Mapped[str] = mapped_column(String(160), default="")
    bio: Mapped[str] = mapped_column(Text, default="")
    website: Mapped[str] = mapped_column(String(500), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    same_as: Mapped[list] = mapped_column(JSON, default=list)
    avatar_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    avatar_mime: Mapped[str] = mapped_column(String(120), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class PricingPlan(Base):
    """Editable subscription plans (super-admin managed)."""

    __tablename__ = "pricing_plans"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # slug: starter, growth, …
    label: Mapped[str] = mapped_column(String(120), default="")
    price_irr: Mapped[int] = mapped_column(Integer, default=0)
    price_label: Mapped[str] = mapped_column(String(200), default="")
    max_seats: Mapped[int] = mapped_column(Integer, default=1)
    max_channel_accounts: Mapped[int] = mapped_column(Integer, default=9999)
    product_type: Mapped[str] = mapped_column(String(20), default="legacy")  # software|membership|legacy
    duration_days: Mapped[int] = mapped_column(Integer, default=0)  # 0 = one-time / perpetual
    ai_monthly_quota: Mapped[int] = mapped_column(Integer, default=0)
    vpn_included: Mapped[bool] = mapped_column(Boolean, default=False)
    support_included: Mapped[bool] = mapped_column(Boolean, default=False)
    updates_included: Mapped[bool] = mapped_column(Boolean, default=False)
    courses_included: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_suggest: Mapped[bool] = mapped_column(Boolean, default=True)
    ai_auto_send: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_server_daily_limit: Mapped[int] = mapped_column(Integer, default=0)
    ai_byok_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    trial_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    trial_hours: Mapped[int] = mapped_column(Integer, default=24)
    trial_ai_quota: Mapped[int] = mapped_column(Integer, default=0)
    message_retention_days: Mapped[int] = mapped_column(Integer, default=30)
    features: Mapped[list] = mapped_column(JSON, default=list)  # marketing / allowed items
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class SmsTemplate(Base):
    """sms.ir verify templates managed in super-admin panel."""

    __tablename__ = "sms_templates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(120), default="")
    template_id: Mapped[int] = mapped_column(Integer, default=0)  # sms.ir TemplateId
    # [{"name":"Code","source":"otp"}, {"name":"Brand","source":"static","value":"..."}]
    parameters: Mapped[list] = mapped_column(JSON, default=list)
    purpose: Mapped[str] = mapped_column(String(40), default="otp")  # otp | custom
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)  # default OTP template
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("org_id", "user_id", name="uq_membership"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[MemberRole] = mapped_column(Enum(MemberRole), default=MemberRole.agent)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    organization = relationship("Organization", back_populates="memberships")
    user = relationship("User", back_populates="memberships")


class OtpChallenge(Base):
    __tablename__ = "otp_challenges"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    phone: Mapped[str] = mapped_column(String(32), index=True)
    code: Mapped[str] = mapped_column(String(12))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    consumed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    ip: Mapped[str] = mapped_column(String(45), default="", index=True)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class RouterToken(Base):
    """Desktop client session issued after phone OTP by the hosted router."""

    __tablename__ = "router_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    phone: Mapped[str] = mapped_column(String(32), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    usage_day: Mapped[str] = mapped_column(String(10), default="")
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Licence(Base):
    """One row of the desktop allowlist: a phone number the operator allowed to use Bidar.

    There is no key and nothing to type into the exe. What makes a number valid is the existence
    of an active row here (app/services/entitlements.py), so granting a customer is one row in
    /super and revoking one is a status change the running app sees on its next recheck.
    """

    __tablename__ = "licences"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    holder: Mapped[str] = mapped_column(String(120), default="")
    plan: Mapped[str] = mapped_column(String(40), default="software_lifetime")
    org_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    payment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    purchased_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | revoked
    # None = perpetual, so a one-time sale needs no renewal at all
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The grant itself. Empty means a row that entitles nobody.
    phone: Mapped[str] = mapped_column(String(32), default="", index=True)
    # Which install last reported itself here, so a lost or replaced laptop is visible.
    install_id: Mapped[str] = mapped_column(String(64), default="")
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CustomerMembership(Base):
    """Optional monthly membership independent from the lifetime software licence."""

    __tablename__ = "customer_memberships"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    phone: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    holder: Mapped[str] = mapped_column(String(120), default="")
    org_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active|expired|cancelled
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class MembershipPeriod(Base):
    """One 30-day quota/entitlement period. Renewals append rows; quota reset is per period."""

    __tablename__ = "membership_periods"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    membership_id: Mapped[str] = mapped_column(
        ForeignKey("customer_memberships.id"), index=True
    )
    phone: Mapped[str] = mapped_column(String(32), default="", index=True)
    period_start: Mapped[datetime] = mapped_column(DateTime, index=True)
    period_end: Mapped[datetime] = mapped_column(DateTime, index=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # scheduled|active|completed|cancelled
    payment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class CustomerTrial(Base):
    """One-time 24-hour monthly-service trial; server UTC window, never a licence or paid period."""

    __tablename__ = "customer_trials"
    __table_args__ = (
        UniqueConstraint("phone", name="uq_customer_trial_phone"),
        UniqueConstraint("user_id", name="uq_customer_trial_user"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    phone: Mapped[str] = mapped_column(String(32), default="", index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active|expired|converted
    started_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    quota_limit: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(40), default="web")
    start_ip: Mapped[str] = mapped_column(String(64), default="")
    expired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    converted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    converted_membership_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    converted_period_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ChannelAccount(Base):
    __tablename__ = "channel_accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    channel: Mapped[ChannelType] = mapped_column(
        Enum(ChannelType), default=ChannelType.whatsapp, index=True
    )
    label: Mapped[str] = mapped_column(String(120), default="")
    # WA phone or Divar session label / external id
    external_id: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(40), default="disconnected")
    # baileys = WA server; divar_api = Divar HTTP client; bale_api = Bale WS client
    connector_type: Mapped[str] = mapped_column(String(40), default="baileys")
    # disconnected | qr_pending | otp_pending | connected | reconnecting | auth_required
    pairing_state: Mapped[str] = mapped_column(String(40), default="disconnected")
    wa_jid: Mapped[str] = mapped_column(String(120), default="")
    # Short-lived QR payload (data URL / base64) for panel pairing
    qr_payload: Mapped[str] = mapped_column(Text, default="")
    # Last connector-reported pairing refusal (e.g. "rate_limited")
    pair_error: Mapped[str] = mapped_column(String(120), default="")
    # server = our connector holds the channel session; edge = the customer's machine does.
    hosting: Mapped[str] = mapped_column(String(12), default="server")
    # Which desktop install owns an edge line, so its jobs never go to another machine.
    install_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    # The same line's id inside that machine's own database. A migrated number keeps this row —
    # its leads, messages and jobs point at it — while the laptop goes on using its local uuid.
    edge_client_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    # Divar's bazaar_pay balance, read from the wallet page (the number is prose there, never an int), and
    # when it was read. None/0 must not be conflated: an empty wallet and a failed read are different news.
    wallet_toman: Mapped[int] = mapped_column(BigInteger, default=0)
    wallet_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Which sub-business voice answers on this line. '' = the organization's own voice.
    persona_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    organization = relationship("Organization", back_populates="channel_accounts")

    @property
    def phone(self) -> str:
        """Backward-compatible alias used by WA clients. """
        return self.external_id if self.channel == ChannelType.whatsapp else ""


# Backward-compatible alias
WhatsAppAccount = ChannelAccount


class WaAuthState(Base):
    """Encrypted Baileys auth state per channel account."""

    __tablename__ = "wa_auth_states"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("channel_accounts.id"), unique=True, index=True
    )
    creds_enc: Mapped[str] = mapped_column(Text, default="")
    keys_enc: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class DivarAuthState(Base):
    """Encrypted Divar cookie session + OTP pending + sync cursors."""

    __tablename__ = "divar_auth_states"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("channel_accounts.id"), unique=True, index=True
    )
    cookies_enc: Mapped[str] = mapped_column(Text, default="")
    pending_enc: Mapped[str] = mapped_column(Text, default="")
    cursors_json: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class BaleAuthState(Base):
    """Encrypted Bale access token + OTP pending + sync cursors."""

    __tablename__ = "bale_auth_states"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("channel_accounts.id"), unique=True, index=True
    )
    token_enc: Mapped[str] = mapped_column(Text, default="")
    pending_enc: Mapped[str] = mapped_column(Text, default="")
    cursors_json: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ConnectorSession(Base):
    __tablename__ = "connector_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("channel_accounts.id"), index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    device_id: Mapped[str] = mapped_column(String(80), index=True)
    role: Mapped[ConnectorRole] = mapped_column(Enum(ConnectorRole), default=ConnectorRole.baileys)
    status: Mapped[str] = mapped_column(String(40), default="online")
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(32), default="", index=True)
    # Standard contact profile — empty on leads that arrive from chat channels
    first_name: Mapped[str] = mapped_column(String(80), default="")
    last_name: Mapped[str] = mapped_column(String(80), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    birthdate: Mapped[date | None] = mapped_column(Date, nullable=True)
    avatar_mime: Mapped[str] = mapped_column(String(120), default="")
    avatar_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    avatar_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # General location — no industry-specific request data on leads
    city: Mapped[str] = mapped_column(String(80), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    group_id: Mapped[str] = mapped_column(String(80), default="", index=True)
    external_chat_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    # WhatsApp Linked ID (…@lid) — kept even when external_chat_id is upgraded to PN
    wa_lid: Mapped[str] = mapped_column(String(120), default="", index=True)
    post_token: Mapped[str] = mapped_column(String(120), default="")
    source_channel: Mapped[str] = mapped_column(String(40), default="")
    chat_type: Mapped[str] = mapped_column(String(20), default="pv")
    stage: Mapped[str] = mapped_column(String(40), default="جدید", index=True)
    board_order: Mapped[int] = mapped_column(Integer, default=0, index=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    lead_score: Mapped[float] = mapped_column(Float, default=0.0)
    # {sentiment, suggested_stage, last_enriched_at, last_message_id, confidence, escalation}
    ai_meta: Mapped[dict] = mapped_column(JSON, default=dict)
    assignee_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    bot_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class LeadAccountLink(Base):
    __tablename__ = "lead_account_links"
    __table_args__ = (
        UniqueConstraint("org_id", "account_id", "chat_name", name="uq_lead_account_chat"),
        UniqueConstraint("org_id", "account_id", "external_chat_id", name="uq_lead_account_ext"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("channel_accounts.id"), index=True)
    chat_name: Mapped[str] = mapped_column(String(200), default="")
    external_chat_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)


class WaLabel(Base):
    """WhatsApp Business labels synced one-way (device → Bidar). Lead.tags carry the
    name directly; this table only mirrors the label definitions for resolution."""
    __tablename__ = "wa_labels"
    __table_args__ = (
        UniqueConstraint("account_id", "wa_label_id", name="uq_wa_label_per_account"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    account_id: Mapped[str] = mapped_column(ForeignKey("channel_accounts.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    wa_label_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200), default="")
    color: Mapped[str] = mapped_column(String(20), default="")
    predefined_id: Mapped[str] = mapped_column(String(64), default="")
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Message(Base):
    __tablename__ = "messages"

    # Which side put this row here. Outbound rows are the ones worth telling apart:
    # "app" was queued by Bidar (and has an OutboundJob), "phone" was only reflected
    # from the linked WhatsApp device, and "channel" came in from the counterpart.
    SOURCE_APP = "app"
    SOURCE_PHONE = "phone"
    SOURCE_CHANNEL = "channel"
    # Mirrored up from a connector that runs on the customer's own machine.
    SOURCE_EDGE = "edge"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("channel_accounts.id"), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), index=True)
    direction: Mapped[MessageDirection] = mapped_column(Enum(MessageDirection))
    sender_type: Mapped[SenderType] = mapped_column(Enum(SenderType), default=SenderType.customer)
    body: Mapped[str] = mapped_column(Text, default="")
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # Stores WA message id or Divar/external message id
    wa_message_id: Mapped[str] = mapped_column(String(120), default="")
    media_type: Mapped[str] = mapped_column(String(40), default="")  # text|image|audio|document|video
    media_url: Mapped[str] = mapped_column(Text, default="")
    # Spoken words of a voice note, kept apart from `body` so an empty transcript still
    # means "not transcribed yet" instead of "the customer said nothing".
    transcription: Mapped[str] = mapped_column(Text, default="")
    # pending | sent | delivered | read | played (WhatsApp ack ladder)
    delivery_status: Mapped[str] = mapped_column(String(20), default="")
    source: Mapped[str] = mapped_column(String(20), default="", index=True)
    # Set by edge installs so a retried push cannot store (and answer) the same message twice.
    client_msg_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class EdgeInstall(Base):
    """A customer machine whose channel connectors run locally and sync up to us.

    The token is shown once at registration and stored hashed. Revoking the row cuts the
    install off from us, while the laptop carries on answering its own customers locally.
    """

    __tablename__ = "edge_installs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    phone: Mapped[str] = mapped_column(String(32), default="", index=True)
    install_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # active | rotated | revoked
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    hostname: Mapped[str] = mapped_column(String(120), default="")
    app_version: Mapped[str] = mapped_column(String(40), default="")
    # {api, worker, wa, bale, divar} -> online|degraded, straight from the desktop supervisor
    services_json: Mapped[str] = mapped_column(Text, default="")
    backlog: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class EdgePushItem(Base):
    """What this machine has already shown the server, one row per local message.

    Only the laptop writes it: a row is confirmed, retried with its count up, or finally given up.
    A retry carries its spent tries in the batch id, because the hosted whole-batch dedup would
    otherwise hand the refusal back for the rest of time. It stays empty in a hosted database.
    """

    __tablename__ = "edge_push_items"

    message_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # confirmed | pending | givenup
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class EdgeRelay(Base):
    """A reply the hosted server asked this machine to deliver, and the local send it became.

    The pair is what keeps one answer from becoming two: the local bubble carries
    "relay:<hosted job id>" as its client_msg_id, so the uplink never mirrors it back up.
    """

    __tablename__ = "edge_relays"

    hosted_job_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    local_job_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    local_message_id: Mapped[str] = mapped_column(String(36), default="")
    # queued | reported | expired | gone
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    error: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    reported_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class EdgeSyncBatch(Base):
    """Whole-batch idempotency: a laptop that retries a push must not cause a second reply."""

    __tablename__ = "edge_sync_batches"
    __table_args__ = (UniqueConstraint("org_id", "client_batch_id", name="uq_edge_batch"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    install_id: Mapped[str] = mapped_column(String(36), index=True)
    client_batch_id: Mapped[str] = mapped_column(String(64))
    items: Mapped[int] = mapped_column(Integer, default=0)
    result_json: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class SttEvent(Base):
    """One voice-note transcription attempt: what it cost, how long it took, what failed."""

    __tablename__ = "stt_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(String(36), index=True)
    lead_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    message_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    model: Mapped[str] = mapped_column(String(80), default="", index=True)
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    bytes_in: Mapped[int] = mapped_column(Integer, default=0)
    cost_toman: Mapped[float] = mapped_column(Float, default=0.0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    success: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class ProviderUsageRow(Base):
    """Synced from the AI provider's own usage log — tokens and Toman as the vendor billed them."""

    __tablename__ = "provider_usage_rows"

    request_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    provider: Mapped[str] = mapped_column(String(60), default="")
    model: Mapped[str] = mapped_column(String(200), default="", index=True)
    endpoint: Mapped[str] = mapped_column(String(80), default="", index=True)
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    cost_toman: Mapped[float] = mapped_column(Float, default=0.0)
    called_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Sprint(Base):
    __tablename__ = "sprints"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    title: Mapped[str] = mapped_column(String(160))
    goal: Mapped[str] = mapped_column(Text, default="")
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id"), nullable=True)
    sprint_id: Mapped[str | None] = mapped_column(ForeignKey("sprints.id"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    assignee_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Set when the scheduler has already surfaced this due time, so a tick cannot fire it twice.
    notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[TaskStatus] = mapped_column(Enum(TaskStatus), default=TaskStatus.open)
    board_order: Mapped[int] = mapped_column(Integer, default=0, index=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | ai | system
    stage: Mapped[str] = mapped_column(String(20), default="", index=True)
    source_message_id: Mapped[str] = mapped_column(String(120), default="")
    # What push_reminder decided the last time this due time fired:
    # {"state": queued|skipped|disabled, "reason": …, "job_id": …, "at": iso}
    reminder_push: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Work item fields (Azure DevOps style)
    priority: Mapped[int] = mapped_column(Integer, default=2)  # 1 critical .. 4 low
    story_points: Mapped[float | None] = mapped_column(Float, nullable=True)
    remaining_work: Mapped[float | None] = mapped_column(Float, nullable=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    acceptance: Mapped[str] = mapped_column(Text, default="")
    start_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("tasks.id"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class TaskComment(Base):
    __tablename__ = "task_comments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    author_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class TaskAttachment(Base):
    __tablename__ = "task_attachments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    uploaded_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    mime: Mapped[str] = mapped_column(String(120), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    path: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class TaskHistory(Base):
    __tablename__ = "task_history"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    field: Mapped[str] = mapped_column(String(40), default="")
    from_value: Mapped[str] = mapped_column(Text, default="")
    to_value: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class OutboundJob(Base):
    __tablename__ = "outbound_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("channel_accounts.id"), index=True)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id"), nullable=True)
    target_name: Mapped[str] = mapped_column(String(200), default="")
    # Primary WhatsApp JID for Baileys send (e.g. 972…@s.whatsapp.net or …@g.us)
    target_jid: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    # Media outbound (data: URL from the composer, or an http(s) URL)
    media_type: Mapped[str] = mapped_column(String(40), default="")
    media_url: Mapped[str] = mapped_column(Text, default="")
    media_name: Mapped[str] = mapped_column(String(200), default="")
    # JSON array of {type: url|copy|reply, label, value} for interactive sends
    buttons_json: Mapped[str] = mapped_column(Text, default="")
    # JSON product card {product_id, name, description, currency, price, image_url, url}
    product_json: Mapped[str] = mapped_column(Text, default="")
    # JSON poll {name, options: [...], selectable_count}
    poll_json: Mapped[str] = mapped_column(Text, default="")
    # JSON location {lat, lng, name, address, request}
    location_json: Mapped[str] = mapped_column(Text, default="")
    # Unix seconds — WhatsApp posts the text itself at that time
    scheduled_at: Mapped[int] = mapped_column(BigInteger, default=0)
    sender_type: Mapped[SenderType] = mapped_column(Enum(SenderType), default=SenderType.agent)
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[OutboundStatus] = mapped_column(Enum(OutboundStatus), default=OutboundStatus.queued)
    claimed_by_session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class KnowledgeDoc(Base):
    __tablename__ = "knowledge_docs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    source: Mapped[str] = mapped_column(String(200), default="upload")
    # '' = shared with every number of the organization; an id = only that persona may quote it.
    persona_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    # CASCADE so a deleted doc can never leave retrievable text behind
    doc_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_docs.id", ondelete="CASCADE"), index=True
    )
    content: Mapped[str] = mapped_column(Text, default="")
    embedding: Mapped[list] = mapped_column(JSON, default=list)
    # Provenance: a 1536-d OpenAI vector and a 384-d local-hash vector must never be
    # ranked against each other, and re-embedding unchanged text is wasted money.
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    dim: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class KnowledgeWebJob(Base):
    """Queue row for importing an external source into the KB (web URL or Excel)."""

    __tablename__ = "knowledge_web_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    # web | excel
    kind: Mapped[str] = mapped_column(String(20), default="web")
    url: Mapped[str] = mapped_column(String(800), default="")
    filename: Mapped[str] = mapped_column(String(200), default="")
    # Excel bytes ride in the row so the worker needs no shared filesystem volume
    file_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # Auto re-fetch for web sources; the worker re-queues the job when the interval elapses.
    sync_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_hours: Mapped[int] = mapped_column(Integer, default=24)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    doc_id: Mapped[str] = mapped_column(String(36), default="")
    chars: Mapped[int] = mapped_column(Integer, default=0)
    chunks: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CrmIndexChunk(Base):
    """Derived CRM text chunks for semantic search (leads / conversations / tasks).

    Embeddings stored as JSON for SQLite+Postgres portability. On Postgres with
    pgvector enabled, an optional HNSW index may be built on a casted vector.
    Unique per (org_id, entity_type, entity_id) for upsert freshness.
    """

    __tablename__ = "crm_index_chunks"
    __table_args__ = (
        UniqueConstraint("org_id", "entity_type", "entity_id", name="uq_crm_index_entity"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    # lead | conversation | task | team_snapshot
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    entity_id: Mapped[str] = mapped_column(String(80), index=True)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id"), nullable=True, index=True)
    content: Mapped[str] = mapped_column(Text, default="")
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    embedding: Mapped[list] = mapped_column(JSON, default=list)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class AiPolicy(Base):
    __tablename__ = "ai_policies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), unique=True)
    auto_send_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Legacy boolean — kept in sync with group_reply_mode for older clients
    group_auto_send_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # off | keywords  (default off = save group messages, never AI-reply)
    group_reply_mode: Mapped[str] = mapped_column(String(32), default="off")
    group_keywords: Mapped[list] = mapped_column(JSON, default=list)
    min_confidence: Mapped[float] = mapped_column(Float, default=0.45)
    allowed_stages: Mapped[list] = mapped_column(
        JSON, default=lambda: list(AUTO_REPLY_STAGES)
    )
    business_hours_only: Mapped[bool] = mapped_column(Boolean, default=False)
    hours_start: Mapped[str] = mapped_column(String(8), default="09:00")
    hours_end: Mapped[str] = mapped_column(String(8), default="18:00")
    agent_role: Mapped[str] = mapped_column(String(200), default="")
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    # Empty = the payment guidance is never offered.
    payment_guidance: Mapped[str] = mapped_column(Text, default="")
    # Empty = inherit platform ai_defaults.fallback_message
    fallback_message: Mapped[str] = mapped_column(Text, default="")
    # server = platform-controlled LLM; byok = organization-owned provider credentials.
    provider_mode: Mapped[str] = mapped_column(String(20), default="")
    # Encrypted per-organization LLM API key; used only in BYOK mode.
    llm_api_key_enc: Mapped[str] = mapped_column(Text, default="")
    llm_gemini_api_key_enc: Mapped[str] = mapped_column(Text, default="")
    llm_settings: Mapped[dict] = mapped_column(JSON, default=dict)
    auto_apply_stage: Mapped[bool] = mapped_column(Boolean, default=False)
    pause_bot_on_escalate: Mapped[bool] = mapped_column(Boolean, default=True)


class AiPersona(Base):
    """A workspace: one sub-business inside the organization, shown to the customer as «فضای کاری».

    ai_policies stays org-unique and keeps every autonomy gate, so what differs between two numbers
    of one organization lives here: the instructions it answers with, which pages it may quote
    (through knowledge_docs.persona_id), and how cautiously it may send on its own.
    """

    __tablename__ = "ai_personas"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    # Empty = inherit the organization's role text, and scope the knowledge only.
    agent_role: Mapped[str] = mapped_column(Text, default="")
    # '' and -1 mean "like the organization", never "no" — an untouched workspace must behave
    # exactly as it did before these columns existed. Only effective_policy reads them.
    auto_send_mode: Mapped[str] = mapped_column(String(8), default="")
    business_hours_mode: Mapped[str] = mapped_column(String(8), default="")
    hours_start: Mapped[str] = mapped_column(String(8), default="")
    hours_end: Mapped[str] = mapped_column(String(8), default="")
    min_confidence_override: Mapped[float] = mapped_column(Float, default=-1.0)
    allowed_stages_json: Mapped[str] = mapped_column(Text, default="")
    fallback_message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class AiUsageEvent(Base):
    """Separates platform-billed Server AI usage from customer-billed BYOK usage."""

    __tablename__ = "ai_usage_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    phone: Mapped[str] = mapped_column(String(32), default="", index=True)
    membership_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    trial_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    mode: Mapped[str] = mapped_column(String(20), default="server", index=True)
    billing_scope: Mapped[str] = mapped_column(String(20), default="platform", index=True)
    source: Mapped[str] = mapped_column(String(60), default="", index=True)
    provider: Mapped[str] = mapped_column(String(60), default="")
    model: Mapped[str] = mapped_column(String(200), default="")
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class OrgCoachProfile(Base):
    """Per-org «ایجنت هوش مصنوعی» business profile from the onboarding wizard."""

    __tablename__ = "org_coach_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), unique=True, index=True)
    niche: Mapped[str] = mapped_column(String(120), default="")
    audience: Mapped[str] = mapped_column(Text, default="")
    tone: Mapped[str] = mapped_column(String(40), default="")
    goals: Mapped[list] = mapped_column(JSON, default=list)
    offers: Mapped[str] = mapped_column(Text, default="")
    banned_phrases: Mapped[str] = mapped_column(Text, default="")
    wizard_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    onboarding_state: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class CoachMessage(Base):
    """Internal coach chat thread (team ↔ ایجنت هوش مصنوعی), never sent to WhatsApp."""

    __tablename__ = "coach_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    thread_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    role: Mapped[str] = mapped_column(String(20), default="user")  # user | assistant
    body: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    # Null for platform-level actions (licence, /super login, global AI defaults) —
    # those belong to no business. main._ensure_db_columns drops the old NOT NULL.
    org_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id"), nullable=True, index=True
    )
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class SupportTicket(Base):
    """Business ↔ platform support ticket."""

    __tablename__ = "support_tickets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    subject: Mapped[str] = mapped_column(String(240), default="")
    category: Mapped[str] = mapped_column(String(60), default="general")  # general|billing|technical|ai
    status: Mapped[str] = mapped_column(String(40), default="open", index=True)  # open|in_progress|resolved|closed
    priority: Mapped[str] = mapped_column(String(20), default="normal")  # low|normal|high
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    messages = relationship(
        "SupportMessage",
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="SupportMessage.created_at",
    )


class SupportMessage(Base):
    __tablename__ = "support_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    ticket_id: Mapped[str] = mapped_column(ForeignKey("support_tickets.id"), index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    sender_side: Mapped[str] = mapped_column(String(20), default="business")  # business|platform
    body: Mapped[str] = mapped_column(Text, default="")
    attachment_name: Mapped[str] = mapped_column(String(255), default="")
    attachment_mime: Mapped[str] = mapped_column(String(120), default="")
    attachment_size: Mapped[int] = mapped_column(Integer, default=0)
    attachment_path: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    ticket = relationship("SupportTicket", back_populates="messages")


class AiEvent(Base):
    """Thin event log for AI CRM activity (enrich / suggest / skip / escalate)."""

    __tablename__ = "ai_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class Campaign(Base):
    """One-shot segment nurture blast via existing outbound pipeline."""

    __tablename__ = "campaigns"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # {tags: [], stages: [], min_score: 0, include_groups: false}
    segment_json: Mapped[dict] = mapped_column(JSON, default=dict)
    message_template: Mapped[str] = mapped_column(Text, default="")
    channel_account_id: Mapped[str | None] = mapped_column(
        ForeignKey("channel_accounts.id"), nullable=True
    )
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CampaignSend(Base):
    __tablename__ = "campaign_sends"
    __table_args__ = (
        UniqueConstraint("campaign_id", "lead_id", name="uq_campaign_lead"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id"), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    job_id: Mapped[str] = mapped_column(String(36), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ExceptionLog(Base):
    """Recent API exceptions for super-admin triage (clearable)."""

    __tablename__ = "exception_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    method: Mapped[str] = mapped_column(String(12), default="")
    path: Mapped[str] = mapped_column(String(500), default="", index=True)
    status_code: Mapped[int] = mapped_column(Integer, default=500)
    exception_type: Mapped[str] = mapped_column(String(120), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    traceback: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class AffiliateProfile(Base):
    """Per-affiliate commercial terms; every signup is implicitly an affiliate."""

    __tablename__ = "affiliate_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    # None → platform-wide default percent applies.
    commission_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    payout_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ReferralCommission(Base):
    """One row per paid payment of a referred customer — unique payment_id keeps it idempotent."""

    __tablename__ = "referral_commissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    payment_id: Mapped[str] = mapped_column(ForeignKey("payments.id"), unique=True, index=True)
    affiliate_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    referred_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    payment_amount_irr: Mapped[int] = mapped_column(Integer, default=0)
    percent: Mapped[float] = mapped_column(Float, default=0)
    commission_irr: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending|paid|cancelled
    payout_id: Mapped[str | None] = mapped_column(ForeignKey("affiliate_payouts.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class AffiliatePayout(Base):
    """Manual super-admin record of money actually transferred to an affiliate."""

    __tablename__ = "affiliate_payouts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    affiliate_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    amount_irr: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    paid_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))


class DivarAdStatus(str, enum.Enum):
    """Divar's own sequence, not ours: submitting an ad is free and pays nothing.

    The wizard's last page answers with a post token and an order, and the ad waits in «منتظر پرداخت»
    until `paymentcore/direct-pay` takes wallet money. `awaiting_confirm` therefore means "a submit is
    safe to fire", `awaiting_payment` means "here is the real price, say yes again" — collapsing the two
    is what let a row read `published` while Divar still held the ad unpaid.
    """

    queued = "queued"                  # the panel wrote it, no connector has touched it
    preparing = "preparing"            # a connector is rendering the wizard pages
    needs_input = "needs_input"        # the wizard asked for a category field the panel can still supply
    awaiting_confirm = "awaiting_confirm"  # last page rendered, nothing submitted, nothing charged
    publishing = "publishing"          # the final submit is on its way
    awaiting_payment = "awaiting_payment"  # submitted: Divar holds the ad behind an unpaid order
    paying = "paying"                  # a connector is running the payment chain for it
    published = "published"
    archived = "archived"              # taken down on Divar's side (expiry, deletion, our own request)
    failed = "failed"
    cancelled = "cancelled"


class DivarAd(Base):
    """An ad the panel asked to place on Divar, and everything the connector learned on the way.

    Values the panel owns live in their own columns; anything Divar handed back (page numbers, carries,
    tokens, tariff) goes in JSON/text so a schema change on Divar's side cannot break our writes.
    `tokens_json` holds session-scoped state and must never be served to a browser.
    """

    __tablename__ = "divar_ads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("channel_accounts.id"), index=True)
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # -- what the operator typed --
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(80), default="")       # leaf slug, e.g. furniture
    price: Mapped[int] = mapped_column(BigInteger, default=0)           # in toman, 0 = «توافقی»
    city_id: Mapped[int] = mapped_column(Integer, default=0)
    district_id: Mapped[int] = mapped_column(Integer, default=0)        # Divar needs it with the point
    latitude: Mapped[float] = mapped_column(Float, default=0.0)
    longitude: Mapped[float] = mapped_column(Float, default=0.0)
    # {attribute_key: value} for the category's own selects; the keys differ per category, which is
    # why the panel renders them from the page it fetched rather than from a list we keep here.
    attributes_json: Mapped[str] = mapped_column(Text, default="")
    # [{path, photo_url}] — `path` is Divar's upload token, photo_url is only for previewing
    photos_json: Mapped[str] = mapped_column(Text, default="")
    # extra cities to publish in (step 3); each one costs money and voids the free quota
    other_places_json: Mapped[str] = mapped_column(Text, default="")
    # {call_enabled, chat_enabled, call_method, protected_payment}
    contact_json: Mapped[str] = mapped_column(Text, default="")
    # -- what Divar said --
    page: Mapped[int] = mapped_column(Integer, default=0)
    step_label: Mapped[str] = mapped_column(String(120), default="")   # «صفحهٔ ۳ از ۳: اطلاعات تماس»
    blockers_json: Mapped[str] = mapped_column(Text, default="")       # our local validator verdict
    tariff_amount: Mapped[int] = mapped_column(BigInteger, default=0)  # toman shown on the last page
    tariff_note: Mapped[str] = mapped_column(String(300), default="")
    # {form_id, draft_id, carry, carry_signature, field_errors:{…}} — never expose outside the connector
    tokens_json: Mapped[str] = mapped_column(Text, default="")
    post_token: Mapped[str] = mapped_column(String(40), default="")
    manage_token: Mapped[str] = mapped_column(String(40), default="")
    # -- what happened after the submit --
    # `promotion/post/<token>/start` answers an order_id; direct-pay settles that one and only that one.
    # Kept because calling /start again mints a second order instead of paying the first.
    order_id: Mapped[str] = mapped_column(String(80), default="")
    cost_ids_json: Mapped[str] = mapped_column(Text, default="")   # the price ids echoed back on /start
    paid_toman: Mapped[int] = mapped_column(BigInteger, default=0)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ad_url: Mapped[str] = mapped_column(String(200), default="")   # https://divar.ir/v/<post_token>
    # Divar's own words for the ad («منتظر پرداخت», «منتشر شده», «منقضی شده»), re-read on demand: an ad
    # expires or gets removed on their side and a row that still says published is a lie we serve.
    divar_state: Mapped[str] = mapped_column(String(60), default="")
    state_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # A category's own fields (تخصص‌ها, سابقهٔ کار …) only exist inside the wizard, so when a page asks for
    # one we cannot answer we report the question: [{key, title, ftype, wtype, required, options, allowed,
    # message}] and the panel renders it. This is the only way 100 categories work without 100 code paths.
    needs_json: Mapped[str] = mapped_column(Text, default="")
    # -- what Divar said (payment) --
    # One-shot request for a row that is otherwise settled: "" | refresh | archive. Carried on the job
    # rather than in `status`, because asking for a re-read must not make a published row claimable again.
    intent: Mapped[str] = mapped_column(String(20), default="")
    intent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # -- queue mechanics, same shape as OutboundJob so the connector reuses its claim loop --
    status: Mapped[DivarAdStatus] = mapped_column(Enum(DivarAdStatus), default=DivarAdStatus.queued)
    claimed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
