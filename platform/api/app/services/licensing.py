"""Desktop licences: issue keys, activate them, and sign tickets the exe can verify offline.

RS256 and not HS256 on purpose: every secret the desktop process can read is a secret the
customer can extract from the frozen archive. The private key stays in the api_secrets volume,
the public key is what ships inside the payload, so a tampered ticket fails verification even on
a machine the owner controls.

Nothing here is enforced while a client stays offline past the ticket's lifetime — that is the
accepted trade for a local-first product. Revocation lands on the next validate, or when the
ticket expires, whichever comes first.
"""

from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings, secret_dir
from app.models import Licence
from app.plans import plan_exists
from app.services.phone import normalize_phone_for_storage, phone_aliases

logger = logging.getLogger("licensing")

TICKET_ISSUER = "bidar"
KEY_PREFIX = "BIDAR"
# No I/O/0/1 — these keys get read aloud and typed from a screenshot
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_KEY_GROUPS = 4
_KEY_GROUP_LEN = 4
_KEY_RE = re.compile(r"^%s(?:-[A-Z0-9]{%d}){%d}$" % (KEY_PREFIX, _KEY_GROUP_LEN, _KEY_GROUPS))

_PRIV_FILE = "licence_sign_private.pem"
_PUB_FILE = "licence_sign_public.pem"
_keys: dict[str, Any] | None = None


def normalize_key(raw: str) -> str:
    """Uppercase, regrouped, dashes only — a typed key must match an issued one."""
    body = "".join(ch for ch in (raw or "").upper() if ch.isalnum())
    if not body:
        return ""
    if body.startswith(KEY_PREFIX):
        body = body[len(KEY_PREFIX):]
    groups = [body[i : i + _KEY_GROUP_LEN] for i in range(0, len(body), _KEY_GROUP_LEN)]
    return "-".join([KEY_PREFIX, *groups])


def new_key() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(_KEY_GROUPS * _KEY_GROUP_LEN))
    return normalize_key(KEY_PREFIX + raw)


def tail(key: str) -> str:
    """Safe identifier for logs and admin lists — the key itself is a credential."""
    return (key or "")[-4:]


# ── signing keys ──────────────────────────────────────────────────────────────


def _key_paths() -> tuple[Path, Path] | None:
    """None when the secrets directory cannot be written: keys then live for the process only."""
    try:
        root = secret_dir()
        root.mkdir(parents=True, exist_ok=True)
        return root / _PRIV_FILE, root / _PUB_FILE
    except OSError as exc:
        logger.error("licence keys cannot persist (%s) — tickets expire with the process", exc)
        return None


def _load_or_create_keys() -> dict[str, Any]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    paths = _key_paths()
    priv_path, pub_path = paths or (None, None)
    private = None
    if priv_path is not None and priv_path.is_file():
        try:
            private = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
        except Exception as exc:  # noqa: BLE001 - a corrupt file must not brick issuance
            logger.error("licence private key unreadable at %s: %s", priv_path, exc)
            private = None
    if private is None:
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        if priv_path is not None:
            try:
                priv_path.write_bytes(pem)
                priv_path.chmod(0o600)
            except OSError as exc:
                logger.error("cannot persist licence key: %s", exc)
    public = private.public_key()
    pub_pem = public.public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    if pub_path is not None:
        try:
            if not pub_path.is_file() or pub_path.read_text(encoding="utf-8").strip() != pub_pem.strip():
                pub_path.write_text(pub_pem, encoding="utf-8")
        except OSError as exc:
            logger.error("cannot persist licence public key: %s", exc)
    return {"private": private, "public": public, "public_pem": pub_pem}


def keys() -> dict[str, Any]:
    """Generated once per process: RSA-2048 is slow enough not to do at import time."""
    global _keys
    if _keys is None:
        _keys = _load_or_create_keys()
    return _keys


def public_pem() -> str:
    return str(keys()["public_pem"])


# ── tickets ───────────────────────────────────────────────────────────────────


def sign_ticket(db: Session, row: Licence, install_id: str) -> str:
    from jose import jwt

    days = max(1, int(get_settings().licence_ticket_days or 30))
    now = datetime.utcnow()
    claims = {
        "iss": TICKET_ISSUER,
        "sub": row.key,
        "plan": row.plan,
        "seats": _seats(row.plan, db),
        "phone": row.phone or "",
        "inst": install_id or row.install_id or "",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=days)).timestamp()),
    }
    if row.expires_at:
        claims["l_exp"] = int(row.expires_at.timestamp())
    return str(jwt.encode(claims, keys()["private"], algorithm="RS256"))


