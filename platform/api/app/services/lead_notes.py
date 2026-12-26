"""Human notes on a contact, read as team directives the reply model must obey.

State lives inside the line (markdown task-list style) so `leads.notes` stays a plain
text column with no migration:

    - [ ] نام درست مشتری «علی رضوی» است؛ از این به بعد همین را به کار ببر
    - [x] شمارهٔ تماس جدید را بده | حل شد: شمارهٔ ۰۹۱۲… در پروفایل ثبت شد
    [AI 2026-12-26 01:12] مشتری دربارهٔ قیمت پکیج پرسید
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# bullet + checkbox + body; the box is the whole state of the line
_BULLET = re.compile(r"^(\s*[-*•]\s*\[)([ xX✓])(\]\s*)(.*)$")
_RESOLVE_MARK = "| حل شد:"
_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)

_MAX_LINES = 8
_MAX_CHARS = 900
_MAX_RESOLUTION = 160
_MIN_MATCH = 0.34


@dataclass
class Line:
    kind: str  # directive | resolved | ai | free
    text: str
    resolution: str
    raw: str


def _normalize_fa(text: str) -> str:
    """Mirror onboarding_flow._normalize_fa so matching survives Arabic/ZWNJ/diacritics."""
    t = (text or "").strip().lower()
    t = t.replace("ي", "ی").replace("ك", "ک").replace("ة", "ه")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.replace("\u200c", " ").replace("\u00ad", " ")
    return _WS.sub(" ", t).strip()


def _split_resolution(body: str) -> tuple[str, str]:
    head, mark, tail = body.partition(_RESOLVE_MARK)
    if not mark:
        return head.strip(), ""
    return head.strip(), tail.strip()


def _classify(raw: str) -> Line:
    m = _BULLET.match(raw)
    if m:
        done = m.group(2).strip().lower() in {"x", "\u2713"}
        text, resolution = _split_resolution(m.group(4))
        return Line("resolved" if done else "directive", text, resolution, raw)
    if raw.lstrip().startswith("[AI "):
        return Line("ai", raw.strip(), "", raw)
    return Line("free", raw.strip(), "", raw)


def parse_notes(text: str | None) -> list[Line]:
    lines: list[Line] = []
    for raw in (text or "").splitlines():
        if not raw.strip():
            continue
        lines.append(_classify(raw))
    return lines


def _match_score(needle: str, candidate: str) -> float:
    if not needle or not candidate:
        return 0.0
    if needle in candidate or candidate in needle:
        return 1.0
    a = {w for w in _TOKEN.findall(needle) if len(w) > 1}
    b = {w for w in _TOKEN.findall(candidate) if len(w) > 1}
    if not a or not b:
        return 0.0
    return len(a & b) / len(a)


def resolve_line(text: str, needle: str, resolution: str) -> str:
    """Tick the ONE open directive `needle` points at. No match => input untouched."""
    want = _normalize_fa(needle)
    if not want:
        return text or ""
    lines = (text or "").split("\n")
    best = -1
    best_score = 0.0
    for i, raw in enumerate(lines):
        cand = _classify(raw)
        if cand.kind != "directive":
            continue
        score = _match_score(want, _normalize_fa(cand.text))
        if score > best_score:
            best, best_score = i, score
    if best < 0 or best_score < _MIN_MATCH:
        return text or ""
    m = _BULLET.match(lines[best])
    if not m:
        return text or ""
    body, _stale = _split_resolution(m.group(4))
    res = _WS.sub(" ", (resolution or "").strip()).strip()[:_MAX_RESOLUTION]
    if res:
        body = f"{body} {_RESOLVE_MARK} {res}"
    lines[best] = f"{m.group(1)}x{m.group(3)}{body}"
    return "\n".join(lines)


def render_directive_block(text: str | None) -> str:
    """Prompt body (no heading) for what the humans wrote; empty when there is nothing."""
    parsed = parse_notes(text)
    rendered = [f"- (باید رعایت شود) {l.text}" for l in parsed if l.kind == "directive"]
    rendered += [
        f"- (حل شده، تکرار نکن) {l.text}" + (f" — رزولوشن: {l.resolution}" if l.resolution else "")
        for l in parsed
        if l.kind == "resolved"
    ]
    rendered += [f"- یادداشت: {l.text}" for l in parsed if l.kind == "free"]

    kept: list[str] = []
    clipped = False
    for ln in rendered:
        if not ln.strip() or len(kept) >= _MAX_LINES:
            clipped = clipped or bool(ln.strip())
            continue
        used = len("\n".join(kept)) + (1 if kept else 0)
        room = _MAX_CHARS - used
        if room <= 1:
            clipped = True
            break
        if len(ln) > room:
            kept.append(ln[: room - 1] + "…")
            clipped = True
            break
        kept.append(ln)
    if not kept:
        return ""
    out = "\n".join(kept)
    if clipped and not out.endswith("…"):
        out += "…"
    return out
