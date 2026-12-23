import logging
import os
import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

_API_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_DB = _API_DIR / "wa_crm.db"
_APP_NAME = "Bidar"
logger = logging.getLogger(__name__)


def _desktop_mode() -> bool:
    """EDITION is read straight from the process env because the DB and secret paths
    below are resolved as pydantic *field defaults*, i.e. before Settings exists.
    Settings.edition is the authoritative value for runtime branching."""
    return os.environ.get("EDITION", "").strip().lower() == "desktop"


def desktop_data_dir() -> Path:
    """Writable per-user directory for the desktop edition. The install directory is
    read-only on Windows (Program Files) and a frozen build has no stable __file__
    directory, so nothing persistent may live next to the code."""
    raw = os.environ.get("BIDAR_DATA_DIR", "").strip()
    if raw:
        base = Path(raw).expanduser()
    elif os.name == "nt":
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local) / _APP_NAME
    else:
        base = Path.home() / ".local" / "share" / _APP_NAME.lower()
    base.mkdir(parents=True, exist_ok=True)
    return base


_SECRET_DIR = desktop_data_dir() if _desktop_mode() else _API_DIR / ".local"
_JWT_SECRET_FILE = _SECRET_DIR / "jwt_secret"
_WA_CONNECTOR_KEY_FILE = _SECRET_DIR / "wa_connector_key"
_DIVAR_CONNECTOR_KEY_FILE = _SECRET_DIR / "divar_connector_key"
_BALE_CONNECTOR_KEY_FILE = _SECRET_DIR / "bale_connector_key"
_WA_CREDS_KEY_FILE = _SECRET_DIR / "wa_creds_fernet_key"


def secret_dir() -> Path:
    """Where long-lived secrets live: the api_secrets volume on the server, the data dir on desktop.

    Public because anything that needs a key file must not re-derive the edition branch.
    """
    return _SECRET_DIR


def _default_database_url() -> str:
    """Stable SQLite path — same DB regardless of process working directory."""
    if _desktop_mode():
        return f"sqlite+pysqlite:///{(desktop_data_dir() / 'bidar.db').as_posix()}"
    return f"sqlite+pysqlite:///{_DEFAULT_DB.resolve().as_posix()}"


def _initial_secret(fallback: str) -> str:
    """Never run on a published default secret; each deployment gets its own."""
    return secrets.token_urlsafe(48)