def _seats(plan: str, db: Session | None = None) -> int:
    from app.plans import plan_limits

    try:
        return int(plan_limits(plan, db=db).get("max_seats") or 1)
    except Exception:  # noqa: BLE001 - a missing plan must not fail activation
        return 1


def decode_ticket(ticket: str) -> dict[str, Any]:
    """Verify signature and expiry only. Licence status still needs a DB read."""
    from jose import JWTError, jwt

    try:
        payload = jwt.decode(ticket, keys()["public"], algorithms=["RS256"])
    except JWTError as exc:
        raise HTTPException(status_code=403, detail="مجوز این نصب معتبر نیست") from exc
    if str(payload.get("iss") or "") != TICKET_ISSUER:
        raise HTTPException(status_code=403, detail="مجوز این نصب معتبر نیست")
    return payload


def ticket_body(db: Session, row: Licence, install_id: str) -> dict[str, Any]:
    return {
        "ok": True,
        "ticket": sign_ticket(db, row, install_id),
        "plan": row.plan,
        "seats": _seats(row.plan, db),
        "holder": row.holder or "",
        "phone": row.phone or "",
        "key_tail": tail(row.key),
        "activations": int(row.activations or 0),
        "max_activations": int(row.max_activations or 1),
        "licence_expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "ticket_days": max(1, int(get_settings().licence_ticket_days or 30)),
    }


# ── lifecycle ─────────────────────────────────────────────────────────────────


def _reject_expired(row: Licence) -> None:
    if row.status != "active":
        raise HTTPException(status_code=403, detail="این کلید لغو شده است")
    if row.expires_at and row.expires_at <= datetime.utcnow():
        raise HTTPException(status_code=403, detail="کلید شما منقضی شده — برای تمدید تماس بگیرید")


def find(db: Session, key: str) -> Licence | None:
    normalized = normalize_key(key)
    if not normalized:
        return None
    return db.query(Licence).filter(Licence.key == normalized).first()


