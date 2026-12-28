"""Panel API for Divar ads: an intent row, never a direct call to Divar.

The submit wizard is three stateful renders and the cookies that can make them belong to a connector
process — not to this request. So the panel writes what it wants published, a connector walks the wizard
and stops one page short, and only an explicit `publish` lets the last submit through.

Nothing here reads or returns `tokens_json`: it holds Divar's carry and form/draft ids, which are the
session-scoped state that lets someone act as the account.
"""

from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, require_roles
from app.models import ChannelAccount, ChannelType, DivarAd, DivarAdStatus, MemberRole
from app.schemas import (
    DivarAdCreateIn,
    DivarAdOut,
    DivarAdPayIn,
    DivarAdPublishIn,
    DivarAdUpdateIn,
)

router = APIRouter(prefix="/divar/ads", tags=["divar-ads"])

# Rows the operator may still change; after that the connector owns them.
# `needs_input` is editable on purpose: it is the connector asking the operator a question.
_EDITABLE = {
    DivarAdStatus.queued,
    DivarAdStatus.failed,
    DivarAdStatus.needs_input,
    DivarAdStatus.awaiting_confirm,
}


def _dump(value: object) -> str:
    return json.dumps(value if value is not None else [], ensure_ascii=False)


def _load(raw: str, fallback):
    """Read a JSON column as the shape its reader expects.

    A row whose column holds the other JSON container (a list where the schema wants a map) used to raise
    inside pydantic and take the whole ad list down with it — one poisoned row, blank panel. Degrading to the
    fallback keeps the list open, which is the only place an operator can see what went wrong.
    """
    try:
        got = json.loads(raw or "")
    except (TypeError, ValueError):
        return fallback
    if got in ("", None) or not isinstance(got, type(fallback)):
        return fallback
    return got


