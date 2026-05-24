"""Three-layer fingerprint coherence validator.

Modern bot detection (Cloudflare, Akamai, PerimeterX, DataDome) doesn't
ban on IP -- they fingerprint your **composed identity** across three
layers and look for inconsistencies:

  1. **Transport**: TLS ClientHello fingerprint (JA3/JA4), HTTP/2 frame
     ordering, header pseudo-header order (:method :path :scheme).
  2. **Browser surface**: User-Agent + Sec-CH-UA client hints, WebGL
     vendor/renderer, supported codecs, timezone, language.
  3. **Session / behavior**: cookie persistence, request pacing,
     dependent-asset loading patterns.

If any layer contradicts another -- "UA says iPhone but TLS is Linux
curl" -- the request scores as bot regardless of which IP it came
from.

This module validates the **declared** configuration of a profile
before you make any requests.  It catches the common mismatches:
UA family vs TLS impersonation, Sec-CH-UA hints vs UA, timezone vs
proxy country, language vs region.

It can't catch live-network fingerprinting bugs (those need a real
test target), but it catches all the **config-level** errors that
keep showing up in production scrapers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class FingerprintProfile:
    """A scraper's declared identity.

    Set what you control; leave the rest as None.  The validator
    flags inconsistencies between fields you DID set.
    """
    user_agent:           str
    tls_impersonation:    str | None = None    # e.g. "chrome120", "firefox118"
    sec_ch_ua:            str | None = None    # full Sec-CH-UA header value
    sec_ch_ua_platform:   str | None = None    # e.g. '"Windows"', '"macOS"'
    sec_ch_ua_mobile:     str | None = None    # "?0" or "?1"
    accept_language:      str | None = None    # e.g. "en-US,en;q=0.9"
    timezone:             str | None = None    # IANA, e.g. "America/Sao_Paulo"
    proxy_country:        str | None = None    # ISO-2, e.g. "BR"


# ---------------------------------------------------------------------------
#  UA parsing
# ---------------------------------------------------------------------------

def _parse_ua(ua: str) -> tuple[str | None, int | None]:
    """Return (browser_family, major_version).  Crude but sufficient
    for cross-checking declared TLS / Sec-CH-UA values."""
    ua_l = ua.lower()
    # Order matters: Edge contains "chrome" too
    for family, pat in [
        ("edge",    r"edg/(\d+)"),
        ("chrome",  r"chrome/(\d+)"),
        ("firefox", r"firefox/(\d+)"),
        ("safari",  r"version/(\d+).*safari"),
    ]:
        m = re.search(pat, ua_l)
        if m:
            return family, int(m.group(1))
    return None, None


def _ua_platform(ua: str) -> str | None:
    ua_l = ua.lower()
    if "windows" in ua_l:               return "Windows"
    if "macintosh" in ua_l or "mac os" in ua_l: return "macOS"
    if "android" in ua_l:               return "Android"
    if "iphone" in ua_l or "ipad" in ua_l: return "iOS"
    if "linux" in ua_l:                 return "Linux"
    return None


def _ua_is_mobile(ua: str) -> bool:
    ua_l = ua.lower()
    return ("mobile" in ua_l) or ("android" in ua_l and "mobile" in ua_l) \
        or ("iphone" in ua_l)


# ---------------------------------------------------------------------------
#  TLS-impersonation parsing
# ---------------------------------------------------------------------------

def _parse_tls_impersonation(s: str) -> tuple[str | None, int | None]:
    """Format used by curl_cffi and similar libs: 'chrome120', 'firefox118',
    'safari17'."""
    m = re.match(r"^([a-z]+)(\d+)?$", s.lower())
    if not m:
        return None, None
    family = m.group(1)
    version = int(m.group(2)) if m.group(2) else None
    # Normalize family names that vary between libs
    if family in ("chrome", "ch"):
        return "chrome", version
    if family in ("firefox", "ff"):
        return "firefox", version
    if family in ("safari", "saf"):
        return "safari", version
    if family == "edge":
        return "edge", version
    return family, version


# ---------------------------------------------------------------------------
#  Timezone heuristics (deliberately incomplete; covers common cases)
# ---------------------------------------------------------------------------

_COUNTRY_TIMEZONES = {
    "US": ("America/New_York", "America/Chicago", "America/Denver",
           "America/Los_Angeles", "America/Phoenix", "America/Anchorage"),
    "BR": ("America/Sao_Paulo", "America/Manaus", "America/Recife",
           "America/Fortaleza", "America/Bahia"),
    "DE": ("Europe/Berlin",),
    "FR": ("Europe/Paris",),
    "GB": ("Europe/London",),
    "JP": ("Asia/Tokyo",),
    "CN": ("Asia/Shanghai", "Asia/Urumqi"),
    "IN": ("Asia/Kolkata",),
    "RU": ("Europe/Moscow", "Asia/Yekaterinburg", "Asia/Novosibirsk",
           "Asia/Vladivostok"),
}


def _timezone_plausible(country: str, tz: str) -> bool:
    """True iff `tz` is a known IANA zone for `country`.  We err on the
    side of plausible when the country isn't in our table (caller can
    pass a bigger table)."""
    if country.upper() not in _COUNTRY_TIMEZONES:
        return True
    return tz in _COUNTRY_TIMEZONES[country.upper()]


# ---------------------------------------------------------------------------
#  Validation
# ---------------------------------------------------------------------------

def check_coherence(p: FingerprintProfile) -> list[str]:
    """Return a list of human-readable issue strings.  Empty list = coherent."""
    issues: list[str] = []
    ua_browser, ua_major = _parse_ua(p.user_agent)
    ua_platform = _ua_platform(p.user_agent)
    ua_mobile = _ua_is_mobile(p.user_agent)

    # 1. TLS impersonation must match UA browser family + recent version
    if p.tls_impersonation:
        tls_browser, tls_major = _parse_tls_impersonation(p.tls_impersonation)
        if tls_browser is not None and ua_browser is not None:
            if tls_browser != ua_browser and not (
                tls_browser == "chrome" and ua_browser == "edge"):
                issues.append(
                    f"transport-vs-browser: UA = {ua_browser!r} but "
                    f"TLS impersonation = {tls_browser!r}")
            elif (tls_major is not None and ua_major is not None
                  and abs(tls_major - ua_major) > 5):
                issues.append(
                    f"transport-version-skew: UA reports {ua_browser} {ua_major} "
                    f"but TLS impersonates {tls_browser} {tls_major} (delta > 5)")

    # 2. Sec-CH-UA must include the UA's browser
    if p.sec_ch_ua and ua_browser:
        if ua_browser not in p.sec_ch_ua.lower():
            issues.append(
                f"sec-ch-ua-mismatch: header = {p.sec_ch_ua!r} but UA says {ua_browser}")

    # 3. Sec-CH-UA-Platform must match the UA platform
    if p.sec_ch_ua_platform and ua_platform:
        norm = p.sec_ch_ua_platform.strip().strip('"').lower()
        if ua_platform.lower() != norm and not (
            # Allow "macOS" vs "Mac OS X" variants
            (norm in ("macos", "mac os", "mac os x") and ua_platform == "macOS")):
            issues.append(
                f"platform-mismatch: Sec-CH-UA-Platform = {p.sec_ch_ua_platform!r} "
                f"but UA platform = {ua_platform!r}")

    # 4. Sec-CH-UA-Mobile must match UA mobility
    if p.sec_ch_ua_mobile:
        m = p.sec_ch_ua_mobile.strip().strip('"')
        claims_mobile = m in ("?1", "true", "1")
        if claims_mobile != ua_mobile:
            issues.append(
                f"mobile-mismatch: Sec-CH-UA-Mobile = {p.sec_ch_ua_mobile!r} "
                f"but UA is {'mobile' if ua_mobile else 'desktop'}")

    # 5. Timezone must be plausible for proxy country
    if p.timezone and p.proxy_country:
        if not _timezone_plausible(p.proxy_country, p.timezone):
            issues.append(
                f"timezone-vs-proxy: timezone = {p.timezone!r} but proxy "
                f"country = {p.proxy_country!r}  ({p.proxy_country} typically "
                f"uses {_COUNTRY_TIMEZONES.get(p.proxy_country.upper(), 'unknown')})")

    # 6. accept-language vs proxy country (very rough)
    if p.accept_language and p.proxy_country:
        primary = p.accept_language.split(",")[0].strip().lower()
        cc = p.proxy_country.lower()
        # If language explicitly carries a region tag, it should match the proxy CC
        if "-" in primary:
            lang_region = primary.split("-")[1].split(";")[0].strip()
            if lang_region != cc:
                # Not always wrong (a Brazilian using en-US is plausible) but flag for review
                issues.append(
                    f"language-region-vs-proxy: Accept-Language primary = "
                    f"{primary!r} (region {lang_region!r}) but proxy country = "
                    f"{p.proxy_country!r}  (not always wrong, but commonly inconsistent)")

    return issues


def is_coherent(p: FingerprintProfile) -> bool:
    """Convenience: True iff `check_coherence` returns no issues."""
    return not check_coherence(p)
