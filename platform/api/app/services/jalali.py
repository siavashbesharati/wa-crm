"""Persian phrases → datetimes, for chat-driven reminders.

Two calendars and an offset are in play: the operator says «فردا ساعت ۸» in Jalali /
Asia-Tehran terms, while every timestamp in this schema is naive UTC (models.now()).
Iran dropped DST in 1995, so +3:30 is a constant and no tz database is needed.

No LLM is involved on purpose: the agent must still schedule correctly when the model is
unconfigured or the desktop is offline, and a parser that cannot decide returns None
rather than a wrong time.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

_TEHRAN_OFFSET = timedelta(hours=3, minutes=30)
_DEFAULT_HOUR = 9
_DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_TO_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_ZWNJ = "‌"

# Saturday-first: the list doubles as the weekday label in the agent's confirmation.
WEEKDAYS = ("شنبه", "یکشنبه", "دوشنبه", "سه شنبه", "چهارشنبه", "پنجشنبه", "جمعه")
MONTHS = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)
_MORNINGS = ("صبح", "صبحی", "از صبح")
_NIGHTS = ("شب", "شبی", "نیمه شب")
_NOONS = ("ظهر",)
# Longest first, because «شنبه» is a substring of «پنجشنبه».
_WEEKDAY_ORDER = tuple(sorted(WEEKDAYS, key=len, reverse=True))

_PERIOD = "(صبح|ظهر|عصر|شب|غروب|بعدازظهر|بعد از ظهر)"


def normalize(text: str) -> str:
    """Persian/Arabic digits to ASCII, ZWNJ to a space, runs of space collapsed."""
    raw = (text or "").translate(_DIGIT_MAP).replace(_ZWNJ, " ")
    return re.sub(r"\s+", " ", raw).strip().lower()


def to_tehran(dt_utc: datetime) -> datetime:
    return dt_utc + _TEHRAN_OFFSET


def to_utc(dt_tehran: datetime) -> datetime:
    return dt_tehran - _TEHRAN_OFFSET


def _jindex(dt: datetime) -> int:
    """Jalali weekday index (شنبه=0); Python counts weeks from Monday."""
    return (dt.weekday() + 2) % 7


def _jalali_year(tehnow: datetime) -> int:
    import jdatetime

    return int(jdatetime.date.fromgregorian(date=tehnow.date()).year)


def _apply_period(hour: int, minute: int, period: str) -> tuple[int, int]:
    word = "بعد از ظهر" if period in ("غروب", "بعدازظهر") else period
    if word in _MORNINGS:
        return (0 if hour == 12 else hour), minute
    if word in _NIGHTS:
        return (0 if hour == 12 else hour + 12), minute
    if word in _NOONS:
        if hour == 12:
            return 12, minute
        return (hour + 12 if hour <= 3 else hour), minute
    return (hour + 12 if hour < 12 else hour), minute


def _clock(text: str, *, night: bool = False) -> tuple[int, int] | None:
    """(hour, minute) on the Tehran wall clock, or None when no time was said.

    `night` carries the evening hint from «امشب»/«امشب شب»: ۹ without a period word in an
    evening sentence means 21:00, not 09:00.
    """
    strict = re.search(r"(\d{1,2})\s*[:\.]\s*(\d{2})", text)
    if strict:
        hour, minute = int(strict.group(1)), int(strict.group(2))
        if hour <= 23 and minute <= 59:
            return hour, minute
    loose = re.search(
        r"(?:به\s*ساعت\s|ساعت\s*)(\d{1,2})(?:\s*(?:و|نیمه\s*ی)\s*(نیم|\d{1,2}))?(?:\s*" + _PERIOD + r")?"
        r"|(\d{1,2})(?:\s*(?:و\s*نیم))?\s*" + _PERIOD,
        text,
    )
    if not loose:
        return None
    if loose.group(1):
        hour, half, word = int(loose.group(1)), loose.group(2), loose.group(3) or ""
    else:
        hour, half, word = int(loose.group(4)), None, loose.group(5) or ""
    if hour > 23:
        return None
    minute = 30 if half == "نیم" else (int(half) if half and int(half) <= 59 else 0)
    if word:
        return _apply_period(hour, minute, word)
    if night and 1 <= hour <= 11:
        return hour + 12, minute
    return hour, minute


def _relative(text: str) -> timedelta | None:
    """«۲ ساعت دیگه» / «بعد از ۳ روز» — an offset from now with no calendar date in it."""
    m = re.search(r"(\d{1,3})\s*(دقیقه|ساعت|روز|هفته)\s*(دیگه|دیگر|بعد|بعداً)", text)
    if not m:
        m = re.search(r"بعد\s*از\s*(\d{1,3})\s*(دقیقه|ساعت|روز|هفته)", text)
    if not m:
        return None
    amount = int(m.group(1))
    unit = m.group(2)
    if unit == "دقیقه":
        return timedelta(minutes=amount)
    if unit == "ساعت":
        return timedelta(hours=amount)
    if unit == "هفته":
        return timedelta(weeks=amount)
    return timedelta(days=amount)


def _jalali_date(year: int, month: int, day: int, tehnow: datetime) -> date | None:
    import jdatetime

    try:
        target = jdatetime.date(year, month, day).togregorian()
    except ValueError:
        return None
    if target < tehnow.date():
        # A bare «۲۰ تیر» in Bahman means the next one, not a date already gone.
        try:
            target = jdatetime.date(year + 1, month, day).togregorian()
        except ValueError:
            return None
    return target


def _day(text: str, tehnow: datetime) -> tuple[int, str]:
    """(day offset from today in Tehran, status) — "" none, "day" named, "invalid" a bad date.

    A calendar date that cannot exist («۱۳» ماه) must not fall through to "today at this
    hour"; the caller needs the difference between silence and nonsense.
    """
    full = re.search(r"(\d{4})\s*/\s*(\d{1,2})\s*/\s*(\d{1,2})", text)
    if full:
        target = _jalali_date(int(full.group(1)), int(full.group(2)), int(full.group(3)), tehnow)
        return ((target - tehnow.date()).days, "day") if target else (0, "invalid")

    short = re.search(r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})(?!\d)", text)
    if short:
        target = _jalali_date(_jalali_year(tehnow), int(short.group(1)), int(short.group(2)), tehnow)
        return ((target - tehnow.date()).days, "day") if target else (0, "invalid")

    named = re.search(r"(\d{1,2})\s*(" + "|".join(MONTHS) + r")", text) or re.search(
        r"(" + "|".join(MONTHS) + r")\s*(\d{1,2})", text
    )
    if named:
        if named.group(1).isdigit():
            day, month_name = int(named.group(1)), named.group(2)
        else:
            month_name, day = named.group(1), int(named.group(2))
        target = _jalali_date(_jalali_year(tehnow), MONTHS.index(month_name) + 1, day, tehnow)
        return ((target - tehnow.date()).days, "day") if target else (0, "invalid")

    if "پس فردا" in text:
        return 2, "day"
    if "فردا" in text:
        return 1, "day"
    if "امشب" in text or "امروز" in text or "همین امروز" in text:
        return 0, "day"
    if "هفته بعد" in text or "هفته دیگه" in text:
        return 7, "day"
    if "ماه بعد" in text:
        return 30, "day"
    for name in _WEEKDAY_ORDER:
        if name in text:
            delta = (WEEKDAYS.index(name) - _jindex(tehnow)) % 7
            return delta, "day"
    return 0, ""


def resolve_datetime_fa(text: str, *, now: datetime | None = None) -> datetime | None:
    """Naive-UTC due time for a Persian phrase, or None when nothing was scheduled.

    `now` is naive UTC to match models.now(); tests pin it to stay deterministic.
    """
    normalized = normalize(text)
    if not normalized:
        return None
    base_utc = now or datetime.utcnow()
    tehnow = to_tehran(base_utc)

    evening = "امشب" in normalized
    day_delta, day_status = _day(normalized, tehnow)
    if day_status == "invalid":
        return None
    named_day = day_status == "day"
    clock = _clock(normalized, night=evening)
    offset = _relative(normalized)

    if offset is not None and not named_day and clock is None:
        return base_utc + offset
    if not named_day and clock is None:
        return None

    hour, minute = clock if clock is not None else ((20, 0) if evening else (_DEFAULT_HOUR, 0))
    target = tehnow.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if named_day:
        target += timedelta(days=day_delta)
        if day_delta == 0 and clock is not None and target <= tehnow:
            # «شنبه ساعت ۸» said on a Saturday evening means the coming Saturday.
            target += timedelta(days=7)
    elif target <= tehnow:
        target += timedelta(days=1)
    return to_utc(target)


def jalali_stamp(dt_utc: datetime) -> str:
    """Label for the agent's confirmation: Jalali date, Tehran clock, Persian digits."""
    import jdatetime

    tehran = to_tehran(dt_utc)
    jnow = jdatetime.datetime.fromgregorian(datetime=tehran)
    weekday = WEEKDAYS[_jindex(tehran)]
    return f"{jnow.strftime('%Y-%m-%d %H:%M').translate(_TO_DIGITS)} ({weekday})"