def _out(row: DivarAd) -> DivarAdOut:
    return DivarAdOut(
        id=row.id,
        account_id=row.account_id,
        status=row.status.value if isinstance(row.status, DivarAdStatus) else str(row.status),
        title=row.title or "",
        description=row.description or "",
        category=row.category or "",
        price=int(row.price or 0),
        city_id=int(row.city_id or 0),
        district_id=int(row.district_id or 0),
        latitude=float(row.latitude or 0),
        longitude=float(row.longitude or 0),
        attributes=_load(row.attributes_json, {}),
        photos=_load(row.photos_json, []),
        other_places=_load(row.other_places_json, []),
        contact=_load(row.contact_json, {}),
        page=int(row.page or 0),
        step_label=row.step_label or "",
        blockers=_load(row.blockers_json, []),
        tariff_amount=int(row.tariff_amount or 0),
        tariff_note=row.tariff_note or "",
        post_token=row.post_token or "",
        manage_token=row.manage_token or "",
        ad_url=row.ad_url or "",
        divar_state=row.divar_state or "",
        state_checked_at=row.state_checked_at,
        paid_toman=int(row.paid_toman or 0),
        paid_at=row.paid_at,
        needs=_load(row.needs_json, []),
        cost_ids=_load(row.cost_ids_json, []),
        error=row.error or "",
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _account(db: Session, org_id: str, account_id: str) -> ChannelAccount:
    acc = (
        db.query(ChannelAccount)
        .filter(ChannelAccount.id == account_id, ChannelAccount.org_id == org_id)
        .first()
    )
    if not acc:
        raise HTTPException(status_code=404, detail="اکانت کانال یافت نشد")
    if acc.channel != ChannelType.divar or (acc.connector_type or "") != "divar_api":
        raise HTTPException(status_code=400, detail="این کانال دیوار نیست")
    return acc


def _get(db: Session, auth: AuthContext, ad_id: str) -> DivarAd:
    row = db.get(DivarAd, ad_id)
    if not row or row.org_id != auth.org.id:
        raise HTTPException(status_code=404, detail="آگهی یافت نشد")
    return row


@router.get("", response_model=list[DivarAdOut])
def list_ads(
    account_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    q = db.query(DivarAd).filter(DivarAd.org_id == auth.org.id)
    if account_id:
        q = q.filter(DivarAd.account_id == account_id)
    if status:
        try:
            wanted = DivarAdStatus(status)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"وضعیت ناشناخته: {status}")
        q = q.filter(DivarAd.status == wanted)
    rows = q.order_by(DivarAd.created_at.desc()).limit(max(1, min(limit, 200))).all()
    return [_out(r) for r in rows]


@router.post("", response_model=DivarAdOut)
def create_ad(
    body: DivarAdCreateIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    acc = _account(db, auth.org.id, body.account_id)
    row = DivarAd(
        org_id=auth.org.id,
        account_id=acc.id,
        created_by_id=getattr(auth.user, "id", None) or "",
        title=body.title.strip(),
        description=body.description.strip(),
        category=body.category.strip(),
        price=max(0, int(body.price or 0)),
        city_id=int(body.city_id or 0),
        district_id=int(body.district_id or 0),
        latitude=float(body.latitude or 0),
        longitude=float(body.longitude or 0),
        attributes_json=_dump(body.attributes),
        photos_json=_dump([p for p in body.photos if p]),
        other_places_json=_dump([str(p) for p in body.other_places if str(p)]),
        contact_json=_dump(
            {
                "call_enabled": body.call_enabled,
                "chat_enabled": body.chat_enabled,
                "call_method": body.call_method,
                "protected_payment": body.protected_payment,
            }
        ),
        status=DivarAdStatus.queued,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _out(row)


@router.get("/{ad_id}", response_model=DivarAdOut)
def get_ad(
    ad_id: str,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    return _out(_get(db, auth, ad_id))


@router.patch("/{ad_id}", response_model=DivarAdOut)
def update_ad(
    ad_id: str,
    body: DivarAdUpdateIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Edit an intent. Changing anything on a rendered row sends it back to the connector, because the
    carry it holds describes the values Divar was shown.

    A new category also voids the attributes unless the caller sends a set with it: the keys come from the
    old category's step-2 render, and replaying «متراژ» onto a services ad is a guaranteed rejection."""
    row = _get(db, auth, ad_id)
    if row.status not in _EDITABLE:
        raise HTTPException(status_code=409, detail="این آگهی در حال پردازش است")
    data = body.model_dump(exclude_unset=True)
    was_category = row.category
    for field in ("title", "description", "category", "price", "city_id", "district_id",
                  "latitude", "longitude"):
        if field in data and data[field] is not None:
            setattr(row, field, data[field])
    for field, attr in (("attributes", "attributes_json"), ("photos", "photos_json"),
                        ("other_places", "other_places_json")):
        if field in data and data[field] is not None:
            setattr(row, attr, _dump(data[field]))
    if was_category and row.category != was_category and "attributes" not in data:
        row.attributes_json = "{}"
    if data.get("contact") is not None:
        row.contact_json = _dump(data["contact"])
    if row.status != DivarAdStatus.queued:
        row.status = DivarAdStatus.queued
        row.page = 0
        row.step_label = ""
        row.blockers_json = ""
        row.tariff_amount = 0
        row.tariff_note = ""
        row.tokens_json = ""
        row.needs_json = ""
        row.error = ""
    row.claimed_by = None
    row.claimed_at = None
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    return _out(row)


@router.post("/{ad_id}/cancel", response_model=DivarAdOut)
def cancel_ad(
    ad_id: str,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Drop the intent. A row that already reached Divar is NOT withdrawn — archiving a live ad is the
    management screen's job (POST /v8/post-management/delete), and mixing the two would let a click in
    our panel delete an ad the operator meant to keep."""
    row = _get(db, auth, ad_id)
    if row.status in (DivarAdStatus.published, DivarAdStatus.publishing, DivarAdStatus.paying):
        raise HTTPException(status_code=409, detail="این آگهی ثبت شده است؛ لغو نمی‌شود")
    # awaiting_payment IS cancellable: it means "we will not pay", and an unpaid ad on Divar expires by
    # itself. Withdrawing a live one is the management screen's job, not this button's.
    row.status = DivarAdStatus.cancelled
    row.claimed_by = None
    row.claimed_at = None
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    return _out(row)


@router.post("/{ad_id}/pay", response_model=DivarAdOut)
def pay_ad(
    ad_id: str,
    body: DivarAdPayIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Release the payment chain. This is the click that spends money, and it is irreversible.

    Three echoes rather than one because the row's numbers are a memory: `tariff_amount` and `cost_ids`
    must still be what the operator was shown, and the connector re-reads the management page before it
    charges, so a price that moved between the two is caught twice.
    """
    row = _get(db, auth, ad_id)
    if row.status != DivarAdStatus.awaiting_payment:
        raise HTTPException(status_code=409, detail="این آگهی در انتظار پرداخت نیست")
    if not row.post_token or not row.manage_token:
        raise HTTPException(status_code=409, detail="نشانهٔ آگهی کامل نیست؛ اول بازخوانی کنید")
    stored = [int(c) for c in _load(row.cost_ids_json, [])]
    if not stored:
        raise HTTPException(status_code=409, detail="دیوار هنوز هزینهٔ این آگهی را اعلام نکرده است")
    if not body.confirm:
        raise HTTPException(status_code=409, detail="تأیید کنید که مبلغ از کیف‌پول کسر می‌شود")
    if int(body.tariff_amount or 0) != int(row.tariff_amount or 0):
        raise HTTPException(status_code=409, detail="مبلغ تغییر کرده است؛ دوباره بازبینی کنید")
    if sorted(int(c) for c in body.cost_ids or []) != sorted(stored):
        raise HTTPException(status_code=409, detail="هزینهٔ اعلامی دیوار عوض شده است؛ دوباره بازبینی کنید")
    row.status = DivarAdStatus.paying
    row.claimed_by = None
    row.claimed_at = None
    row.error = ""
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    return _out(row)


@router.post("/{ad_id}/refresh", response_model=DivarAdOut)
def refresh_ad(
    ad_id: str,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Ask a connector to re-read Divar's own state for this ad. Free, and the only honest verb for a row
    that is already out of our hands: ads expire, get withdrawn, or turn out still to be unpaid.
    """
    row = _get(db, auth, ad_id)
    if row.status in (DivarAdStatus.preparing, DivarAdStatus.publishing, DivarAdStatus.paying):
        raise HTTPException(status_code=409, detail="آگهی همین حالا در دست کانکتور است")
    if not (row.post_token or row.manage_token):
        raise HTTPException(status_code=409, detail="این آگهی به دیوار نرفته است که بخواهیم وضعیتش را بخوانیم")
    row.intent = "refresh"
    row.intent_at = datetime.utcnow()
    row.claimed_by = None
    row.claimed_at = None
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    return _out(row)


@router.post("/{ad_id}/publish", response_model=DivarAdOut)
def publish_ad(
    ad_id: str,
    body: DivarAdPublishIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Hand the last submit to a connector.

    Two gates, both deliberate. The row must have been rendered first — the connector has to hold a
    carry, and only it can talk to Divar with the account's session. And the caller must repeat the
    tariff the render reported: the number the operator saw is the number they are agreeing to, and a
    tariff that moved underneath them (a second city voids the free quota, 288 000 T on the live test)
    makes this call fail instead of spending money nobody looked at.
    """
    row = _get(db, auth, ad_id)
    if row.status != DivarAdStatus.awaiting_confirm:
        raise HTTPException(status_code=409, detail="آگهی هنوز برای بازبینی آماده نشده است")
    if not _load(row.tokens_json, {}).get("carry"):
        raise HTTPException(status_code=409, detail="محوال ارسال (carry) در دسترس نیست")
    if not body.confirm:
        raise HTTPException(status_code=409, detail="تأیید کنید که آگهی منتشر می‌شود")
    if int(body.tariff_amount or 0) != int(row.tariff_amount or 0):
        raise HTTPException(
            status_code=409,
            detail="تعرفهٔ آگهی تغییر کرده است؛ دوباره بازبینی کنید",
        )
    row.status = DivarAdStatus.publishing
    row.claimed_by = None
    row.claimed_at = None
    row.error = ""
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    return _out(row)
