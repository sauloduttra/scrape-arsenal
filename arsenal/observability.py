"""Observability primitives for production scrapers.

What makes a scraper survive in production isn't clever evasion -- it's
**knowing what happened when something failed**.  The 5 AM debugging
session that follows a silent block goes very differently if you have
categorized error counters than if you have a stack trace and a
disabled session.

This module provides:

  - `classify(response)`: maps an HTTP response to a coarse error class
    (`ok`, `rate-limit`, `cloudflare-block`, `behavior-challenge`,
    `captcha`, `forbidden`, `not-found`, `server-error`, `redirect`,
    `other`).  Same vocabulary across all your scrapers.
  - `ScrapeLogger`: structured per-request event log + counters + p50/p95
    latency tracking, ready to dump to JSON for shipping to your log
    pipeline.
  - `SessionLifetime`: tracks how long a given session/identity stays
    alive (count of OK responses) before its first challenge -- the
    metric that tells you which fingerprint profile is working.
"""
from __future__ import annotations

import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

import requests


# ---------------------------------------------------------------------------
#  Classification
# ---------------------------------------------------------------------------

# Substring markers used to upgrade plain HTTP codes into specific classes
_BODY_MARKERS: dict[str, str] = {
    "cloudflare-block":     "checking your browser",
    "cloudflare-block-2":   "cf-chl-bypass",
    "captcha":              "g-recaptcha",
    "captcha-h":            "hcaptcha.com",
    "captcha-turnstile":    "cdn-cgi/challenge-platform/h/b/turnstile",
    "behavior-challenge":   "px-captcha",
    "datadome":             "datado.me",
    "akamai":               "_abck",         # the Akamai bot manager cookie name
}


def classify(resp: requests.Response | None) -> str:
    """Map a response to a coarse error class string.

    A scraper that consistently logs to this taxonomy can build
    dashboards comparing rate-limit-rate / cloudflare-rate / etc.
    across (target_site x fingerprint_profile x proxy_pool) without
    coordinating vocabularies across crawlers.
    """
    if resp is None:
        return "network"

    text = (resp.text or "")[:8192].lower()  # don't scan multi-MB bodies

    status = resp.status_code
    if status == 429:
        return "rate-limit"
    if status == 403:
        for cls, marker in _BODY_MARKERS.items():
            if marker in text:
                return cls.split("-")[0] if "-" in cls else cls
        return "forbidden"
    if status == 503:
        if "challenge" in text or "px-captcha" in text:
            return "behavior-challenge"
        return "service-unavailable"
    if status == 404:
        return "not-found"
    if 500 <= status < 600:
        return "server-error"
    if 300 <= status < 400:
        return "redirect"
    if 200 <= status < 300:
        # Look for in-body challenges even when status is 200 (Cloudflare
        # often serves challenges with 200 and JS that submits)
        for cls, marker in _BODY_MARKERS.items():
            if marker in text:
                return cls.split("-")[0] if "-" in cls else cls
        return "ok"
    return "other"


# ---------------------------------------------------------------------------
#  Event log
# ---------------------------------------------------------------------------

@dataclass
class ScrapeEvent:
    url:          str
    method:       str
    status:       int | None
    error_class:  str
    elapsed_ms:   float
    bytes_in:     int
    profile_id:   str | None = None
    timestamp:    float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url, "method": self.method, "status": self.status,
            "error_class": self.error_class, "elapsed_ms": self.elapsed_ms,
            "bytes_in": self.bytes_in, "profile_id": self.profile_id,
            "timestamp": self.timestamp,
        }


class ScrapeLogger:
    """In-process structured event log.

    Usage:
        logger = ScrapeLogger()
        t0 = time.perf_counter()
        resp = session.get(url)
        logger.record(resp, elapsed_ms=(time.perf_counter()-t0)*1000)
        ...
        print(logger.summary())
    """

    def __init__(self) -> None:
        self.events: list[ScrapeEvent] = []

    def record(self, resp: requests.Response | None, *, elapsed_ms: float,
               profile_id: str | None = None) -> ScrapeEvent:
        cls = classify(resp)
        ev = ScrapeEvent(
            url=(resp.url if resp is not None else ""),
            method=(resp.request.method if (resp is not None and resp.request) else "GET"),
            status=(resp.status_code if resp is not None else None),
            error_class=cls,
            elapsed_ms=elapsed_ms,
            bytes_in=(len(resp.content) if resp is not None and resp.content else 0),
            profile_id=profile_id,
        )
        self.events.append(ev)
        return ev

    # --- aggregates -------------------------------------------------------

    def by_class(self) -> dict[str, int]:
        return dict(Counter(e.error_class for e in self.events))

    def latency_percentiles(self) -> dict[str, float]:
        if not self.events:
            return {"p50": 0.0, "p95": 0.0, "p99": 0.0}
        ts = sorted(e.elapsed_ms for e in self.events)
        n = len(ts)
        return {
            "p50": ts[int(0.50 * (n - 1))],
            "p95": ts[int(0.95 * (n - 1))],
            "p99": ts[int(0.99 * (n - 1))],
        }

    def summary(self) -> dict[str, Any]:
        return {
            "total": len(self.events),
            "by_class": self.by_class(),
            "latency_ms": self.latency_percentiles(),
            "ok_rate": (sum(1 for e in self.events if e.error_class == "ok")
                        / max(1, len(self.events))),
        }


# ---------------------------------------------------------------------------
#  Session lifetime tracker
# ---------------------------------------------------------------------------

class SessionLifetime:
    """Per-profile session lifetime tracker.

    Tracks, for each declared `profile_id`, how many OK responses we
    saw before the first non-OK class.  Use it to compare which
    fingerprint configurations survive longest in production.
    """

    def __init__(self) -> None:
        self._ok_count: dict[str, int] = defaultdict(int)
        self._died_at:  dict[str, int] = {}    # profile_id -> ok_count when first failed

    def feed(self, event: ScrapeEvent) -> None:
        pid = event.profile_id or "_default"
        if pid in self._died_at:
            return    # already counted; don't double-record
        if event.error_class == "ok":
            self._ok_count[pid] += 1
        else:
            self._died_at[pid] = self._ok_count[pid]

    def report(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        all_pids = set(self._ok_count) | set(self._died_at)
        for pid in all_pids:
            out[pid] = {
                "ok_before_first_block": self._died_at.get(pid, self._ok_count.get(pid, 0)),
                "still_alive": pid not in self._died_at,
            }
        return out
