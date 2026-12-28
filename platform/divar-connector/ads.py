"""Post Divar ads for the panel: walk the wizard, stop one page before the ad goes live.

Runs where the account's cookies live (this connector today, the customer's laptop after the move), which
is the only reason it exists: the hosted API cannot talk to Divar on the account's behalf.

Four actions, and the line between the last two is the whole point. `prepare` renders every page, uploads
the photos and reports the blockers — unsubmitted, unpaid. `publish` fires the final submit: the ad goes to
Divar, an order is quoted, and **no wallet money has moved yet**, because the price only becomes knowable
at that moment («منتظر پرداخت (۵۹٬۰۰۰ تومان)» on the management page, never on the review page). `pay` is
the action that spends, and it runs only for a row the panel moved to `paying` after a human repeated the
quoted amount and the cost ids back. `refresh` re-reads Divar's state for an ad the panel already believes
it knows, because ads expire and get removed on their side.

Work is inline with chat polling, one job per tick: a walk is a handful of round trips, and Divar answers
a second submit from the same account inside the same minute with error 278012.
"""

from __future__ import annotations

import base64
import logging
import re
from typing import Any

import requests

from api_client import api
from posting import DivarPostClient, Page, SubmitError, UnsupportedValue

log = logging.getLogger("divar-connector.ads")

_DATA_URL = re.compile(r"^data:(image/[a-z0-9+.-]+);base64,(.+)$", re.S | re.I)
MAX_PHOTOS = 8
MAX_STEPS = 10


def _client_for(handle: Any) -> DivarPostClient:
    return DivarPostClient(handle.client.cookies_blob())


def _sync_back(handle: Any, client: DivarPostClient) -> None:
    """Hand the chat session whatever cookies the wizard rotated, so the next persist wins.

    Both clients started from the same pair, but only one jar sees a given Set-Cookie; if this is skipped
    the poller will happily write back the older token and the next send needs a refresh.
    """
    chat = getattr(handle, "client", None)
    if chat is None:
        return
    for name, value in client.session.cookies.get_dict().items():
        chat.session.cookies.set(name=name, value=value, domain=".divar.ir", path="/")


def _photo_items(photos: Any) -> list[Any]:
    return [p for p in (photos or [])[:MAX_PHOTOS] if p]


def _uploaded_paths(photos: Any) -> list[str]:
    out = []
    for item in _photo_items(photos):
        if isinstance(item, dict) and item.get("path"):
            out.append(str(item["path"]))
    return out


def _read_photo(item: Any) -> tuple[str, bytes] | None:
    if isinstance(item, dict):
        item = item.get("url") or item.get("data_url") or ""
    text = str(item or "")
    found = _DATA_URL.match(text.strip())
    if found:
        try:
            return found.group(1), base64.b64decode(found.group(2))
        except (ValueError, TypeError):
            return None
    if text.startswith("http"):
        try:
            got = requests.get(text, timeout=30)
            got.raise_for_status()
            return str(got.headers.get("content-type") or "image/jpeg").split(";")[0], got.content
        except Exception as exc:  # noqa: BLE001
            log.warning("photo download failed: %s", exc)
    return None


def _upload_photos(client: DivarPostClient, photos: Any) -> list[dict[str, str]]:
    """Photos become Divar path tokens once; a row that already carries tokens is not re-uploaded."""
    out: list[dict[str, str]] = []
    for item in _photo_items(photos):
        if isinstance(item, dict) and item.get("path"):
            out.append({"path": str(item["path"]), "photo_url": str(item.get("photo_url") or "")})
            continue
        read = _read_photo(item)
        if not read:
            log.warning("skipping unusable photo %s", str(item)[:48])
            continue
        mime, raw = read
        out.append({"path": client.upload_image(raw, mime=mime), "photo_url": ""})
    return out