def jalali_date_label(dt_utc: datetime) -> str:
    """Gregorian→Jalali for anything already stored, e.g. «۱۴۰۵-۱۰-۰۲»."""
    import jdatetime

    tehran = to_tehran(dt_utc)
    jdate = jdatetime.date.fromgregorian(date=tehran)
    return str(jdate.strftime("%Y-%m-%d").translate(_TO_DIGITS))


def now_label(dt_utc: datetime | None = None) -> str:
    """The authoritative clock for prompts: «جمعه ۵ دی ۱۴۰۴، ساعت ۱۴:۳۰ تهران (…)»."""
    import jdatetime

    tehran = to_tehran(dt_utc or datetime.utcnow())
    jdate = jdatetime.date.fromgregorian(date=tehran)
    j_year = str(jdate.year).translate(_TO_DIGITS)
    j_day = str(jdate.day).translate(_TO_DIGITS)
    clock = tehran.strftime("%H:%M").translate(_TO_DIGITS)
    return (
        f"{WEEKDAYS[_jindex(tehran)]} {j_day} {MONTHS[jdate.month - 1]} {j_year}، "
        f"ساعت {clock} تهران ({tehran.strftime('%Y-%m-%d')})"
    )


def day_label(dt_utc: datetime, *, tehnow: datetime | None = None) -> str:
    """Day tag for a stored timestamp: «امروز»، «دیروز»، or a Jalali date."""
    import jdatetime

    now = tehnow or to_tehran(datetime.utcnow())
    day = to_tehran(dt_utc).date()
    if day == now.date():
        return "امروز"
    if day == now.date() - timedelta(days=1):
        return "دیروز"
    jdate = jdatetime.date.fromgregorian(date=day)
    return str(jdate.strftime("%Y-%m-%d").translate(_TO_DIGITS))


def has_schedule(text: str) -> bool:
    """Does this message name a time at all? Lets the agent skip due_at silently."""
    normalized = normalize(text or "")
    if not normalized:
        return False
    tehnow = to_tehran(datetime.utcnow())
    return bool(_relative(normalized)) or bool(_clock(normalized)) or bool(_day(normalized, tehnow)[1])
