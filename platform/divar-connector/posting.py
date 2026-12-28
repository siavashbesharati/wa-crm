"""Divar submit protocol — turning panel content into an ad, page by page.

Every shape here was read out of a live response on 2026-12-28 (see divarref/DIVAR_POST_API.md §3, §4,
§13). Nothing is hand-written from assumption: a page's fields, their validators and their option values
all come from the server, so this module reads them and builds the envelope each field asks for.

Two boundaries are deliberate, not unfinished work:

* **This does not publish.** The verb that makes an ad live has never been observed, and it can spend
  wallet money and put a real ad on the market. `advance()` walks the wizard and stops.
* **No call here is read-only.** On Divar a page render allocates or mutates a draft server-side, which
  is why the periodic poller stays on the chat endpoints and none of this belongs in `main.py`'s loop.
  Everything below runs from an explicit operator action.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from chat_client import API, DivarChatClient

log = logging.getLogger("divar-connector.post")

SUBMIT = f"{API}/v8/submit-v2"
# The submit engine is version-gated by this header; the chat endpoints do not send it. Divar is
# already showing this account a «نیازمند به‌روزرسانی» banner, so treat the constant as perishable.
API_VERSION = "8129"
PERSONAL: dict[str, Any] = {"business_type": "PERSONAL"}


class SubmitError(RuntimeError):
    """Divar refused the page. `message` is Divar's own text whenever it sent one."""

    def __init__(self, message: str, *, code: str = "", status: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class Submitted(RuntimeError):
    """The wizard ended: the answer is not a page, it is a post.

    Raised instead of parsed because a published ad is not a value any caller should receive by
    accident. `post_token` and `action` carry what Divar sent back (the action points at the payment
    page for the new post).
    """

    def __init__(self, post_token: str = "", action: dict[str, Any] | None = None) -> None:
        super().__init__("آخرین مرحله ارسال شد: آگهی ثبت شد و پاسخ صفحه نیست")
        self.post_token = post_token
        self.action = action or {}


class UnsupportedValue(Exception):
    """A field type whose payload shape we have not seen from Divar yet.

    Inventing one is the worst option: an unknown oneof key is accepted and silently dropped, so the
    field stays empty and the wizard refuses to advance with a message about a different field.
    """

    def __init__(self, key: str, ftype: str) -> None:
        super().__init__(f"{key}: no observed payload shape for field type '{ftype}'")
        self.key = key
        self.ftype = ftype


def _str(v: Any) -> dict[str, Any]:
    return {"str": {"value": "" if v is None else str(v)}}


def _repeated_string(v: Any) -> dict[str, Any]:
    items = v if isinstance(v, (list, tuple)) else [v]
    return {"repeated_string": {"value": [str(x) for x in items if x not in (None, "")]}}


def _integer(v: Any) -> dict[str, Any]:
    return {"integer": {"value": int(v)}}


def _boolean(v: Any) -> dict[str, Any]:
    return {"boolean": {"value": bool(v)}}


def _point(v: Any) -> dict[str, Any]:
    lat = v.get("latitude") if isinstance(v, dict) else None
    lng = v.get("longitude") if isinstance(v, dict) else None
    if lat is None or lng is None:
        raise ValueError("a point needs {latitude, longitude}")
    return {"point": {"value": {"latitude": float(lat), "longitude": float(lng)}}}


# Keyed by the `field.type` the server puts on each input.
BUILDERS = {
    "str": _str,
    "repeated_string": _repeated_string,
    "integer": _integer,
    "boolean": _boolean,
    "point": _point,
}


class Field:
    """One input on the current page, as the server described it."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.raw = data
        f = data.get("field") or data.get("string_field") or {}
        self.key = str(f.get("key") or "")
        self.ftype = str(f.get("type") or "")
        self.wtype = str(data.get("widget_type") or "")
        self.title = str(data.get("title") or "")
        self.default = (f.get("default") if isinstance(f.get("default"), str) else None) or ""
        self.validators = f.get("validators") if isinstance(f.get("validators"), dict) else {}
        self.options = [
            {"value": str(o.get("value", "")), "display": str(o.get("display", ""))}
            for o in (data.get("options") or [])
            if isinstance(o, dict)
        ]
        self.upload_url = str(data.get("upload_url") or "")
        # I_SELECT_CATEGORY_V2_ROW ships its whole tree inline, so the panel needs no extra call.
        self.tree = data.get("categories") if isinstance(data.get("categories"), dict) else None
        self.required = self._read_required()
        self.min_length = self._read_min_length()
        self.max_length = self._read_max_length()
        self.allowed: list[str] | None = self._read_allowed()
        # I_SELECT_MAP_LOCATION_V2 has no field of its own: it is five independent keys, each
        # wrapped in its own {field: …} object.
        self.subfields = [
            Field({**data[key], "widget_type": self.wtype})
            for key in (
                "approximate_location_field_data",
                "exact_location_field_data",
                "city_field_data",
                "neighbourhood_field_data",
                "street_field_data",
            )
            if isinstance(data.get(key), dict)
        ]
        if self.subfields:
            self.required = any(sf.required for sf in self.subfields)
            # The map's own widget asks for nothing but the point, yet a submit without the district
            # id is refused: «لطفا محله را دقیق تر انتخاب کنید». A point inside a neighbourhood is
            # only accepted together with that neighbourhood, so require the pair.
            if any(sf.key == "Location_Point" and sf.required for sf in self.subfields):
                for sf in self.subfields:
                    if sf.key == "Location_NeighborhoodId":
                        sf.required = True

    def _each_validator(self):
        for group in self.validators.values():
            for rule in group if isinstance(group, list) else []:
                if isinstance(rule, dict):
                    yield rule

    def _rule(self, kind: str) -> dict[str, Any]:
        for rule in self._each_validator():
            if kind in rule and isinstance(rule.get(kind), dict):
                return rule[kind]
        return {}

    def message(self, kind: str) -> str:
        """Divar's own error string for a rule, so our prompts are worded exactly like theirs."""
        return str(((self._rule(kind) or {}).get("err") or {}).get("message") or "")

    def _read_required(self) -> bool:
        if not self.validators:
            return False
        for rule in self._each_validator():
            if "required" in rule:
                return True
            # Any min_length — on a string or on an item count — means the field cannot be left empty.
            ml = rule.get("min_length")
            if isinstance(ml, dict) and _as_int(ml.get("min")) >= 1:
                return True
        return False

    def _read_min_length(self) -> int:
        return _as_int(self._rule("min_length").get("min"))

    def _read_max_length(self) -> int:
        return _as_int(self._rule("max_length").get("max"))

    def _read_allowed(self) -> list[str] | None:
        contain = self._rule("contain")
        if isinstance(contain.get("values"), list):
            return [str(v) for v in contain["values"]]
        return None

    def category_paths(self) -> list[tuple[str, str]]:
        """Leaf slugs with their Persian breadcrumb, from the tree this page shipped inline."""
        out: list[tuple[str, str]] = []

        def walk(node: dict[str, Any], trail: list[str]) -> None:
            d = node.get("data") or {}
            value, display = str(d.get("value") or ""), str(d.get("display") or "")
            here = trail + [display] if display else trail
            kids = [c for c in (node.get("children") or []) if isinstance(c, dict)]
            if value and not kids:
                out.append((value, " › ".join(here)))
            for kid in kids:
                walk(kid, here)

        if isinstance(self.tree, dict):
            walk(self.tree, [])
        return out

    def build(self, value: Any) -> dict[str, Any]:
        builder = BUILDERS.get(self.ftype)
        if builder is None:
            raise UnsupportedValue(self.key or self.wtype, self.ftype)
        return builder(value)

    def check(self, value: Any) -> list[str]:
        """Local answer to Divar's own validators, in Divar's own wording where it gave us one."""
        label = self.title or self.key
        problems: list[str] = []
        if value is None or value == "" or value == []:
            if self.required:
                problems.append(self.message("required") or self.message("min_length") or f"«{label}» الزامی است")
            return problems
        if self.ftype == "repeated_string":
            items = value if isinstance(value, (list, tuple)) else [value]
            if self.max_length and len(items) > self.max_length:
                problems.append(self.message("max_length") or f"«{label}» حداکثر {self.max_length} مورد")
        if self.ftype == "str":
            text = str(value)
            if self.min_length and len(text) < self.min_length:
                problems.append(self.message("min_length") or f"«{label}» حداقل {self.min_length} حرف")
            if self.max_length and len(text) > self.max_length:
                problems.append(self.message("max_length") or f"«{label}» حداکثر {self.max_length} حرف")
        if self.ftype == "point":
            pt = value if isinstance(value, dict) else {}
            missing = [k for k in ("latitude", "longitude") if _as_float(pt.get(k)) is None]
            if missing:
                problems.append(self.message("required") or f"«{label}» مختصات کامل نیست")
        if self.allowed is not None:
            wanted = value if isinstance(value, (list, tuple)) else [value]
            for w in wanted:
                if str(w) not in self.allowed:
                    problems.append(
                        self.message("contain")
                        or f"«{label}» لطفا مقدار معتبر وارد کنید — مجاز: {', '.join(self.allowed)}"
                    )
        return problems

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Field {self.key or self.wtype} type={self.ftype or '-'} required={self.required}>"


_FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٬", "0123456789,")


def _texts(node: Any) -> list[str]:
    """Every string on a render — the price of some categories is prose, not a row we can enumerate."""
    out: list[str] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
        elif isinstance(cur, str):
            out.append(cur)
    return out


def _money(text: Any) -> int:
    """Divar writes prices with Persian digits and thousands separators; free is the word «رایگان»."""
    t = str(text or "").translate(_FA_DIGITS).replace(",", "")
    if "رایگان" in t or "free" in t.lower():
        return 0
    if "تومان" not in t and "ریال" not in t:
        return 0
    head = t.split("تومان")[0] if "تومان" in t else t.split("ریال")[0]
    nums = re.findall(r"\d+", head)
    return int(nums[-1]) if nums else 0


def _as_float(raw: Any) -> float | None:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _as_int(raw: Any) -> int:
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        return 0


class Page:
    """A rendered wizard step: the fields it asked for and the state token for the next one."""

    def __init__(self, body: dict[str, Any]) -> None:
        self.raw = body
        page = body.get("page") or {}
        self.raw_page = page
        self.number = int(page.get("page") or 0)
        self.title = str(page.get("title") or "")
        self.carry = str(page.get("carry") or "")
        self.carry_signature = str(page.get("carry_signature") or "")
        self.fields: list[Field] = []
        self.step_label = ""
        button = page.get("submit_button")
        self.submit_label = str(button.get("label") or "") if isinstance(button, dict) else ""
        for node in _widgets(page):
            wt = str(node.get("widget_type") or "")
            data = node.get("data") if isinstance(node.get("data"), dict) else {}
            if wt == "STEP_INDICATOR_ROW":
                self.step_label = str(data.get("text") or "")
            if wt == "I_SELECT_MAP_LOCATION_V2":
                self.fields.append(Field({**data, "widget_type": wt}))
            elif isinstance(data.get("field"), dict) or isinstance(data.get("string_field"), dict):
                self.fields.append(Field({**data, "widget_type": wt}))

    @property
    def total_steps(self) -> int:
        # The step indicator is Persian text («صفحهٔ ۲ از ۳: …»), so read it rather than assume a number.
        digits = str(self.step_label).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
        found = re.search(r"(\d+)\s*(?:از|of)\s*(\d+)", digits)
        return int(found.group(2)) if found else 0

    def field(self, key: str) -> Field | None:
        for f in self.fields:
            if f.key == key:
                return f
            for sf in f.subfields:
                if sf.key == key:
                    return sf
        return None

    @property
    def inputs(self) -> list[Field]:
        return [f for f in self.fields if f.key or f.subfields]

    def required_keys(self, optional: set[str] | None = None) -> list[str]:
        """Keys the page asks for, minus the ones this ad's location cannot answer.

        `optional` exists because a required flag is not the same statement as a required value: the map
        widget marks Location_NeighborhoodId required for every city, and a city with no districts has
        none to send. The submit is what decides, and it does not ask.
        """
        skip = optional or set()
        out: list[str] = []
        for f in self.inputs:
            if f.subfields:
                out += [sf.key for sf in f.subfields if sf.required and sf.key not in skip]
            elif f.required and f.key not in skip:
                out.append(f.key)
        return out

    def blockers(self) -> list[str]:
        """Required fields we still cannot express, so the operator sees it before a call fails."""
        out: list[str] = []
        for f in self.inputs:
            for sub in (f.subfields or [f]):
                if sub.required and sub.ftype not in BUILDERS:
                    out.append(f"{sub.key} ({sub.ftype or sub.wtype})")
        return out

    def validate(self, values: dict[str, Any], optional: set[str] | None = None) -> list[str]:
        problems: list[str] = []
        for k in self.required_keys(optional):
            if k in values:
                continue  # present-but-empty is check()'s job, so the message is not said twice
            f = self.field(k)
            problems.append((f.message("required") if f else "") or f"«{f.title or k if f else k}» الزامی است")
        for k, v in values.items():
            f = self.field(k)
            if f is not None:
                problems += f.check(v)
        return problems

    def build(self, values: dict[str, Any]) -> dict[str, Any]:
        """Panel values → the envelope shape Divar expects, skipping keys this page does not have."""
        out: dict[str, Any] = {}
        for key, value in values.items():
            if value is None:
                continue
            f = self.field(key)
            if f is None:
                log.debug("ignoring %s: not a field on page %s", key, self.number)
                continue
            out[key] = f.build(value)
        return out

    def tariff(self) -> tuple[int, str]:
        """What this page says publishing costs, in toman, plus the line that explains it.

        The last page prices an ad two different ways and only one of them is a row we can enumerate.
        City lines come as `STATEFUL_ROW` («انتشار در شهر تهران — رایگان») and their values sum, but a
        services ad in a small city is priced in free text («منتظر پرداخت (۵۹٬۰۰۰ تومان)») with no row
        at all. So: sum the rows, and when the rows say nothing, fall back to the largest amount written
        anywhere on the page. Returning 0 for "no STATEFUL_ROW" is what let a 59 000 T order through a
        confirm gate that echoes the price back — zero now means the page said free in words.
        """
        total = 0
        notes: list[str] = []
        for node in _widgets(self.raw_page):
            if node.get("widget_type") != "STATEFUL_ROW":
                continue
            data = node.get("data") or {}
            value = str(data.get("value") or "")
            title = str(data.get("title") or "")
            if title or value:
                notes.append(f"{title} {value}".strip())
            total += _money(value)
        if total:
            return total, " · ".join(notes)[:300]
        prices = [(_money(t), t) for t in _texts(self.raw_page) if "تومان" in t]
        if any(amount for amount, _ in prices):
            # Over-reporting is the safe direction: a gate that confirms too big a number refuses the
            # submit, while a gate that confirms zero spends money nobody saw.
            amount, line = max(prices)
            return amount, line[:300]
        return 0, " · ".join(notes)[:300]

    def questions(self, keys: list[str]) -> list[dict[str, Any]]:
        """The fields this page still wants, in a shape a form can render.

        A category's own attributes («تخصص‌ها», «سابقهٔ کار») exist only inside this render — no free read
        lists them for a category nobody has walked. So the worker reports key, title, widget and option
        list, the panel draws them, and the next pass carries the answers in `attributes`. That is what
        turns "we have not coded that category" from a failed ad into two extra clicks.
        """
        out: list[dict[str, Any]] = []
        for key in keys:
            f = self.field(key)
            if f is None:
                out.append({"key": key, "title": key, "required": True, "options": [],
                            "supports": False})
                continue
            out.append({
                "key": f.key or key,
                "title": f.title or f.key or key,
                "ftype": f.ftype or "",
                "wtype": f.wtype or "",
                "required": bool(f.required),
                "options": (f.options or [])[:80],
                "allowed": (f.allowed or [])[:80],
                "min_length": f.min_length,
                "max_length": f.max_length,
                "message": f.message("required") or f.message("min_length"),
                # false means we have never seen this field type's payload shape, so an answer would be
                # accepted and silently dropped by Divar — the operator must be told, not left guessing.
                "supports": f.ftype in BUILDERS,
            })
        return out

    def error_rows(self, values: dict[str, Any] | None = None) -> list[str]:
        """Complaints the page renders by itself, in Divar's wording («حداقل یک روش تماس را…»).

        With the payload passed in, a row whose own `visibility_condition` is contradicted by that payload
        is dropped: those rows describe the page as Divar first drew it, and the fields they watch live on
        this page, so the advance that produced it could not possibly have filled them.
        """
        out: list[str] = []
        for node in _widgets(self.raw_page):
            if node.get("widget_type") != "ERROR_ROW":
                continue
            data = node.get("data") or {}
            text = str(data.get("text") or "").strip()
            if not text or text in out:
                continue
            if values is not None and _row_resolved(node, values):
                continue
            out.append(text)
        return out

    @property
    def is_last(self) -> bool:
        """Submitting this page publishes; step 3 of 3 is the submit page, not a review to re-render."""
        return bool(self.total_steps) and self.number >= self.total_steps

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Page {self.number} of {self.total_steps} «{self.step_label}» fields={len(self.inputs)}>"


def _widgets(node: Any, out: list | None = None) -> list[dict[str, Any]]:
    out = [] if out is None else out
    if isinstance(node, dict):
        if node.get("widget_type"):
            out.append(node)
        for v in node.values():
            if isinstance(v, (dict, list)):
                _widgets(v, out)
    elif isinstance(node, list):
        for v in node:
            _widgets(v, out)
    return out



def _cond_holds(cond: dict[str, Any], values: dict[str, Any]) -> bool | None:
    """Does this visibility condition still match once `values` is submitted? None = shape we do not read.

    Divar writes the expected boolean as `{"equality": {}}` when it wants false — an absent value in a
    protobuf message is the type default, not missing data.
    """
    key = str(cond.get("field_key") or "")
    if not key:
        return None
    inner = cond.get("conditions") or {}
    validators = ((inner.get("bool_conditions") or {}).get("validators") or {}).get("bool_validators") or []
    wanted: list[bool] = []
    for rule in validators:
        equality = rule.get("equality")
        if not isinstance(equality, dict):
            return None
        wanted.append(bool(equality.get("value", False)))
    if not wanted:
        return None
    got = bool(values.get(key))
    return any(got == want for want in wanted)


def _row_resolved(node: dict[str, Any], values: dict[str, Any]) -> bool:
    """True only when the payload contradicts every condition the row is shown for."""
    conds = node.get("visibility_condition") or []
    if not isinstance(conds, list) or not conds:
        return False
    verdicts = [_cond_holds(c, values) if isinstance(c, dict) else None for c in conds]
    if any(v is None for v in verdicts):
        return False
    return not any(verdicts)

class DivarPostClient(DivarChatClient):
    """Chat's session, cookies and token refresh, pointed at the submit engine instead.

    Sharing the session is the point: one cookie jar, so a rotation from a submit call is picked up by
    the poller and `persist_cookies()` writes back what this client last saw.
    """

    def __init__(self, blob: dict[str, Any]) -> None:
        super().__init__(blob)
        self.session.headers.update(
            {
                "accept": "application/json",
                "content-type": "application/json",
                "referer": "https://divar.ir/new",
                "x-api-version": API_VERSION,
                "x-standard-divar-error": "true",
            }
        )

    # -- reads the wizard will not make for us --------------------------------

    def wallet_toman(self) -> int | None:
        """Wallet balance in toman, or None when the account shows no balance row at all.

        Only the `-foreigners` variant carries a SCORE_ROW for this account; `my-wallet` returns an empty
        page. The number exists in the render as prose («۵۹٬۰۰۰ تومان»), never as an integer field, and
        None is what a missing row means — reporting that as 0 would tell an operator a wallet is empty
        when the read simply did not work.
        """
        try:
            r = self._request("POST", f"{API}/v8/wallet/my-wallet-foreigners", json={}, timeout=45)
        except Exception as exc:  # noqa: BLE001
            log.warning("wallet read: %s", exc)
            return None
        if r.status_code >= 400:
            log.warning("wallet read: http %s", r.status_code)
            return None
        for node in _widgets(r.json() or {}):
            if node.get("widget_type") != "SCORE_ROW":
                continue
            data = node.get("data") or {}
            if "موجودی" not in str(data.get("title") or ""):
                continue
            text = str(data.get("descriptive_score") or "")
            return _money(text) if "تومان" in text or "ریال" in text else None
        return None

    # -- after the submit: which ad, what state, what it costs ------------------

    def my_posts(self) -> list[dict[str, Any]]:
        """The account's ads as `my-posts/w/list` names them: manage token + Divar's own label.

        Free read, and the only one that enumerates the account's posts.
        """
        try:
            r = self._request("POST", f"{API}/v8/my-posts/w/list",
                              json={"@type": "type.googleapis.com/google.protobuf.Empty"}, timeout=45)
        except Exception as exc:  # noqa: BLE001
            log.warning("my-posts: %s", exc)
            return []
        if r.status_code >= 400:
            log.warning("my-posts: http %s", r.status_code)
            return []
        out: list[dict[str, Any]] = []
        for node in _widgets(r.json() or {}):
            if node.get("widget_type") != "POST_ROW":
                continue
            data = node.get("data") or {}
            token = str(((data.get("action") or {}).get("payload") or {}).get("manage_token") or "")
            if not token:
                info = ((node.get("action_log") or {}).get("server_side_info") or {}).get("info") or {}
                token = str(info.get("mng_token") or "")
            if token:
                out.append({"manage_token": token, "label": str(data.get("label") or ""),
                            "title": str(data.get("title") or "")})
        return out

    def manage_token_for(self, post_token: str) -> str:
        """Pair the public token the submit answered with the management token every later call wants.

        Observed shape (2026-12-28): `manage_token` is the 8-char `post_token` with six more characters
        appended, and a POST_ROW carries nothing else that names its ad. `startswith` is therefore the
        join, not a guess.
        """
        if not post_token:
            return ""
        for row in self.my_posts():
            if str(row["manage_token"]).startswith(post_token):
                return str(row["manage_token"])
        return ""

    def manage_state(self, manage_token: str) -> dict[str, Any]:
        """What Divar says about this ad right now, in Divar's words, plus the money it is asking for.

        The management page is the first place an unpaid post states a price, and it states it as a
        sentence — «منتظر پرداخت (۵۹٬۰۰۰ تومان)» on the TITLE_ROW — not as a field. So the amount is only
        read when it is written next to «پرداخت»; a published ad's page mentions تومان in other places
        (پله, نردبان offers) and none of those are this ad's price.
        """
        out: dict[str, Any] = {"state": "", "ad_url": "", "expiry": "", "toman": 0, "can_pay": False}
        if not manage_token:
            return out
        try:
            r = self._request("GET", f"{API}/v8/post-management/page/{manage_token}", timeout=45)
        except Exception as exc:  # noqa: BLE001
            log.warning("manage page: %s", exc)
            return out
        if r.status_code >= 400:
            log.warning("manage page: http %s", r.status_code)
            return out
        rows: dict[str, str] = {}
        for node in _widgets(r.json() or {}):
            wt = str(node.get("widget_type") or "")
            data = node.get("data") or {}
            title = str(data.get("title") or "").strip()
            value = str(data.get("value") or "").strip() or str(data.get("text") or "").strip()
            if wt == "TITLE_ROW" and value and not out["state"]:
                out["state"] = value
            elif title:
                rows.setdefault(title, value)
        out["ad_url"] = rows.get("لینک آگهی") or ""
        out["expiry"] = rows.get("انقضاء آگهی") or ""
        out["can_pay"] = "پرداخت" in out["state"] or any(
            t.startswith("پرداخت هزینه") for t in rows)
        for line in [out["state"], *(f"{k} {v}" for k, v in rows.items())]:
            if "پرداخت" in line and ("تومان" in line or "ریال" in line):
                out["toman"] = max(int(out["toman"] or 0), _money(line))
        return out

    # -- the payment chain -----------------------------------------------------

    def promotion_action(self, post_token: str, manage_token: str) -> dict[str, Any]:
        """Ask what the «پرداخت» button would do. Costs nothing; answers the call to make and its body.

        The envelope comes back nested inside `payload.request_data` and is posted verbatim, because the
        `@type` string is a protobuf name this API owns: rebuilding it by hand is how a request gets
        accepted and then silently ignored.
        """
        r = self._request("POST", f"{API}/v8/promotion/get-promotion-page-action",
                          json={"request_data": {
                              "@type": "type.googleapis.com/payment.GetPromotionPageActionRequest.RequestData",
                              "manage_token": manage_token,
                              "post_token": post_token,
                              "trigger_type": "PROMOTION_PAGE_TRIGGER_TYPE_POST_MANAGEMENT_SUBMIT"}},
                          timeout=45)
        try:
            data = r.json() or {}
        except ValueError:
            data = {}
        if r.status_code >= 400:
            raise SubmitError(_error_text(data) or f"پرداخت صفحه‌سازی نشد ({r.status_code})",
                              code=_error_code(data), status=r.status_code)
        nxt = data.get("next_action") or {}
        payload = nxt.get("payload") or {}
        if nxt.get("type") != "START_PAYMENT" or not payload.get("rest_request_path"):
            raise SubmitError("دیوار مسیر پرداخت را برای این آگهی اعلام نکرد",
                              code="no_payment_action", status=r.status_code)
        envelope = payload.get("request_data") or {}
        inner = envelope.get("request_data") or {}
        cost_ids = [int(c) for c in (inner.get("cost_ids") or []) if str(c).isdigit()]
        return {"path": str(payload.get("rest_request_path")), "envelope": envelope, "cost_ids": cost_ids}

    def start_order(self, path: str, envelope: dict[str, Any]) -> str:
        """Open the order. No money moves, but each call creates another order — store the id immediately.

        The order we already made is the only one worth paying; a retry that forgets it leaves the ad
        behind on an unpaid order that expires on its own.
        """
        r = self._request("POST", f"{API}{path}", json=envelope, timeout=60)
        try:
            data = r.json() or {}
        except ValueError:
            data = {}
        if r.status_code >= 400:
            raise SubmitError(_error_text(data) or f"سفارش پرداخت باز نشد ({r.status_code})",
                              code=_error_code(data), status=r.status_code)
        order_id = str(data.get("order_id") or "")
        if not order_id:
            raise SubmitError("دیوار بدون شناسۀ سفارش پاسخ داد", code="no_order", status=r.status_code)
        return order_id

    def payment_flow(self, order_id: str) -> str:
        """Render the methods for an order and say whether the wallet can cover it.

        Called before the charge so «موجودی کیف‌پول کافی نیست» reaches the operator as Divar's sentence
        rather than as an unexplained failure from direct-pay.
        """
        r = self._request("POST", f"{API}/v8/paymentcore/flow-v3/{order_id}",
                          json={"order_id": order_id, "bazaar_installed_on_device": False,
                                "install_source": "", "last_update_source": ""}, timeout=60)
        if r.status_code >= 400:
            raise SubmitError(f"درگاه پرداخت باز نشد ({r.status_code})", status=r.status_code)
        text = " ".join(_texts(r.json() or {}))
        if "موجودی کافی" in text:
            return ""
        for line in _texts(r.json() or {}):
            if "کافی" in line and "موجودی" in line:
                return line[:200]
        return "" if "bazaar_pay" in text or "کیف پول" in text else "روش پرداخت کیف‌پول در دسترس نیست"

    def direct_pay(self, order_id: str, *, method: str = "bazaar_pay", invoice_type: int = 6) -> None:
        """The charge itself. Irreversible — the caller has to have seen the amount confirmed by a human."""
        r = self._request("POST", f"{API}/v8/paymentcore/direct-pay",
                          json={"request_data": {
                              "@type": "type.googleapis.com/paymentcore.InitiatePaymentRequestV2.Data",
                              "order_id": order_id, "method": method, "invoice_type": invoice_type}},
                          timeout=60)
        if r.status_code >= 400:
            try:
                bad = r.json() or {}
            except ValueError:
                bad = {}
            raise SubmitError(_error_text(bad) or f"پرداخت ناموفق ({r.status_code})",
                              code=_error_code(bad), status=r.status_code)
        self._request("GET", f"{API}/v8/paymentcore/bazaarpay/callback/{order_id}/", timeout=60)

    def city_districts(self, city_id: int) -> list[dict[str, Any]]:
        """Districts of a city: free read, cached, and never a draft.

        Small cities answer `{"districts": []}` - بانه among them - and for those the map is carried by
        Location_Point alone. Callers use an empty list to drop Location_NeighborhoodId from the required
        set instead of failing the ad on a value that does not exist.
        """
        if not city_id:
            return []
        cache = getattr(self, "_districts", None)
        if cache is None:
            cache = self._districts = {}
        if city_id not in cache:
            try:
                r = self._request("GET", f"{API}/v8/places/cities/{city_id}/districts", timeout=45)
                cache[city_id] = list((r.json() or {}).get("districts") or []) if r.status_code < 400 else []
            except Exception as exc:  # noqa: BLE001
                log.warning("districts of city %s: %s", city_id, exc)
                cache[city_id] = []
        return cache[city_id]

    # -- pages ---------------------------------------------------------------

    def open(self, *, business: dict[str, Any] | None = None) -> Page:
        """Render step 1. Allocates a draft server-side; there is no side-effect-free entry."""
        return self._page(
            f"{SUBMIT}/simple-submit",
            {
                "default_values": {"data": {}},
                "changed_fields": [],
                "page": 0,
                "business_data": business or PERSONAL,
                "skip_review": False,
            },
        )

    def reload(self, page: Page, values: dict[str, Any], *, business: dict[str, Any] | None = None) -> Page:
        """Re-render the same page with new values — what the browser fires as the operator types.

        Page-bound: sending the next page index here is answered with
        `400 INVALID_FORM «invalid carry: invalid carry page»`.

        Refused on the last page: it has not been shown that a reload there stays a reload, and the
        tariff a city picker would need is re-rendered by advancing from the previous page instead.
        """
        if page.is_last:
            raise SubmitError(
                f"صفحهٔ {page.number} آخرین مرحله است؛ برای تازه‌کردن تعرفه از مرحلهٔ قبل advance کنید",
                code="final_page",
            )
        built = page.build(values)
        return self._page(
            f"{SUBMIT}/reload-simple-submit",
            {
                "carry": page.carry,
                "carry_signature": page.carry_signature,
                "data": {"data": built},
                "changed_fields": list(built),
                "business_data": business or PERSONAL,
                "page": page.number,
            },
        )

    def advance(self, page: Page, values: dict[str, Any], *, business: dict[str, Any] | None = None) -> Page:
        """Next step. This is the only call that moves the wizard forward.

        Evidence for the shape (2026-12-28): the current page's `carry` + `carry_signature` plus all
        values so far in BOTH `data.data` and `default_values.data`, `changed_fields` naming them, and
        `page` = the page being submitted. Answer was 200 / 177,697 B / `page: 2`.

        This is the verb that ends the wizard, and the call that ends it publishes the ad and can spend
        wallet money: a `simple-submit` on page 3 of 3 answered with an action and a post token, not a
        page. So it stops short of the last page and publishing stays a deliberate, separate act.
        """
        if page.is_last:
            raise SubmitError(
                f"صفحهٔ {page.number} آخرین مرحله است؛ ارسال آن آگهی را منتشر می‌کند",
                code="final_page",
            )
        built = page.build(values)
        return self._page(
            f"{SUBMIT}/simple-submit",
            {
                "carry": page.carry,
                "carry_signature": page.carry_signature,
                "data": {"data": built},
                "default_values": {"data": built},
                "changed_fields": list(built),
                "business_data": business or PERSONAL,
                "page": page.number,
                "skip_review": False,
            },
        )

    def publish(self, page: Page, values: dict[str, Any], *, business: dict[str, Any] | None = None) -> dict[str, Any]:
        """Fire the last page. The only method here that makes an ad visible to anyone.

        A completed wizard does not answer with a page: it answers with `{"action":
        {MAKE_NETWORK_CALL → get-promotion-page-action}, "token": "…"}`, which is why `Submitted` is the
        success path and a page in the answer is treated as a failure. The returned `post_token` is what
        the ad is addressed by afterwards.
        """
        if not page.is_last:
            raise SubmitError(
                f"صفحهٔ {page.number} از {page.total_steps} آخرین مرحله نیست", code="not_final_page"
            )
        built = page.build(values)
        try:
            self._page(
                f"{SUBMIT}/simple-submit",
                {
                    "carry": page.carry,
                    "carry_signature": page.carry_signature,
                    "data": {"data": built},
                    "default_values": {"data": built},
                    "changed_fields": list(built),
                    "business_data": business or PERSONAL,
                    "page": page.number,
                    "skip_review": False,
                },
            )
        except Submitted as done:
            return {"post_token": done.post_token, "action": done.action}
        raise SubmitError("پاسخ مرحلهٔ آخر دوباره صفحه بود، نه آگهی ثبت‌شده", code="unexpected_page")

    # -- media ---------------------------------------------------------------

    def upload_image(self, raw: bytes, url: str = "", mime: str = "image/jpeg") -> str:
        """One photo. Returns the `path` token — not `photo_url` — which is what `Images` stores.

        Body is the raw file bytes, no multipart envelope. The URL comes from the page's own
        `I_PHOTO_ROW.data.upload_url` when given, because that is what the server is currently using.
        """
        target = url or f"{API}/v8/upload/post/live-post-image"
        access = self.session.cookies.get("sAccessToken") or ""
        r = self.session.post(
            target,
            data=raw,
            headers={
                "content-type": mime,
                "authorization": f"Bearer {access}",
                "front-token": self.session.cookies.get("sFrontToken") or "",
                "x-api-version": API_VERSION,
            },
            timeout=90,
        )
        if r.status_code >= 400:
            try:
                bad = r.json()
            except ValueError:
                bad = {}
            raise SubmitError(
                _error_text(bad) or (r.text or "")[:300] or f"upload failed ({r.status_code})",
                code=_error_code(bad),
                status=r.status_code,
            )
        path = str((r.json() or {}).get("path") or "")
        if not path:
            raise SubmitError("upload answered without a path token", status=r.status_code)
        return path

    def _page(self, url: str, body: dict[str, Any]) -> Page:
        r = self._request("POST", url, json=body)
        try:
            data = r.json()
        except ValueError:
            raise SubmitError(f"non-JSON answer ({r.status_code})", status=r.status_code) from None
        if r.status_code >= 400:
            raise SubmitError(
                _error_text(data) or (r.text or "")[:300] or f"submit failed ({r.status_code})",
                code=_error_code(data),
                status=r.status_code,
            )
        body = data or {}
        if not body.get("page"):
            action = body.get("action") if isinstance(body.get("action"), dict) else {}
            if action.get("type") == "MAKE_NETWORK_CALL" or body.get("token"):
                raise Submitted(str(body.get("token") or ""), action)
            raise SubmitError("answer without a page — the wizard did not render", status=r.status_code)
        page = Page(body)
        if not page.carry:
            raise SubmitError("page arrived without a carry — the wizard will not advance", status=r.status_code)
        return page


def _error_text(data: Any) -> str:
    """Divar's own words for a rejected submit.

    Two shapes, both live: a validation refusal is top-level `{"type": "FORM_ERROR", "message":
    {"title": …}}`, an older path nests it under `error`.
    """
    if not isinstance(data, dict):
        return str(data or "")[:300]
    if isinstance(data.get("message"), dict):
        return str(data["message"].get("title") or data["message"].get("message") or "")[:300]
    err = data.get("error")
    if isinstance(err, dict):
        msg = err.get("message")
        if isinstance(msg, dict):
            return str(msg.get("title") or "")[:300]
        if isinstance(msg, str):
            return msg[:300]
        return str(err.get("type") or "")[:300]
    page = data.get("page")
    if isinstance(page, dict) and page.get("title"):
        return str(page["title"])[:300]
    return ""


def _error_code(source: Any) -> str:
    if isinstance(source, dict):
        if source.get("error_code") or source.get("type"):
            return str(source.get("error_code") or source.get("type"))
        err = source.get("error")
        if isinstance(err, dict):
            return str(err.get("error_code") or err.get("type") or "")
    return ""