def _values(job: dict[str, Any], photo_paths: list[str]) -> dict[str, Any]:
    """One flat map of every key the wizard might ask for; each page keeps only its own fields."""
    contact = job.get("contact") or {}
    lat = float(job.get("latitude") or 0)
    lng = float(job.get("longitude") or 0)
    city = int(job.get("city_id") or 0)
    district = int(job.get("district_id") or 0)
    category = str(job.get("category") or "").strip()
    vals: dict[str, Any] = {
        "Title": str(job.get("title") or ""),
        "Description": str(job.get("description") or ""),
        "Images": list(photo_paths),
        "price": int(job.get("price") or 0),
        "Contact_CallEnabled": bool(contact.get("call_enabled", True)),
        "Contact_ChatEnabled": bool(contact.get("chat_enabled", True)),
        "Contact_CallMethod": str(contact.get("call_method") or "DIRECT_CALL"),
    }
    if contact.get("protected_payment"):
        vals["Contact_ProtectedPayment_Enabled"] = True
    if category:
        # the second key is what pins a category's attribute set to it; Divar echoes it back itself
        vals["Category"] = category
        vals["Category_DefaultsOwner"] = category
    if city:
        vals["Location_CityId"] = city
    if district:
        vals["Location_NeighborhoodId"] = district
    if lat and lng:
        vals["Location_Point"] = {"latitude": lat, "longitude": lng}
    others = [str(x) for x in (job.get("other_places") or []) if str(x)]
    if others:
        vals["Location_OtherPlacesIds"] = others
    for key, value in (job.get("attributes") or {}).items():
        if value not in (None, "", [], {}):
            vals[str(key)] = value
    return vals


def _label(page: Page, key: str) -> str:
    field = page.field(key)
    return (field.title if field and field.title else "") or key


def _empty(value: Any) -> bool:
    if isinstance(value, dict):
        return not (value.get("latitude") and value.get("longitude"))
    return value in (None, "", [], {}, 0)


def _fail(job: dict[str, Any], handle: Any, message: str, code: str = "") -> None:
    text = f"[{code}] {message}" if code else message
    log.info("ad %s: failed — %s", job.get("id"), text[:220])
    try:
        api.complete_ad(str(job.get("id")), account_id=handle.account_id, status="failed",
                        error=text[:1000])
    except Exception as exc:  # noqa: BLE001
        log.warning("ad %s: could not report failure (%s)", job.get("id"), exc)


def prepare(handle: Any, job: dict[str, Any], client: DivarPostClient) -> None:
    """Render every page, upload the photos, leave the ad sitting on the last page unpublished."""
    values = _values(job, [])
    page = client.open()
    photos = _upload_photos(client, job.get("photos"))
    if photos:
        values["Images"] = [p["path"] for p in photos]
    optional: set[str] = set()
    city = int(job.get("city_id") or 0)
    if city and not client.city_districts(city):
        optional.add("Location_NeighborhoodId")
    steps = 0
    reshaped: set[int] = set()
    while not page.is_last and steps < MAX_STEPS:
        steps += 1
        if values.get("Category") and page.field("Category") is not None and page.number not in reshaped:
            # A category adds its own fields to a RE-render of the page and to no other answer. Skipping
            # this step is how a services ad dies on «(تخصص‌ها) حداقل یک مورد باید انتخاب شود»: the submit
            # validates a field the wizard has not shown yet.
            reshaped.add(page.number)
            page = client.reload(page, values)
        missing = [k for k in page.required_keys(optional) if _empty(values.get(k))]
        if missing:
            # Not a failure: the wizard asked something the panel never offered an input for. Report the
            # question with its options and the row comes back here answered. No carry is kept — the
            # re-walk starts from page 0 with the full value set, which is what the operator just edited.
            wants = page.questions(missing)
            log.info("ad %s: page %s asks for %s", job.get("id"), page.number,
                     ", ".join(str(w.get("key")) for w in wants))
            api.complete_ad(str(job["id"]), account_id=handle.account_id, status="needs_input",
                            page=page.number, step_label=page.step_label, needs=wants,
                            blockers=page.error_rows(values) + page.validate(values, optional),
                            photos=photos)
            return
        problems = page.validate(values, optional)
        if problems:
            _fail(job, handle, " | ".join(problems[:4]), code="invalid_values")
            return
        page = client.advance(page, values)
    if not page.is_last:
        _fail(job, handle, f"صفحه‌ها تمام نشدند (پس از {steps} مرحله)", code="walk_incomplete")
        return
    amount, note = page.tariff()
    blockers = page.error_rows(values) + page.validate(values, optional)
    log.info("ad %s: rendered page %s «%s», tariff %s", job.get("id"), page.number,
             page.step_label[:40], amount)
    api.complete_ad(str(job["id"]), account_id=handle.account_id, status="awaiting_confirm",
                    page=page.number, step_label=page.step_label, blockers=blockers,
                    tariff_amount=amount, tariff_note=note, photos=photos,
                    tokens={
                        "carry": page.carry,
                        "carry_signature": page.carry_signature,
                        "form_id": str(page.raw_page.get("form_id") or ""),
                        "raw_page": page.raw,
                    })


