from __future__ import annotations

import logging
import re
import time
import traceback
from datetime import datetime, timezone

from app.services.stdio_utf8 import configure_stdio

configure_stdio()

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.database import Base, engine
from app.routers import (
    admin,
    affiliate,
    affiliate_admin,
    ai,
    auth,
    avatars,
    campaigns,
    channels,
    dashboard,
    desktop,
    divar,
    edge,
    divar_ads,
    divar_connector,
    divar_pair,
    leads,
    messages,
    orgs,
    payments,
    sprints,
    support,
    tasks,
    trial,
    wa_connector,
    wa_pair,
    whatsapp,
    bale_connector,
    bale_pair,
    blog,
    router as router_gateway,
)
from app.services.sse_hub import sse_hub

settings = get_settings()
log_level = getattr(logging, settings.log_level.strip().upper(), None)
if not isinstance(log_level, int):
    raise ValueError(f"Invalid LOG_LEVEL: {settings.log_level}")
logging.basicConfig(
    level=log_level,
    format="%(asctime)s %(levelname)s %(message)s",
    force=True,
)
logger = logging.getLogger("api.request")


def _redact_traceback(value: str) -> str:
    text = re.sub(r"(?i)(https?://[^\s?#]+)\?[^\s#]*", r"\1?[REDACTED]", value)
    text = re.sub(r"(?i)(bearer\s+)[^\s,;]+", r"\1[REDACTED]", text)
    return re.sub(
        r"""(?i)(["']?(?:x-api-key|api[_-]?key|access[_-]?token|refresh[_-]?token)["']?\s*[:=]\s*["']?)[^,\s"'&}]+""",
        r"\1[REDACTED]",
        text,
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        sse_hub.bind_loop()
    except RuntimeError:
        pass
    from app.services import embedding_keeper, entitlement_keeper, reminder_loop

    reminder_loop.start()
    embedding_keeper.start()
    # No-op on the hosted edition: it decides entitlements, it does not poll them.
    entitlement_keeper.start()
    try:
        yield
    finally:
        reminder_loop.stop()
        embedding_keeper.stop()
        entitlement_keeper.stop()


app = FastAPI(
    title="bidar API",
    version="1.2.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def log_request_lifecycle(request: Request, call_next):
    started_at = datetime.now(timezone.utc)
    started_clock = time.perf_counter()
    path = request.url.path
    logger.info(
        "request_started method=%s path=%s started_at=%s",
        request.method,
        path,
        started_at.isoformat(),
    )
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    except Exception as exc:
        formatted_traceback = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )
        logger.error(
            "request_exception method=%s path=%s exception_type=%s traceback=%s",
            request.method,
            path,
            type(exc).__name__,
            _redact_traceback(formatted_traceback),
        )
        try:
            from app.services.exception_log import record_exception

            record_exception(
                method=request.method,
                path=path,
                exception_type=type(exc).__name__,
                message=str(exc)[:2000],
                traceback_text=_redact_traceback(formatted_traceback),
                status_code=500,
            )
        except Exception:
            pass
        raise
    finally:
        ended_at = datetime.now(timezone.utc)
        duration_ms = (time.perf_counter() - started_clock) * 1000
        logger.info(
            "request_finished method=%s path=%s started_at=%s ended_at=%s "
            "status_code=%s duration_ms=%.2f",
            request.method,
            path,
            started_at.isoformat(),
            ended_at.isoformat(),
            status_code,
            duration_ms,
        )


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list or ["http://localhost:3000"],
    allow_origin_regex=(
        r"https://web\.whatsapp\.com|"
        r"https://([a-z0-9-]+\.)?divar\.ir|"
        r"http://(localhost|127\.0\.0\.1)(:\d+)?"
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ROUTERS = [
    auth.router,
    avatars.router,
    orgs.router,
    leads.router,
    tasks.router,
    channels.router,
    wa_pair.router,
    divar_pair.router,
    divar.router,
    divar_ads.router,
    whatsapp.router,
    messages.router,
    ai.router,
    campaigns.router,
    sprints.router,
    dashboard.router,
    desktop.router,
    edge.router,
    payments.router,
    trial.router,
    support.router,
    wa_connector.router,
    divar_connector.router,
    bale_pair.router,
    bale_connector.router,
    blog.router,
    router_gateway.router,
    affiliate.router,
]
# Super-admin API belongs to the hosted deployment only.
if not settings.is_desktop:
    ROUTERS.insert(0, admin.router)
    ROUTERS.insert(1, affiliate_admin.router)


def _mount_routers() -> None:
    prefix = "/api"
    for router in ROUTERS:
        app.include_router(router, prefix=prefix)


def _ensure_db_columns() -> None:
    """Add new columns when create_all did not alter an existing schema."""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    tables = insp.get_table_names()
    avatar_type = "BYTEA" if engine.dialect.name == "postgresql" else "BLOB"
    stamp_type = "TIMESTAMP" if engine.dialect.name == "postgresql" else "DATETIME"
    # Two workers import this module simultaneously, reflect the same schema, and both try to widen it.
    # Without IF NOT EXISTS the loser raises DuplicateColumn and dies mid-migration, leaving the columns
    # below it missing until some later boot — indistinguishable from a patch that never shipped.
    ine = "IF NOT EXISTS " if engine.dialect.name == "postgresql" else ""
    if "organizations" in tables:
        cols = {c["name"] for c in insp.get_columns("organizations")}
        if "plan_expires_at" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE organizations ADD COLUMN plan_expires_at DATETIME"))
        if "crm_index_enabled" not in cols:
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE organizations ADD COLUMN crm_index_enabled BOOLEAN DEFAULT TRUE")
                )
    if "users" in tables:
        cols = {c["name"] for c in insp.get_columns("users")}
        with engine.begin() as conn:
            if "first_name" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN first_name VARCHAR(80) DEFAULT ''"))
            if "last_name" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN last_name VARCHAR(80) DEFAULT ''"))
            if "email" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN email VARCHAR(200) DEFAULT ''"))
            if "birthdate" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN birthdate DATE"))
            if "job_title" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN job_title VARCHAR(120) DEFAULT ''"))
            if "bio" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN bio TEXT DEFAULT ''"))
            if "avatar_mime" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN avatar_mime VARCHAR(120) DEFAULT ''"))
            if "avatar_data" not in cols:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN avatar_data {avatar_type}"))
            if "avatar_updated_at" not in cols:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN avatar_updated_at {stamp_type}"))
            if "updated_at" not in cols:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN updated_at {stamp_type}"))
            if "referral_code" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN referral_code VARCHAR(12)"))
            if "referred_by_user_id" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN referred_by_user_id VARCHAR(36)"))
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_referral_code "
                    "ON users (referral_code) "
                    "WHERE referral_code IS NOT NULL AND referral_code <> ''"
                )
            )
    if "otp_challenges" in tables:
        cols = {c["name"] for c in insp.get_columns("otp_challenges")}
        with engine.begin() as conn:
            if "ip" not in cols:
                conn.execute(
                    text(f"ALTER TABLE otp_challenges ADD COLUMN {ine}ip VARCHAR(45) DEFAULT ''")
                )
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_otp_challenges_ip ON otp_challenges (ip)")
            )
    if "blog_posts" in tables:
        cols = {c["name"] for c in insp.get_columns("blog_posts")}
        with engine.begin() as conn:
            if "seo_title" not in cols:
                conn.execute(text("ALTER TABLE blog_posts ADD COLUMN seo_title VARCHAR(240) DEFAULT ''"))
            if "seo_description" not in cols:
                conn.execute(text("ALTER TABLE blog_posts ADD COLUMN seo_description VARCHAR(320) DEFAULT ''"))
            if "focus_keyword" not in cols:
                conn.execute(text("ALTER TABLE blog_posts ADD COLUMN focus_keyword VARCHAR(120) DEFAULT ''"))
            if "cover_image_url" not in cols:
                conn.execute(text("ALTER TABLE blog_posts ADD COLUMN cover_image_url TEXT DEFAULT ''"))
            if "cover_image_alt" not in cols:
                conn.execute(text("ALTER TABLE blog_posts ADD COLUMN cover_image_alt VARCHAR(240) DEFAULT ''"))
            if "cover_image_data" not in cols:
                conn.execute(
                    text(f"ALTER TABLE blog_posts ADD COLUMN cover_image_data {avatar_type}")
                )
            if "cover_image_mime" not in cols:
                conn.execute(
                    text("ALTER TABLE blog_posts ADD COLUMN cover_image_mime VARCHAR(120) DEFAULT ''")
                )
            if "canonical_url" not in cols:
                conn.execute(text("ALTER TABLE blog_posts ADD COLUMN canonical_url TEXT DEFAULT ''"))
            if "is_indexable" not in cols:
                default_indexable = "TRUE" if engine.dialect.name == "postgresql" else "1"
                conn.execute(
                    text(
                        "ALTER TABLE blog_posts ADD COLUMN "
                        f"is_indexable BOOLEAN NOT NULL DEFAULT {default_indexable}"
                    )
                )
            if "faq" not in cols:
                conn.execute(text("ALTER TABLE blog_posts ADD COLUMN faq JSON DEFAULT '[]'"))
    if "knowledge_chunks" in tables:
        cols = {c["name"] for c in insp.get_columns("knowledge_chunks")}
        # One transaction per column: two uvicorn workers boot at the same instant and both
        # reflect before either commits, so "already exists" is a normal outcome, not a crash.
        for name, ddl in (
            ("content_hash", "VARCHAR(64) DEFAULT ''"),
            ("dim", "INTEGER DEFAULT 0"),
            ("provider", "VARCHAR(60) DEFAULT ''"),
        ):
            if name in cols:
                continue
            try:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE knowledge_chunks ADD COLUMN {name} {ddl}"))
            except Exception as exc:  # noqa: BLE001
                if "exist" not in str(exc).lower():
                    raise
        _upgrade_kb_chunk_fk(insp)
    if "leads" in tables:
        cols = {c["name"] for c in insp.get_columns("leads")}
        with engine.begin() as conn:
            if "board_order" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN board_order INTEGER DEFAULT 0"))
            if "lead_score" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN lead_score FLOAT DEFAULT 0"))
            if "ai_meta" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN ai_meta JSON"))
            if "wa_lid" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN wa_lid VARCHAR(120) DEFAULT ''"))
            if "first_name" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN first_name VARCHAR(80) DEFAULT ''"))
            if "last_name" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN last_name VARCHAR(80) DEFAULT ''"))
            if "email" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN email VARCHAR(200) DEFAULT ''"))
            if "birthdate" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN birthdate DATE"))
            if "avatar_mime" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN avatar_mime VARCHAR(120) DEFAULT ''"))
            if "avatar_data" not in cols:
                conn.execute(text(f"ALTER TABLE leads ADD COLUMN avatar_data {avatar_type}"))
            if "avatar_updated_at" not in cols:
                conn.execute(text(f"ALTER TABLE leads ADD COLUMN avatar_updated_at {stamp_type}"))
            if "city" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN city VARCHAR(80) DEFAULT ''"))
            if "address" not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN address TEXT DEFAULT ''"))
    if "ai_policies" in tables:
        cols = {c["name"] for c in insp.get_columns("ai_policies")}
        with engine.begin() as conn:
            if "agent_role" not in cols:
                conn.execute(text("ALTER TABLE ai_policies ADD COLUMN agent_role VARCHAR(200) DEFAULT ''"))
            if "system_prompt" not in cols:
                conn.execute(text("ALTER TABLE ai_policies ADD COLUMN system_prompt TEXT DEFAULT ''"))
            if "fallback_message" not in cols:
                conn.execute(text("ALTER TABLE ai_policies ADD COLUMN fallback_message TEXT DEFAULT ''"))
            if "llm_api_key_enc" not in cols:
                conn.execute(text("ALTER TABLE ai_policies ADD COLUMN llm_api_key_enc TEXT DEFAULT ''"))
            if "llm_gemini_api_key_enc" not in cols:
                conn.execute(
                    text("ALTER TABLE ai_policies ADD COLUMN llm_gemini_api_key_enc TEXT DEFAULT ''")
                )
            if "llm_settings" not in cols:
                conn.execute(text("ALTER TABLE ai_policies ADD COLUMN llm_settings JSON"))
            if "provider_mode" not in cols:
                conn.execute(
                    text("ALTER TABLE ai_policies ADD COLUMN provider_mode VARCHAR(20) DEFAULT ''")
                )
            if "group_auto_send_enabled" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE ai_policies ADD COLUMN group_auto_send_enabled BOOLEAN DEFAULT 0"
                    )
                )
            if "group_reply_mode" not in cols:
                conn.execute(
                    text("ALTER TABLE ai_policies ADD COLUMN group_reply_mode VARCHAR(32) DEFAULT 'off'")
                )
            if "group_keywords" not in cols:
                conn.execute(text("ALTER TABLE ai_policies ADD COLUMN group_keywords JSON"))
            if "auto_apply_stage" not in cols:
                conn.execute(
                    text("ALTER TABLE ai_policies ADD COLUMN auto_apply_stage BOOLEAN DEFAULT 0")
                )
            if "pause_bot_on_escalate" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE ai_policies ADD COLUMN pause_bot_on_escalate BOOLEAN DEFAULT 1"
                    )
                )
            if "payment_guidance" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE ai_policies ADD COLUMN payment_guidance TEXT DEFAULT ''"
                    )
                )
    if "pricing_plans" in tables:
        cols = {c["name"] for c in insp.get_columns("pricing_plans")}
        with engine.begin() as conn:
            if "ai_server_daily_limit" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE pricing_plans ADD COLUMN ai_server_daily_limit INTEGER DEFAULT 0"
                    )
                )
            if "ai_byok_enabled" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE pricing_plans ADD COLUMN ai_byok_enabled BOOLEAN DEFAULT TRUE"
                    )
                )
            if "product_type" not in cols:
                conn.execute(
                    text("ALTER TABLE pricing_plans ADD COLUMN product_type VARCHAR(20) DEFAULT 'legacy'")
                )
            if "duration_days" not in cols:
                conn.execute(
                    text("ALTER TABLE pricing_plans ADD COLUMN duration_days INTEGER DEFAULT 0")
                )
            if "ai_monthly_quota" not in cols:
                conn.execute(
                    text("ALTER TABLE pricing_plans ADD COLUMN ai_monthly_quota INTEGER DEFAULT 0")
                )
            for flag in ("vpn_included", "support_included", "updates_included", "courses_included"):
                if flag not in cols:
                    conn.execute(
                        text(f"ALTER TABLE pricing_plans ADD COLUMN {flag} BOOLEAN DEFAULT FALSE")
                    )
            trial_cols_added = False
            if "trial_enabled" not in cols:
                conn.execute(
                    text("ALTER TABLE pricing_plans ADD COLUMN trial_enabled BOOLEAN DEFAULT FALSE")
                )
                trial_cols_added = True
            if "trial_hours" not in cols:
                conn.execute(
                    text("ALTER TABLE pricing_plans ADD COLUMN trial_hours INTEGER DEFAULT 24")
                )
                trial_cols_added = True
            if "trial_ai_quota" not in cols:
                conn.execute(
                    text("ALTER TABLE pricing_plans ADD COLUMN trial_ai_quota INTEGER DEFAULT 0")
                )
                trial_cols_added = True
            if trial_cols_added:
                conn.execute(
                    text(
                        "UPDATE pricing_plans SET trial_enabled = TRUE, trial_hours = 24, trial_ai_quota = 0 "
                        "WHERE id = 'membership_monthly'"
                    )
                )
    if "payments" in tables:
        cols = {c["name"] for c in insp.get_columns("payments")}
        with engine.begin() as conn:
            if "raw_callback" not in cols:
                conn.execute(text("ALTER TABLE payments ADD COLUMN raw_callback TEXT DEFAULT ''"))
            if "product_type" not in cols:
                conn.execute(
                    text("ALTER TABLE payments ADD COLUMN product_type VARCHAR(20) DEFAULT ''")
                )
    if "tasks" in tables:
        cols = {c["name"] for c in insp.get_columns("tasks")}
        if "notified_at" not in cols:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE tasks ADD COLUMN notified_at {stamp_type}"))
        if "board_order" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN board_order INTEGER DEFAULT 0"))
        if "source" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN source VARCHAR(20) DEFAULT 'manual'"))
        if "source_message_id" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN source_message_id VARCHAR(120) DEFAULT ''"))
        if "reminder_push" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN reminder_push JSON"))
        if "sprint_id" not in cols:
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE tasks ADD COLUMN sprint_id VARCHAR(36) REFERENCES sprints(id)")
                )
        if "item_type" in cols:
            # Work item type was removed from the product; drop the legacy column.
            with engine.begin() as conn:
                try:
                    conn.execute(text("ALTER TABLE tasks DROP COLUMN item_type"))
                except Exception:  # noqa: BLE001 - older SQLite may not support DROP COLUMN
                    pass
        if "priority" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN priority INTEGER DEFAULT 2"))
        if "story_points" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN story_points FLOAT"))
        if "remaining_work" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN remaining_work FLOAT"))
        if "tags" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN tags JSON"))
        if "acceptance" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN acceptance TEXT DEFAULT ''"))
        if "start_at" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN start_at TIMESTAMP"))
        if "parent_id" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE tasks ADD COLUMN parent_id VARCHAR(36)"))
        if "stage" not in cols:
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE tasks ADD COLUMN stage VARCHAR(20) DEFAULT ''")
                )
        with engine.begin() as conn:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tasks_sprint_id ON tasks (sprint_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tasks_parent_id ON tasks (parent_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tasks_stage ON tasks (stage)"))
    if "channel_accounts" in tables:
        cols = {c["name"] for c in insp.get_columns("channel_accounts")}
        with engine.begin() as conn:
            if "connector_type" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE channel_accounts ADD COLUMN connector_type VARCHAR(40) DEFAULT 'baileys'"
                    )
                )
            if "pairing_state" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE channel_accounts ADD COLUMN pairing_state VARCHAR(40) DEFAULT 'disconnected'"
                    )
                )
            if "wa_jid" not in cols:
                conn.execute(text("ALTER TABLE channel_accounts ADD COLUMN wa_jid VARCHAR(120) DEFAULT ''"))
            if "qr_payload" not in cols:
                conn.execute(text("ALTER TABLE channel_accounts ADD COLUMN qr_payload TEXT DEFAULT ''"))
            if "hosting" not in cols:
                conn.execute(
                    text("ALTER TABLE channel_accounts ADD COLUMN hosting VARCHAR(12) DEFAULT 'server'")
                )
            if "install_id" not in cols:
                conn.execute(
                    text("ALTER TABLE channel_accounts ADD COLUMN install_id VARCHAR(64) DEFAULT ''")
                )
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_channel_accounts_install_id "
                        "ON channel_accounts (install_id)"
                    )
                )
            if "edge_client_id" not in cols:
                conn.execute(
                    text("ALTER TABLE channel_accounts ADD COLUMN edge_client_id VARCHAR(36) DEFAULT ''")
                )
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_channel_accounts_edge_client_id "
                        "ON channel_accounts (edge_client_id)"
                    )
                )
            if "wallet_toman" not in cols:
                conn.execute(
                    text(f"ALTER TABLE channel_accounts ADD COLUMN {ine}wallet_toman BIGINT DEFAULT 0")
                )
            if "wallet_checked_at" not in cols:
                conn.execute(
                    text(f"ALTER TABLE channel_accounts ADD COLUMN {ine}wallet_checked_at {stamp_type}")
                )
            if "persona_id" not in cols:
                conn.execute(
                    text(f"ALTER TABLE channel_accounts ADD COLUMN {ine}persona_id VARCHAR(36) DEFAULT ''")
                )
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_channel_accounts_persona_id "
                        "ON channel_accounts (persona_id)"
                    )
                )
    if "knowledge_docs" in tables:
        cols = {c["name"] for c in insp.get_columns("knowledge_docs")}
        with engine.begin() as conn:
            if "persona_id" not in cols:
                conn.execute(
                    text(f"ALTER TABLE knowledge_docs ADD COLUMN {ine}persona_id VARCHAR(36) DEFAULT ''")
                )
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_knowledge_docs_persona_id "
                        "ON knowledge_docs (persona_id)"
                    )
                )
    if "ai_personas" in tables:
        cols = {c["name"] for c in insp.get_columns("ai_personas")}
        with engine.begin() as conn:
            for name, ddl in (
                ("auto_send_mode", "VARCHAR(8) DEFAULT ''"),
                ("business_hours_mode", "VARCHAR(8) DEFAULT ''"),
                ("hours_start", "VARCHAR(8) DEFAULT ''"),
                ("hours_end", "VARCHAR(8) DEFAULT ''"),
                ("min_confidence_override", "FLOAT DEFAULT -1"),
                # Text, not JSON: an empty stage list already means "answer nothing" at the gate,
                # so '' (inherit) and '[]' (nothing allowed) have to stay distinguishable.
                ("allowed_stages_json", "TEXT DEFAULT ''"),
                ("fallback_message", "TEXT DEFAULT ''"),
            ):
                if name not in cols:
                    conn.execute(text(f"ALTER TABLE ai_personas ADD COLUMN {ine}{name} {ddl}"))
    if "divar_ads" in tables:
        cols = {c["name"] for c in insp.get_columns("divar_ads")}
        with engine.begin() as conn:
            for name, ddl in (
                ("order_id", "VARCHAR(80) DEFAULT ''"),
                ("cost_ids_json", "TEXT DEFAULT ''"),
                ("paid_toman", "BIGINT DEFAULT 0"),
                ("paid_at", stamp_type),
                ("ad_url", "VARCHAR(200) DEFAULT ''"),
                ("divar_state", "VARCHAR(60) DEFAULT ''"),
                ("state_checked_at", stamp_type),
                ("needs_json", "TEXT DEFAULT ''"),
                ("intent", "VARCHAR(20) DEFAULT ''"),
                ("intent_at", stamp_type),
            ):
                if name not in cols:
                    conn.execute(text(f"ALTER TABLE divar_ads ADD COLUMN {ine}{name} {ddl}"))
        if engine.dialect.name == "postgresql":
            # `status` is a native enum here, so a new member is a new label — create_all will not add it,
            # and an INSERT of an unknown label fails at runtime rather than at startup.
            for label in ("needs_input", "awaiting_payment", "paying", "archived"):
                try:
                    with engine.begin() as conn:
                        conn.execute(
                            text(f"ALTER TYPE divaradstatus ADD VALUE IF NOT EXISTS '{label}'")
                        )
                except Exception:  # noqa: BLE001 - the other worker added it a moment ago; nothing to do
                    logger.debug("divaradstatus label %s: already present", label)
    if "outbound_jobs" in tables:
        cols = {c["name"] for c in insp.get_columns("outbound_jobs")}
        if "target_jid" not in cols:
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE outbound_jobs ADD COLUMN target_jid VARCHAR(200) DEFAULT ''")
                )
    if "messages" in tables:
        cols = {c["name"] for c in insp.get_columns("messages")}
        with engine.begin() as conn:
            if "media_type" not in cols:
                conn.execute(text("ALTER TABLE messages ADD COLUMN media_type VARCHAR(40) DEFAULT ''"))
            if "media_url" not in cols:
                conn.execute(text("ALTER TABLE messages ADD COLUMN media_url TEXT DEFAULT ''"))
            if "delivery_status" not in cols:
                conn.execute(
                    text("ALTER TABLE messages ADD COLUMN delivery_status VARCHAR(20) DEFAULT ''")
                )
            if "source" not in cols:
                conn.execute(text("ALTER TABLE messages ADD COLUMN source VARCHAR(20) DEFAULT ''"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_messages_source ON messages (source)"))
            if "transcription" not in cols:
                conn.execute(text("ALTER TABLE messages ADD COLUMN transcription TEXT DEFAULT ''"))
            if "client_msg_id" not in cols:
                conn.execute(text("ALTER TABLE messages ADD COLUMN client_msg_id VARCHAR(64) DEFAULT ''"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_messages_client_msg_id ON messages (client_msg_id)"))
            # Partial so that the empty string never collides on existing rows.
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_message_org_client "
                    "ON messages (org_id, client_msg_id) WHERE client_msg_id <> ''"
                )
            )
    if "support_messages" in tables:
        cols = {c["name"] for c in insp.get_columns("support_messages")}
        with engine.begin() as conn:
            if "attachment_name" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE support_messages ADD COLUMN attachment_name VARCHAR(255) DEFAULT ''"
                    )
                )
            if "attachment_mime" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE support_messages ADD COLUMN attachment_mime VARCHAR(120) DEFAULT ''"
                    )
                )
            if "attachment_size" not in cols:
                conn.execute(
                    text("ALTER TABLE support_messages ADD COLUMN attachment_size INTEGER DEFAULT 0")
                )
            if "attachment_path" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE support_messages ADD COLUMN attachment_path VARCHAR(500) DEFAULT ''"
                    )
                )
    if "coach_messages" in tables:
        cols = {c["name"] for c in insp.get_columns("coach_messages")}
        with engine.begin() as conn:
            if "thread_id" not in cols:
                conn.execute(text("ALTER TABLE coach_messages ADD COLUMN thread_id VARCHAR(36) DEFAULT ''"))
            if "title" not in cols:
                conn.execute(text("ALTER TABLE coach_messages ADD COLUMN title VARCHAR(200) DEFAULT ''"))
        # Fold legacy rows (empty thread_id) into one conversation per org
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE coach_messages SET thread_id = org_id "
                    "WHERE thread_id IS NULL OR thread_id = ''"
                )
            )
            conn.execute(
                text(
                    "UPDATE coach_messages SET title = 'گفتگوی قبلی' "
                    "WHERE (title IS NULL OR title = '') AND role = 'user'"
                )
            )
    if "coach_messages" in tables and "meta" not in {
        c["name"] for c in insp.get_columns("coach_messages")
    }:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE coach_messages ADD COLUMN meta JSON DEFAULT '{}'"))
    if "org_coach_profiles" in tables and "onboarding_state" not in {
        c["name"] for c in insp.get_columns("org_coach_profiles")
    }:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE org_coach_profiles "
                    "ADD COLUMN onboarding_state JSON DEFAULT '{}'"
                )
            )
    if "licences" in tables:
        # Licence keys are gone (app/services/entitlements.py): a row is a phone number now.
        cols = {c["name"] for c in insp.get_columns("licences")}
        with engine.begin() as conn:
            if "phone" not in cols:
                conn.execute(text("ALTER TABLE licences ADD COLUMN phone VARCHAR(32) DEFAULT ''"))
            if "install_id" not in cols:
                conn.execute(text("ALTER TABLE licences ADD COLUMN install_id VARCHAR(64) DEFAULT ''"))
            if "last_seen_at" not in cols:
                conn.execute(text("ALTER TABLE licences ADD COLUMN last_seen_at TIMESTAMP"))
            if "org_id" not in cols:
                conn.execute(text("ALTER TABLE licences ADD COLUMN org_id VARCHAR(36)"))
            if "payment_id" not in cols:
                conn.execute(text("ALTER TABLE licences ADD COLUMN payment_id VARCHAR(36)"))
            if "purchased_at" not in cols:
                conn.execute(text("ALTER TABLE licences ADD COLUMN purchased_at TIMESTAMP"))
            for stale in ("key", "max_activations", "activations", "activated_at"):
                if stale in cols:
                    try:
                        conn.execute(text(f"ALTER TABLE licences DROP COLUMN {stale}"))
                    except Exception:  # noqa: BLE001 - old SQLite cannot drop an indexed column
                        pass
    if "ai_usage_events" in tables:
        cols = {c["name"] for c in insp.get_columns("ai_usage_events")}
        with engine.begin() as conn:
            if "phone" not in cols:
                conn.execute(
                    text("ALTER TABLE ai_usage_events ADD COLUMN phone VARCHAR(32) DEFAULT ''")
                )
            if "membership_id" not in cols:
                conn.execute(
                    text("ALTER TABLE ai_usage_events ADD COLUMN membership_id VARCHAR(36)")
                )
            if "trial_id" not in cols:
                conn.execute(
                    text("ALTER TABLE ai_usage_events ADD COLUMN trial_id VARCHAR(36)")
                )
    if "knowledge_web_jobs" in tables:
        cols = {c["name"] for c in insp.get_columns("knowledge_web_jobs")}
        with engine.begin() as conn:
            if "kind" not in cols:
                conn.execute(
                    text("ALTER TABLE knowledge_web_jobs ADD COLUMN kind VARCHAR(20) DEFAULT 'web'")
                )
            if "filename" not in cols:
                conn.execute(
                    text("ALTER TABLE knowledge_web_jobs ADD COLUMN filename VARCHAR(200) DEFAULT ''")
                )
            if "file_data" not in cols:
                conn.execute(
                    text(f"ALTER TABLE knowledge_web_jobs ADD COLUMN file_data {avatar_type}")
                )
            if "sync_enabled" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE knowledge_web_jobs ADD COLUMN sync_enabled BOOLEAN DEFAULT TRUE"
                    )
                )
            if "interval_hours" not in cols:
                conn.execute(
                    text("ALTER TABLE knowledge_web_jobs ADD COLUMN interval_hours INTEGER DEFAULT 24")
                )
            if "last_synced_at" not in cols:
                conn.execute(
                    text(f"ALTER TABLE knowledge_web_jobs ADD COLUMN last_synced_at {stamp_type}")
                )
    _ensure_audit_scope()


