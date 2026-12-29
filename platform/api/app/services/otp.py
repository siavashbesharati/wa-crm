"""OTP challenge helpers (shared by business + super-admin)."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta

from fastapi import HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import OtpChallenge
from app.services.sms import send_otp

logger = logging.getLogger("otp")

# Counted from rows we actually created, so a restart cannot reset a budget. A phone gets a few
# codes honestly (expiry, a mistyped digit); one carrier-NAT address may serve many customers.
PHONE_HOURLY_CAP = 4
PHONE_DAILY_CAP = 12
IP_HOURLY_CAP = 25
IP_DAILY_CAP = 80


def generate_otp_code(length: int = 6) -> str:
    return f"{secrets.randbelow(10**length):0{length}d}"


def request_ip(request: Request | None) -> str:
    """Caller address. nginx sets X-Real-IP from the socket, so it beats a forgeable XFF chain."""
    if request is None:
        return ""
    real = (request.headers.get("x-real-ip") or "").strip()
    if real:
        return real
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else ""


def _sends_since(db: Session, *, phone: str = "", ip: str = "", minutes: int) -> int:
    since = datetime.utcnow() - timedelta(minutes=minutes)
    q = db.query(func.count(OtpChallenge.id)).filter(OtpChallenge.created_at >= since)
    if phone:
        q = q.filter(OtpChallenge.phone == phone)
    if ip:
        q = q.filter(OtpChallenge.ip == ip)
    return int(q.scalar() or 0)


def guard_send_quota(db: Session, phone: str, ip: str) -> None:
    """Refuse to buy another SMS once this phone or this address has spent its budget."""
    # Without a phone the filters below would count every send on the server, not one budget.
    if phone and (
        _sends_since(db, phone=phone, minutes=60) >= PHONE_HOURLY_CAP
        or _sends_since(db, phone=phone, minutes=24 * 60) >= PHONE_DAILY_CAP
    ):
        logger.warning("otp send budget exhausted for a phone, ip=%s", ip or "unknown")
        raise HTTPException(
            status_code=429,
            detail="درخواست کد برای این شماره بیش از حد مجاز است؛ حدود یک ساعت دیگر دوباره تلاش کنید",
        )
    if ip and (
        _sends_since(db, ip=ip, minutes=60) >= IP_HOURLY_CAP
        or _sends_since(db, ip=ip, minutes=24 * 60) >= IP_DAILY_CAP
    ):
        logger.warning("otp send budget exhausted for an address, ip=%s", ip)
        raise HTTPException(
            status_code=429,
            detail="تعداد درخواست‌ها از این اتصال بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید",
        )


def issue_otp(
    db: Session, phone: str, *, ttl_minutes: int = 5, client_ip: str = ""
) -> None:
    """Create challenge and send SMS. Does not return the code to the client."""
    recent = (
        db.query(OtpChallenge)
        .filter(
            OtpChallenge.phone == phone,
            OtpChallenge.created_at >= datetime.utcnow() - timedelta(seconds=55),
        )
        .order_by(OtpChallenge.created_at.desc())
        .first()
    )
    if recent and not recent.consumed:
        raise HTTPException(
            status_code=429,
            detail="کد قبلی هنوز معتبر است — کمی صبر کنید و دوباره تلاش کنید",
        )

    guard_send_quota(db, phone, client_ip)

    code = generate_otp_code(6)
    challenge = OtpChallenge(
        phone=phone,
        code=code,
        expires_at=datetime.utcnow() + timedelta(minutes=ttl_minutes),
        ip=(client_ip or "")[:45],
    )
    db.add(challenge)
    db.commit()
    try:
        send_otp(phone, code, db=db)
    except Exception:
        # Allow retry with a new code
        challenge.consumed = True
        db.add(challenge)
        db.commit()
        raise


def consume_otp(db: Session, phone: str, code: str) -> None:
    challenge = (
        db.query(OtpChallenge)
        .filter(
            OtpChallenge.phone == phone,
            OtpChallenge.consumed.is_(False),
            OtpChallenge.expires_at >= datetime.utcnow(),
        )
        .order_by(OtpChallenge.created_at.desc())
        .first()
    )
    if not challenge or challenge.code != code.strip():
        raise HTTPException(status_code=400, detail="کد تأیید نادرست است")
    challenge.consumed = True
    db.add(challenge)