def publish(handle: Any, job: dict[str, Any], client: DivarPostClient) -> None:
    """Fire the stored last page — the only line in this connector that makes anything public."""
    tokens = job.get("tokens") or {}
    raw = tokens.get("raw_page")
    if not isinstance(raw, dict) or not (raw.get("page") or {}).get("carry"):
        _fail(job, handle, "برگهٔ بازبینی در دسترس نیست؛ دوباره آماده‌سازی کنید", code="no_carry")
        return
    page = Page(raw)
    if not page.is_last:
        _fail(job, handle, "برگهٔ ذخیره‌شده مرحلهٔ آخر نیست", code="not_final_page")
        return
    confirmed = int(job.get("tariff_amount") or 0)
    if page.tariff()[0] != confirmed:
        _fail(job, handle,
              f"تعرفه از آخرین بازبینی عوض شده ({confirmed} → {page.tariff()[0]} تومان)",
              code="tariff_changed")
        return
    values = _values(job, _uploaded_paths(job.get("photos")))
    done = client.publish(page, values)
    left = {k: v for k, v in tokens.items() if k != "raw_page"}
    left["published"] = True
    post_token = str(done.get("post_token") or "")
    manage = client.manage_token_for(post_token)
    state = client.manage_state(manage)
    owed = int(state.get("toman") or 0)
    cost_ids: list[int] = []
    if manage and (owed or state.get("can_pay")):
        try:
            cost_ids = client.promotion_action(post_token, manage).get("cost_ids") or []
        except SubmitError as exc:
            # A missing quote is no reason to lose the ad: it stays awaiting_payment and a refresh retries.
            log.warning("ad %s: no promotion quote (%s)", job.get("id"), exc)
    report = {
        "account_id": handle.account_id,
        "page": page.number,
        "step_label": page.step_label,
        "post_token": post_token,
        "manage_token": manage,
        "ad_url": str(state.get("ad_url") or ""),
        "divar_state": str(state.get("state") or ""),
        "tariff_amount": owed or confirmed,
        "tariff_note": (str(state.get("state") or "") or page.tariff()[1])[:300],
        "cost_ids": cost_ids,
        "tokens": left,
    }
    if owed or state.get("can_pay"):
        log.info("ad %s: submitted, Divar wants %s T before it goes live", job.get("id"), owed)
        api.complete_ad(str(job["id"]), status="awaiting_payment", **report)
    else:
        log.info("ad %s: published (post token %s, nothing owed)", job.get("id"),
                 "set" if post_token else "absent")
        api.complete_ad(str(job["id"]), status="published", **report)