def _ensure_audit_scope() -> None:
    """audit_events.org_id must allow NULL: a grant revoke or a /super login belongs
    to no business. Postgres drops the constraint in place; SQLite cannot alter it, so
    the (empty) table is rebuilt from the model instead."""
    from sqlalchemy import inspect as sa_inspect, text

    insp = sa_inspect(engine)
    if "audit_events" not in insp.get_table_names():
        return
    column = next(
        (c for c in insp.get_columns("audit_events") if c["name"] == "org_id"), None
    )
    if column is None:
        return
    if column.get("nullable") is True:
        return  # only a proven-nullable column is left alone; the ALTER is idempotent
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE audit_events ALTER COLUMN org_id DROP NOT NULL"))
        logger.info("audit_events.org_id is now nullable")
        return
    with engine.connect() as conn:
        populated = conn.execute(text("SELECT 1 FROM audit_events LIMIT 1")).scalar()
    if populated is not None:
        logger.warning("audit_events has rows and a NOT NULL org_id; platform actions will not log")
        return
    from app.models import AuditEvent

    with engine.begin() as conn:
        conn.execute(text("DROP TABLE audit_events"))
    Base.metadata.create_all(bind=engine, tables=[AuditEvent.__table__])
    logger.info("audit_events rebuilt with a nullable org_id")


