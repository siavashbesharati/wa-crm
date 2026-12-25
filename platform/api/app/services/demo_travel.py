"""Simulated WhatsApp groups for the travel-agency demo org.

The groups page and the participant export are mocked for demo orgs (see
routers/wa_pair.py) because the box's connectors are not really paired to the
demo accounts. Everything here is deterministic: the seeder (scripts/
seed_demo_travel.py) creates Lead rows with the same jids, and every call to
travel_demo_participants() returns the same 999 members for a given jid, so
the downloaded member list is stable across requests.
"""

from __future__ import annotations

import random
from functools import lru_cache

TRAVEL_GROUP_SUBJECTS = [
    "تور استانبول نوروز ۱۴۰۵ — مسافران",
    "گروه آنتالیا تیرماه — اطلاع‌رسانی",
    "مسافران دبی زمستان",
    "تور کیش یلدا",
    "گروه ویزا شینگن — مدارک و پیگیری",
    "مسافران تفلیس و باتوم",
    "تور مکه — عمره نوروزی",
    "گروه بلیط‌های چارتر نوروز",
    "مسافران آنتالیا مهرماه",
    "تور کاپادوکیه — گروه اول",
    "گروه هتل‌های آنتالیا — هماهنگی",
    "مسافران دبی بهار",
    "تور سرعین — سفر زمستانی",
    "گروه تور استانبول مهرماه",
    "مسافران کیش نوروز ۱۴۰۵",
    "گروه مشتریان وفادار آریا گشت",
    "بلیط چارتر مشهد — اطلاع‌رسانی",
    "گروه تور گرجستان تابستان",
    "مسافران آنتالیا شهریور",
    "تور استانبول بهمن — گروه دوم",
    "گروه مدارک ویزا ترکیه",
    "مسافران تور قشم",
    "گروه تور تایلند زمستان",
    "مسافران کیش مهرماه",
    "گروه تور دبی تیرماه",
    "تور آنتالیا نوروز ۱۴۰۵ — خانواده‌ها",
    "گروه بلیط ارزان نوروز",
    "مسافران تور وان",
    "گروه تور صربستان تابستان",
    "مسافران تور مالدیو",
]

_GROUP_COUNT = len(TRAVEL_GROUP_SUBJECTS)


def travel_group_jid(index: int) -> str:
    return f"1203630{4020100 + index * 131:07d}-{1603400000 + index * 977:010d}@g.us"


def travel_demo_groups() -> list[dict]:
    return [
        {
            "jid": travel_group_jid(i),
            "subject": TRAVEL_GROUP_SUBJECTS[i],
            "size": 999,
            "owner": "989121100001@c.us",
        }
        for i in range(_GROUP_COUNT)
    ]


@lru_cache(maxsize=None)
def _subject_by_jid(group_jid: str) -> str:
    for i in range(_GROUP_COUNT):
        if travel_group_jid(i) == group_jid:
            return TRAVEL_GROUP_SUBJECTS[i]
    return "گروه سفر"


_FIRST = [
    "علی", "محمد", "حسین", "مریم", "زهرا", "سارا", "رضا", "امیر", "نگار", "مهدی",
    "الهه", "پارسا", "شیوا", "آرش", "فرناز", "سامان", "لیلا", "بهنام", "ترانه", "کاوه",
    "نرگس", "کیان", "دنیا", "سهراب", "الهام", "پویا", "مهسا", "حامد", "شبنم", "یاسر",
]
_LAST = [
    "رضایی", "احمدی", "محمدی", "کریمی", "حسینی", "نوری", "قاسمی", "تقوی", "موسوی",
    "صادقی", "کاظمی", "عباسی", "همتی", "صبوری", "باقری", "نجفی", "توکلی", "مرادی",
]


def travel_demo_participants(group_jid: str) -> dict:
    """Exactly 999 members, stable for a given jid (identical downloads are fine)."""
    rng = random.Random(f"travel-members-{group_jid}")
    parts = []
    used: set[str] = set()
    for i in range(999):
        phone = f"9891{rng.randint(10000000, 99999999)}"
        while phone in used:
            phone = f"9891{rng.randint(10000000, 99999999)}"
        used.add(phone)
        admin = None
        if i == 0:
            admin = "superadmin"
        elif i < 6:
            admin = "admin"
        parts.append(
            {
                "id": f"{phone}@s.whatsapp.net",
                "phone": phone,
                "name": f"{rng.choice(_FIRST)} {rng.choice(_LAST)}",
                "lid": f"{rng.randint(10, 99)}:{rng.randint(10, 99)}",
                "admin": admin,
                "is_admin": admin is not None,
            }
        )
    return {
        "subject": _subject_by_jid(group_jid),
        "group_jid": group_jid,
        "participants": parts,
    }