def _refuse(job: dict[str, Any], handle: Any, status: str, message: str, code: str) -> None:
    """Report a refusal without pretending the ad stopped existing.

    A payment the wallet cannot cover, or a quote that moved, still leaves a payable ad with a live order
    behind. Marking it `failed` would cost the operator the order id and make the ad impossible to finish,
    so this repeats the row's own values back and only changes the words.
    """
    log.info("ad %s: refused (%s) — %s", job.get("id"), code, message[:160])
    cost_ids = [int(c) for c in (job.get("cost_ids") or [])]
    api.complete_ad(str(job.get("id")), account_id=handle.account_id, status=status,
                    manage_token=str(job.get("manage_token") or ""),
                    post_token=str(job.get("post_token") or ""),
                    order_id=str(job.get("order_id") or ""),
                    cost_ids=cost_ids or None,
                    tariff_amount=int(job.get("tariff_amount") or 0),
                    error=f"[{code}] {message}"[:1000])


def pay(handle: Any, job: dict[str, Any], client: DivarPostClient) -> None:
    """Settle the order Divar quoted for this ad. The only function here that spends money.

    What is re-checked comes from Divar, not from our row, because the row is a memory and the wallet is
    real: the quoted amount, the cost ids the panel echoed, and whether an order was already opened.
    `/start` mints a fresh order on every call, so a stored id is reused and never re-minted.
    """
    post_token = str(job.get("post_token") or "")
    manage = str(job.get("manage_token") or "") or client.manage_token_for(post_token)
    order_id = str(job.get("order_id") or "")
    cost_ids = [int(c) for c in (job.get("cost_ids") or [])]
    wanted = int(job.get("tariff_amount") or 0)
    if not (post_token and manage):
        _refuse(job, handle, "awaiting_payment",
                "نشانۀ مدیریت آگهی در دسترس نیست؛ اول «بازخوانی» را بزنید", "no_manage_token")
        return
    state = client.manage_state(manage)
    now = int(state.get("toman") or 0)
    if now and wanted and now != wanted:
        _refuse(job, handle, "awaiting_payment",
                f"مبلغ در دیوار عوض شده ({wanted} → {now} تومان)", "tariff_changed")
        return
    if not state.get("can_pay") and not now and not order_id:
        # Nothing owed after all: a free ad Divar accepted, or one paid outside our panel.
        log.info("ad %s: nothing owed, marking published", job.get("id"))
        api.complete_ad(str(job["id"]), account_id=handle.account_id, status="published",
                        manage_token=manage, post_token=post_token,
                        ad_url=str(state.get("ad_url") or ""), divar_state=str(state.get("state") or ""))
        return
    if not cost_ids:
        _refuse(job, handle, "awaiting_payment",
                "دیوار هنوز هزینهٔ این آگهی را اعلام نکرده است؛ «بازخوانی» را بزنید", "no_cost")
        return
    try:
        if not order_id:
            action = client.promotion_action(post_token, manage)
            quoted = [int(c) for c in (action.get("cost_ids") or [])]
            if quoted and quoted != cost_ids:
                _refuse(job, handle, "awaiting_payment",
                        f"هزینهٔ اعلامی دیوار عوض شده ({cost_ids} → {quoted})", "cost_changed")
                return
            order_id = client.start_order(action["path"], action["envelope"])
            # Written before the charge: if this process dies here, the retry pays this order instead of
            # opening a second one.
            api.complete_ad(str(job["id"]), account_id=handle.account_id, status="paying",
                            order_id=order_id, manage_token=manage, post_token=post_token,
                            cost_ids=cost_ids, tariff_amount=wanted)
        short = client.payment_flow(order_id)
        if short:
            _refuse(job, handle, "awaiting_payment", short, "wallet_short")
            return
        client.direct_pay(order_id)
    except SubmitError as exc:
        # The order still exists and is still payable, so the row stays put: a failed payment is not a
        # failed ad, and dropping the order id would make the ad unpurchasable.
        log.warning("ad %s: payment refused (%s) — kept awaiting_payment", job.get("id"), exc.code)
        _refuse(job, handle, "awaiting_payment", str(exc), exc.code or "pay_failed")
        return
    after = client.manage_state(manage)
    log.info("ad %s: paid %s T, divar says %s", job.get("id"), wanted, after.get("state") or "?")
    api.complete_ad(str(job["id"]), account_id=handle.account_id, status="published",
                    manage_token=manage, post_token=post_token, order_id=order_id, cost_ids=cost_ids,
                    paid_toman=wanted, ad_url=str(after.get("ad_url") or ""),
                    divar_state=str(after.get("state") or ""),
                    tariff_amount=int(after.get("toman") or 0) or wanted)