def _ensure_pgvector() -> None:
    """Enable pgvector on Postgres when the extension/image is available."""
    if settings.is_sqlite:
        return
    from sqlalchemy import text

    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except Exception:
        # Image may not include pgvector yet — JSON embeddings still work
        return
    # Optional HNSW cannot index JSON directly; retrieval uses Python cosine.
    # Extension presence is enough for future Vector columns / raw SQL.


def _upgrade_kb_chunk_fk(insp) -> None:
    """Make knowledge_chunks.doc_id ON DELETE CASCADE on Postgres.

    Without it, a deleted document leaves text behind that retrieval still returns.
    SQLite has no ALTER for foreign keys, so those installs rely on the explicit chunk
    delete in routers/ai.py plus purge_orphans() at boot. Any failure here is logged and
    ignored: retrieval is correct without the cascade, and a crash at boot is not.
    """
    if engine.dialect.name != "postgresql" or "knowledge_chunks" not in insp.get_table_names():
        return
    from sqlalchemy import text

    targets = [
        fk
        for fk in insp.get_foreign_keys("knowledge_chunks")
        if (fk.get("constrained_columns") or []) == ["doc_id"]
        and (fk.get("options") or {}).get("ondelete") != "CASCADE"
    ]
    if not targets:
        return
    name = (targets[0].get("name") or "").strip()
    if not re.fullmatch(r"[a-z_0-9]+", name):
        logger.warning("unexpected knowledge_chunks fk name %r; leaving it alone", name)
        return
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "DELETE FROM knowledge_chunks WHERE doc_id IS NULL "
                    "OR doc_id NOT IN (SELECT id FROM knowledge_docs)"
                )
            )
            conn.execute(text(f'ALTER TABLE knowledge_chunks DROP CONSTRAINT "{name}"'))
            conn.execute(
                text(
                    f"ALTER TABLE knowledge_chunks ADD CONSTRAINT {name} "
                    "FOREIGN KEY (doc_id) REFERENCES knowledge_docs (id) ON DELETE CASCADE"
                )
            )
        logger.info("knowledge_chunks.doc_id -> ON DELETE CASCADE")
    except Exception:  # noqa: BLE001 - the column migration above already landed
        logger.exception("could not make knowledge_chunks.doc_id cascade")