def issue(
    db: Session,
    *,
    holder: str = "",
    plan: str = "scale",
    months: int | None = None,
    perpetual: bool = True,
    max_activations: int = 3,
    note: str = "",
    key: str = "",
) -> Licence:
    slug = (plan or "").strip().lower()
    if not plan_exists(slug, db=db):
        raise HTTPException(status_code=400, detail=f"پلن «{slug}» تعریف نشده است")
    if not perpetual and not months:
        raise HTTPException(status_code=400, detail="برای کلید مدت‌دار، تعداد ماه لازم است")
    candidate = normalize_key(key) if key else new_key()
    if not _KEY_RE.match(candidate or ""):
        raise HTTPException(status_code=400, detail="قالب کلید معتبر نیست")
    if db.query(Licence).filter(Licence.key == candidate).first():
        raise HTTPException(status_code=409, detail="این کلید قبلاً ساخته شده است")
    row = Licence(
        key=candidate,
        holder=(holder or "").strip()[:120],
        plan=slug,
        status="active",
        expires_at=None if perpetual else datetime.utcnow() + timedelta(days=30 * int(months or 1)),
        max_activations=max(1, min(int(max_activations or 1), 20)),
        note=(note or "").strip()[:400],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info("licence issued key=…%s plan=%s holder=%s", tail(row.key), row.plan, row.holder)
    return row


def activate(db: Session, *, key: str, phone: str, install_id: str) -> dict[str, Any]:
    oid_phone = normalize_phone_for_storage(phone or "") or (phone or "").strip()
    device = (install_id or "").strip()[:64]
    if not device:
        raise HTTPException(status_code=400, detail="شناسه نصب لازم است")
    row = find(db, key)
    if not row:
        raise HTTPException(status_code=404, detail="کلید معتبر نیست")
    _reject_expired(row)
    same_phone = not oid_phone or row.phone == oid_phone or row.phone in (phone_aliases(oid_phone) or [])
    if row.phone and not same_phone:
        raise HTTPException(
            status_code=403,
            detail=f"این کلید برای شماره‌ای دیگر فعال شده است — با شماره {row.phone} وارد شوید",
        )
    # The ceiling is compared against a different device whether or not one is currently
    # attached: deactivate() clears install_id but keeps the count, so releasing a machine
    # cannot be used to mint an endless stream of slots.
    moved = device != (row.install_id or "")
    if moved:
        if int(row.activations or 0) >= int(row.max_activations or 1):
            raise HTTPException(
                status_code=409,
                detail="سقف دستگاه‌های این کلید پر شده است — اول دستگاه قبلی را آزاد کنید",
            )
        if row.install_id:
            logger.info("licence moves key=…%s %s -> %s", tail(row.key), row.install_id, device)
    if moved:
        row.activations = int(row.activations or 0) + 1
        row.install_id = device
        if not row.activated_at:
            row.activated_at = datetime.utcnow()
    if oid_phone:
        row.phone = oid_phone
    row.last_seen_at = datetime.utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info("licence activated key=…%s device=%s", tail(row.key), device[:12])
    return ticket_body(db, row, device)


def validate(db: Session, *, ticket: str, install_id: str) -> dict[str, Any]:
    payload = decode_ticket(ticket)
    row = find(db, str(payload.get("sub") or ""))
    if not row:
        raise HTTPException(status_code=403, detail="کلید پیدا نشد")
    _reject_expired(row)
    device = (install_id or "").strip()[:64] or str(payload.get("inst") or "")
    if row.install_id and device and row.install_id != device:
        raise HTTPException(status_code=403, detail="این مجوز برای نصب دیگری صادر شده است")
    row.last_seen_at = datetime.utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    return ticket_body(db, row, device)


def deactivate(db: Session, *, key: str = "", ticket: str = "", phone: str = "") -> dict[str, Any]:
    """Free the device slot so a moved machine can activate again."""
    row = find(db, key) if key else None
    if row is None and ticket:
        payload = decode_ticket(ticket)
        row = find(db, str(payload.get("sub") or ""))
    if row is None and phone:
        raw = normalize_phone_for_storage(phone) or (phone or "").strip()
        aliases = phone_aliases(raw) or [raw]
        row = (
            db.query(Licence)
            .filter(Licence.phone.in_(aliases))
            .order_by(Licence.last_seen_at.desc())
            .first()
        )
    if not row:
        raise HTTPException(status_code=404, detail="کلیدی برای لغو پیدا نشد")
    if not row.install_id:
        return {"ok": True, "already_free": True, "key_tail": tail(row.key)}
    logger.info("licence device released key=…%s %s", tail(row.key), row.install_id)
    row.install_id = ""  # activations is deliberately kept — see Licence.max_activations
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    return {"ok": True, "key_tail": tail(row.key), "activations": int(row.activations or 0)}


def guard_llm(db: Session, phone: str) -> Licence | None:
    """Hosted-AI gate: the phone the OTP proved must own a live licence.

    Deliberately keyed on the phone, not the ticket — /router/llm/chat carries a router
    bearer token and no install id, and the device binding is already enforced at
    activation. Returns None (no bookkeeping) while licences are not enforced yet.
    """
    if not get_settings().licence_enforced:
        return None
    raw = normalize_phone_for_storage(phone or "") or (phone or "").strip()
    row = (
        db.query(Licence)
        .filter(Licence.phone.in_(phone_aliases(raw) or [raw]))
        .order_by(Licence.last_seen_at.desc())
        .first()
    )
    if not row:
        raise HTTPException(
            status_code=403,
            detail="هوش مصنوعی نیاز به کلید لایسنس دارد — آن را در تنظیمات نسخه ویندوز وارد کنید",
        )
    _reject_expired(row)
    row.llm_calls = int(row.llm_calls or 0) + 1
    row.last_seen_at = datetime.utcnow()
    db.add(row)
    db.commit()
    return row


def row_out(row: Licence, db: Session | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "key": row.key,
        "holder": row.holder or "",
        "plan": row.plan,
        "seats": _seats(row.plan, db),
        "status": row.status,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "perpetual": row.expires_at is None,
        "phone": row.phone or "",
        "install_id": row.install_id or "",
        "activations": int(row.activations or 0),
        "max_activations": int(row.max_activations or 0),
        "llm_calls": int(row.llm_calls or 0),
        "note": row.note or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "activated_at": row.activated_at.isoformat() if row.activated_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
    }