_LIVE_WORDS = ("منتشر", "در انتظار بازبینی", "فعال")
_DEAD_WORDS = ("منقضی", "حذف", "توقف", "رد شده", "ناموفق")


def refresh(handle: Any, job: dict[str, Any], client: DivarPostClient) -> None:
    """Re-read the management page and let Divar correct us.

    Ads expire, get withdrawn, or turn out to still be unpaid. The panel cannot learn that from its own
    row, and a stale `published` is worse than no state: it is what an operator calls a customer about.
    """
    manage = str(job.get("manage_token") or "") or client.manage_token_for(str(job.get("post_token") or ""))
    current = str(job.get("status") or "") or "published"
    if not manage:
        _refuse(job, handle, current, "این آگهی نشانهٔ مدیریت ندارد؛ احتمالاً هرگز ثبت نشده است",
                "no_manage_token")
        return
    state = client.manage_state(manage)
    label = str(state.get("state") or "")
    if not label:
        _refuse(job, handle, current, "دیوار وضعیت این آگهی را اعلام نکرد", "state_unreadable")
        return
    if any(w in label for w in _DEAD_WORDS):
        status = "archived"
    elif state.get("can_pay") or state.get("toman"):
        status = "awaiting_payment"
    elif any(w in label for w in _LIVE_WORDS):
        status = "published"
    else:
        status = current if current in ("published", "awaiting_payment", "awaiting_confirm") else "published"
    cost_ids = [int(c) for c in (job.get("cost_ids") or [])]
    if status == "awaiting_payment" and not cost_ids:
        try:
            cost_ids = client.promotion_action(str(job.get("post_token") or ""), manage).get("cost_ids") or []
        except SubmitError as exc:
            log.info("ad %s: refresh found no quote (%s)", job.get("id"), exc)
    log.info("ad %s: divar state %r → %s", job.get("id"), label[:28], status)
    api.complete_ad(str(job["id"]), account_id=handle.account_id, status=status,
                    manage_token=manage, divar_state=label, ad_url=str(state.get("ad_url") or ""),
                    tariff_amount=int(state.get("toman") or 0) or int(job.get("tariff_amount") or 0),
                    cost_ids=cost_ids or None)


def tick(handle: Any) -> None:
    """Claim and run at most one ad for this account."""
    if not getattr(handle, "connected", False) or getattr(handle, "client", None) is None:
        return
    try:
        jobs = api.claim_ads(handle.account_id, limit=1)
    except Exception as exc:  # noqa: BLE001
        log.warning("claim_ads: %s", exc)
        return
    for job in jobs:
        client = _client_for(handle)
        action = str(job.get("action") or "")
        try:
            if action == "publish":
                publish(handle, job, client)
            elif action == "pay":
                pay(handle, job, client)
            elif action == "refresh":
                refresh(handle, job, client)
            else:
                prepare(handle, job, client)
        except SubmitError as exc:
            _fail(job, handle, str(exc), code=exc.code or str(exc.status or ""))
        except UnsupportedValue as exc:
            _fail(job, handle, str(exc), code="unsupported_field")
        except Exception as exc:  # noqa: BLE001
            log.exception("ad %s crashed", job.get("id"))
            _fail(job, handle, f"{type(exc).__name__}: {exc}", code="connector_error")
        finally:
            _sync_back(handle, client)
            try:
                handle.persist_cookies()
            except Exception:  # noqa: BLE001
                pass