def _load_or_create_secret_file(path: Path, fallback: str, *, min_len: int = 8) -> str:
    """Persist a secret on disk so values survive API restarts."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            secret = path.read_text(encoding="utf-8").strip()
            if len(secret) >= min_len:
                return secret
        value = _initial_secret(fallback)
        path.write_text(value, encoding="utf-8")
        return value
    except OSError:
        return _initial_secret(fallback)


def _load_or_create_jwt_secret() -> str:
    """Persist JWT secret on disk so tokens survive API restarts."""
    return _load_or_create_secret_file(_JWT_SECRET_FILE, "dev-change-me")


def _load_or_create_wa_connector_key() -> str:
    return _load_or_create_secret_file(
        _WA_CONNECTOR_KEY_FILE, "dev-wa-connector-key-change-me", min_len=16
    )


def _load_or_create_divar_connector_key() -> str:
    return _load_or_create_secret_file(
        _DIVAR_CONNECTOR_KEY_FILE, "dev-divar-connector-key-change-me", min_len=16
    )


def _load_or_create_bale_connector_key() -> str:
    return _load_or_create_secret_file(
        _BALE_CONNECTOR_KEY_FILE, "dev-bale-connector-key-change-me", min_len=16
    )


def _load_or_create_wa_creds_key() -> str:
    """Fernet key (url-safe base64, 32 bytes). Generated once and persisted."""
    try:
        from cryptography.fernet import Fernet

        if _WA_CREDS_KEY_FILE.is_file():
            secret = _WA_CREDS_KEY_FILE.read_text(encoding="utf-8").strip()
            if len(secret) >= 32:
                return secret
        key = Fernet.generate_key().decode("ascii")
        _WA_CREDS_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        _WA_CREDS_KEY_FILE.write_text(key, encoding="utf-8")
        return key
    except OSError:
        from cryptography.fernet import Fernet

        return Fernet.generate_key().decode("ascii")


class Settings(BaseSettings):
    """Application settings, with local overrides loaded from platform/api/.env."""

    model_config = SettingsConfigDict(
        env_file=_API_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"
    # server = hosted deployment (Postgres, Redis, SMS OTP, Zibal).
    # desktop = packaged Windows app (SQLite, file queue, licence key).
    edition: str = "server"
    database_url: str = _default_database_url()
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = _load_or_create_jwt_secret()
    jwt_access_minutes: int = 60 * 24 * 7  # web CRM — 7 days
    jwt_refresh_days: int = 90
    # Shared secret for platform/wa-connector → /internal/wa/*
    wa_connector_key: str = _load_or_create_wa_connector_key()
    # Sidecar HTTP (presence, groups). Docker: http://wa-connector:8090
    wa_connector_base_url: str = "http://127.0.0.1:8090"
    # Shared secret for platform/divar-connector → /internal/divar/*
    divar_connector_key: str = _load_or_create_divar_connector_key()
    # Shared secret for platform/bale-connector → /internal/bale/*
    bale_connector_key: str = _load_or_create_bale_connector_key()
    # Fernet key for encrypting Baileys / Divar / Bale auth state at rest
    wa_creds_fernet_key: str = _load_or_create_wa_creds_key()
    # Platform owner phone (must match OTP login for /super)
    super_admin_phone: str = "09120674032"
    embedding_dim: int = 384
    # CRM RAG embeddings (prefer OpenAI text-embedding-3-small when key set)
    crm_embedding_model: str = "text-embedding-3-small"
    crm_embedding_dim: int = 1536
    # Pinecone serverless + hosted multilingual-e5 (RAG knowledge base)
    pinecone_api_key: str = ""
    pinecone_index: str = "iranexpedia-kb"
    pinecone_cloud: str = "aws"
    pinecone_region: str = "us-east-1"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    # Gemini defaults (platform key/model preferably set in super-admin UI)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"
    cors_origins: str = "http://localhost:3000,http://127.6.4.1:3000"
    # Payments: mock | zibal
    payment_provider: str = "zibal"
    zibal_merchant_id: str = "zibal"
    public_base_url: str = "http://localhost:8000"
    web_base_url: str = "http://localhost:3000"
    # Cloud router (bidar-app.ir) — the desktop edition sends SMS OTP and AI requests
    # here; provider keys never ship in the exe. The hosted edition serves the router.
    router_base_url: str = "https://bidar-app.ir/api"
    router_token_days: int = 365
    router_llm_daily_limit: int = 300
    # How long a signed desktop licence ticket stays acceptable offline. Shorter means
    # revocation bites faster; longer means a customer without internet keeps AI.
    licence_ticket_days: int = 30
    # Hosted AI gate. Off by default so installs made before licences exist keep working;
    # flip it only after every live phone has been issued a key.
    licence_enforced: bool = False
    # Desktop edition only: how often entitlement_keeper re-asks the hosted router whether this
    # number is still on the allowlist. 0 = ask once, at login, and never again.
    entitlement_check_seconds: int = 1800
    # Chat reminders are checked in-process (app/services/reminder_loop.py), on both editions.
    reminders_enabled: bool = True
    reminder_tick_seconds: int = 30
    # Mirror a fired reminder into WhatsApp. Sends only to a pairing whose number equals
    # the operator's own, so it can never reach a customer thread.
    reminder_push: bool = True
    # Second pass of the agent planner: ask the model which tool a message needs when no
    # keyword matched. Costs one short completion per unmatched instruction.
    agent_llm_planner: bool = True
    # Retrieval reads at most this many chunks of one org into Python for scoring. On the
    # server the cosine happens in pgvector now and this only bounds the word pass, which
    # reads text; the desktop still ranks here, so the cap stays honest.
    kb_scan_limit: int = 2500
    # 0 = pick per provider (0.02 local hash, 0.20 real model); set it to override.
    kb_min_score: float = 0.0
    # How often the embedding endpoint is asked while it is on cooldown, so an expired
    # cooldown is discovered by a thread and not by the operator's first reply. 0 = off.
    embedding_probe_seconds: int = 300
    # sms.ir verify OTP
    # Desktop build notes: the API key must come from SMS_IR_API_KEY, never from this
    # file. A frozen .exe embeds every source default, and EDITION=desktop never sends
    # SMS anyway (app/services/sms.py refuses before reading this field). The production
    # deployment supplies it through docker-compose (see server-brain
    # architecture/desktop-distribution.md §18c) — the literal that used to sit here was
    # load-bearing, so wire the env var before deploying this file to the server.
    sms_ir_api_key: str = ""
    sms_ir_template_id: int = 846743
    sms_ir_otp_param: str = "OTP"
    # Optional HTTPS proxy for sms.ir (e.g. http://127.6.4.1:10809) when VPN blocks Iranian APIs
    sms_ir_https_proxy: str = ""
    # If True and sms.ir is unreachable, log OTP to API console (local only)
    sms_ir_dev_fallback: bool = True
    # Demo / sales-showcase account
    # When enabled, /api/auth/demo/login returns a real session for the seeded
    # "دپارتمان ملک پارامیس" business. Auto-on in development; off in prod
    # unless explicitly turned on.
    demo_enabled: bool = True
    # Locked business name for the demo org (used by the seed + login endpoint)
    demo_org_name: str = "دپارتمان ملک پارامیس"
    demo_owner_phone: str = "09120000000"
    demo_owner_name: str = "مدیر دمو"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings, env_settings, dotenv_settings, file_secret_settings)

    @model_validator(mode="after")
    def _apply_edition(self) -> "Settings":
        if self.is_desktop:
            # /api/auth/demo/login seeds a whole fake real-estate business into whatever
            # database it is pointed at. On a customer machine that is data loss.
            self.demo_enabled = False
            if not self.database_url.startswith("sqlite"):
                # An inherited DATABASE_URL (the API image bakes a Postgres one, and any
                # other Python app on the customer's machine may export one) must not
                # brick the install: there is no Postgres to reach, and "cannot start"
                # reads as a broken product rather than a configuration problem.
                logger.warning(
                    "EDITION=desktop ignored DATABASE_URL=%s; using %s",
                    self.database_url,
                    _default_database_url(),
                )
                self.database_url = _default_database_url()
        return self

    @field_validator("sms_ir_template_id", mode="before")
    @classmethod
    def _empty_template_id(cls, v):
        if v is None or (isinstance(v, str) and not str(v).strip()):
            return 846743
        return v

    @field_validator("sms_ir_otp_param", mode="before")
    @classmethod
    def _empty_otp_param(cls, v):
        if v is None or (isinstance(v, str) and not str(v).strip()):
            return "OTP"
        return str(v).strip()

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_desktop(self) -> bool:
        return self.edition.strip().lower() == "desktop"

    @property
    def data_dir(self) -> Path:
        """Root for every file this process creates at runtime (DB, queues, media)."""
        return desktop_data_dir() if self.is_desktop else _API_DIR


@lru_cache
def get_settings() -> Settings:
    return Settings()