def _purge_kb_orphans() -> None:
    """Drop knowledge chunks whose document no longer exists (pre-CASCADE installs)."""
    from app.database import SessionLocal
    from app.services.kb_retrieval import purge_orphans

    db = SessionLocal()
    try:
        purge_orphans(db)
    except Exception:  # noqa: BLE001
        logger.exception("knowledge chunk cleanup failed")
    finally:
        db.close()


def _upgrade_kb_vector() -> None:
    """Give knowledge_chunks a pgvector column (and, once it is worth it, an ANN index)."""
    from app.services import kb_vector

    try:
        logger.info("kb pgvector %s", kb_vector.ensure_schema(engine))
    except Exception:  # noqa: BLE001 - the JSON scan still answers without this column
        logger.exception("could not prepare the pgvector column")


def _backfill_kb_vector() -> None:
    """Copy existing embeddings into the vector column, for rows the app hasn't rewritten."""
    from app.database import SessionLocal
    from app.services import kb_vector

    db = SessionLocal()
    try:
        stats = kb_vector.sync_missing(db)
        if stats.get("scanned"):
            logger.info("kb pgvector backfill %s", stats)
    except Exception:  # noqa: BLE001
        logger.exception("kb pgvector backfill failed")
    finally:
        db.close()


# These feature-specific tables are intentionally removed from existing databases.
def _remove_okr_kpi_tables() -> None:
    from sqlalchemy import text

    with engine.begin() as conn:
        for table in ("kpi_snapshots", "kpi_definitions", "okr_objectives"):
            conn.execute(text(f"DROP TABLE IF EXISTS {table}"))


