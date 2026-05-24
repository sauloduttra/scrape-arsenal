"""Honeypot detector for scraped pages.

Modern sites plant **invisible elements** (display:none, transparent
color, off-screen positioning) as traps -- if a scraper clicks them or
follows their links, the site flags the session as a bot.

This module scans an HTML page and flags every element that's likely
to be a honeypot, with the reason(s).  The intended use is to filter
out these elements before iterating over `<a href>` or `<input>` lists
in your crawler.

Heuristics are conservative -- we only flag elements with **clear**
signals of intentional invisibility.  Legitimately-hidden UI affordances
(menus that open on click) typically don't match these criteria because
they have meaningful interaction states.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from lxml import html as lxml_html


# ---------------------------------------------------------------------------
#  CSS parsing helpers
# ---------------------------------------------------------------------------

_HEX3  = re.compile(r"^#([0-9a-f])([0-9a-f])([0-9a-f])$", re.IGNORECASE)
_HEX6  = re.compile(r"^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$", re.IGNORECASE)
_RGB   = re.compile(r"^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)", re.IGNORECASE)


def _normalize_color(c: str) -> tuple[int, int, int] | None:
    """Return (R, G, B) for any common CSS color literal, else None."""
    if not c:
        return None
    c = c.strip().lower().replace(" ", "")
    # named colors -- only the ones used in honeypots typically
    NAMES = {
        "white":     (255, 255, 255),
        "black":     (0, 0, 0),
        "transparent": (0, 0, 0),    # treat as bg
    }
    if c in NAMES:
        return NAMES[c]
    m = _HEX6.match(c)
    if m:
        return tuple(int(m.group(i), 16) for i in (1, 2, 3))    # type: ignore[return-value]
    m = _HEX3.match(c)
    if m:
        return tuple(int(m.group(i) * 2, 16) for i in (1, 2, 3))  # type: ignore[return-value]
    m = _RGB.match(c)
    if m:
        return tuple(int(float(m.group(i))) for i in (1, 2, 3))  # type: ignore[return-value]
    return None


# ---------------------------------------------------------------------------
#  Element-level scoring
# ---------------------------------------------------------------------------

_DISPLAY_NONE = re.compile(r"display\s*:\s*none\b", re.IGNORECASE)
_VISIBILITY_HIDDEN = re.compile(r"visibility\s*:\s*hidden\b", re.IGNORECASE)
_OPACITY_ZERO = re.compile(r"opacity\s*:\s*0(?:\.0+)?(?!\d)", re.IGNORECASE)
_FONT_SIZE_ZERO = re.compile(r"font-size\s*:\s*0(?:px|em|rem|%|pt)?\b", re.IGNORECASE)
_HEIGHT_ZERO = re.compile(r"height\s*:\s*0(?:px|em|rem|%)?\b", re.IGNORECASE)
_WIDTH_ZERO = re.compile(r"width\s*:\s*0(?:px|em|rem|%)?\b", re.IGNORECASE)
_OFF_SCREEN = re.compile(r"(?:left|top|right|bottom)\s*:\s*-\d{3,}", re.IGNORECASE)
_COLOR_DECL = re.compile(r"(?<!-)color\s*:\s*([^;]+)", re.IGNORECASE)
_BG_DECL    = re.compile(r"background(?:-color)?\s*:\s*([^;]+)", re.IGNORECASE)

_SUSPICIOUS_NAMES = ("honeypot", "trap", "captcha-trap", "spam", "do-not-fill",
                     "leave-blank", "real-name-do-not-fill")


@dataclass
class HoneypotSuspect:
    tag:      str
    name:     str
    id:       str
    text:     str
    reasons:  list[str]
    href:     str | None = None

    def is_link(self) -> bool:
        return self.tag.lower() == "a" and bool(self.href)


def _suspect_from_element(el) -> HoneypotSuspect | None:
    style = el.get("style", "")
    reasons: list[str] = []

    if style:
        if _DISPLAY_NONE.search(style):       reasons.append("display:none")
        if _VISIBILITY_HIDDEN.search(style):  reasons.append("visibility:hidden")
        if _OPACITY_ZERO.search(style):       reasons.append("opacity:0")
        if _FONT_SIZE_ZERO.search(style):     reasons.append("font-size:0")
        if _HEIGHT_ZERO.search(style):        reasons.append("height:0")
        if _WIDTH_ZERO.search(style):         reasons.append("width:0")
        if _OFF_SCREEN.search(style):         reasons.append("off-screen-position")

        # color == background-color
        fg_m = _COLOR_DECL.search(style)
        bg_m = _BG_DECL.search(style)
        if fg_m and bg_m:
            fg = _normalize_color(fg_m.group(1))
            bg = _normalize_color(bg_m.group(1))
            if fg is not None and bg is not None and fg == bg:
                reasons.append("color-equals-background")

    # aria-hidden=true on an element with interactive content
    if el.get("aria-hidden") == "true" and (el.tag in ("a", "input", "button")):
        reasons.append("aria-hidden=true-on-interactive")

    # Suspicious input names
    if el.tag == "input":
        name = (el.get("name") or "").lower()
        if any(p in name for p in _SUSPICIOUS_NAMES):
            reasons.append(f"input-name='{name}'")

    # Tabindex=-1 alone is NOT a honeypot signal (legit a11y use), but combined
    # with display:none or off-screen it is.  (Already covered by combination.)

    if not reasons:
        return None
    return HoneypotSuspect(
        tag=el.tag,
        name=el.get("name") or "",
        id=el.get("id") or "",
        text=(el.text_content() or "").strip()[:80],
        reasons=reasons,
        href=el.get("href"),
    )


# ---------------------------------------------------------------------------
#  Public API
# ---------------------------------------------------------------------------

def detect_honeypots(html: str) -> list[HoneypotSuspect]:
    """Walk the DOM and return every element that looks like a honeypot.

    Empty list = page contains no obvious traps (it may still have
    them via JS-injected styles, which only `getComputedStyle()` in a
    real browser would catch).
    """
    if not html:
        return []
    try:
        tree = lxml_html.fromstring(html)
    except (ValueError, lxml_html.etree.ParserError):
        return []
    suspects: list[HoneypotSuspect] = []
    for el in tree.iter():
        if not isinstance(el.tag, str):
            continue   # skip comments / PIs
        s = _suspect_from_element(el)
        if s is not None:
            suspects.append(s)
    return suspects


def is_safe_link(el, html: str | None = None) -> bool:
    """Quick check for a single lxml element: is this safe to follow?

    Use inside an existing crawler loop:

        for a in tree.xpath('//a[@href]'):
            if not is_safe_link(a):
                continue
            crawl(a.get("href"))
    """
    s = _suspect_from_element(el)
    return s is None