_mount_routers()
_remove_okr_kpi_tables()

# Ensure tables exist for local/sqlite and TestClient (no lifespan)
Base.metadata.create_all(bind=engine)
_ensure_db_columns()
_ensure_pgvector()
_upgrade_kb_vector()

from app.schema_migrations import run_schema_migrations, state as schema_state  # noqa: E402

try:
    run_schema_migrations(engine)
except Exception:  # noqa: BLE001
    # The backup has been restored and schema_state["read_only"] is set. Starting in
    # read-only beats not starting: the customer can still export and call for help.
    logger.exception("schema migration failed — continuing in read-only mode")


if not schema_state.get("read_only"):
    _purge_kb_orphans()
    _backfill_kb_vector()


@app.middleware("http")
async def block_writes_when_schema_broken(request: Request, call_next):
    # Read-only must still let the app open and read: blocking login would turn a
    # recoverable migration failure into a customer who cannot see their own data.
    allowed_when_read_only = (
        "/api/health",
        "/api/auth/local/session",
        "/api/auth/otp/request",
        "/api/auth/otp/verify",
        "/api/auth/refresh",
        "/api/auth/demo/login",
    )
    if (
        schema_state.get("read_only")
        and request.method not in ("GET", "HEAD", "OPTIONS")
        and request.url.path not in allowed_when_read_only
    ):
        return JSONResponse(
            status_code=503,
            content={
                "detail": "پایگاه داده پس از به‌روزرسانی ناسالم ماند و برنامه فقط خواندنی است. "
                "پشتیبان سالم در مسیر backups نگه داشته شده است.",
                "backup": schema_state.get("backup", ""),
            },
        )
    return await call_next(request)

try:
    from app.plans import ensure_default_plans

    ensure_default_plans()
except Exception:
    pass


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "env": settings.app_env,
        "edition": settings.edition,
        "read_only": bool(schema_state.get("read_only")),
        "schema_version": schema_state.get("to_version") or 0,
        "sse_subscribers": sse_hub.subscriber_count(),
    }


# Last on purpose: the desktop export registers a catch-all GET, and every /api route above
# must win against it. Server edition never reaches this, so the hosted API is unchanged.
if settings.is_desktop:
    from app.services.static_web import mount_static_web

    _web_root = mount_static_web(app)
