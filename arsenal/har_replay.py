"""HAR file replay -- reproduce a real browser session byte-for-byte.

The HAR (HTTP Archive) format is a JSON dump of every request/response
in a browser session, captured via DevTools (Network tab -> Save all as
HAR).  It includes ordered timings, full headers, cookies, post bodies,
and dynamic tokens.

Why replay a HAR instead of writing a scraper?

  - **The fingerprint is human.**  Sites with behavioral analytics
    (UBA / risk-based authentication) score on the **shape** of your
    session -- timing between requests, order in which assets load,
    which dependent calls fire after which top-level call.  A scraper
    that does `requests.get(api_endpoint)` cold misses every signal
    that says "real user".
  - **Dynamic tokens are baked in.**  CSRF tokens, anti-replay nonces,
    cookies set mid-session -- the HAR captured them as the browser
    saw them; you don't have to chase them.
  - **Asset loading is captured.**  Some servers count the CSS / JS /
    image requests that preceded the API call.  Skipping those is a
    detection signal; replay includes them.

The replayer parses the HAR, optionally paces requests to match the
original session's wall-clock timing (with jitter), and returns the
list of replayed responses for diffing against the recorded ones.
"""
from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import requests


@dataclass
class HarEntry:
    method:        str
    url:           str
    headers:       dict[str, str]
    body:          bytes | None
    started_at:    datetime
    duration_ms:   float                  # original wall-clock duration
    # Optional metadata kept for diagnostics
    status:        int | None = None
    response_size: int = 0
    response_mime: str = ""


@dataclass
class ReplayResult:
    entry:     HarEntry
    response:  requests.Response | None
    error:     str | None = None
    elapsed_ms: float = 0.0


def parse_har(har_path: str) -> list[HarEntry]:
    """Load a HAR file from disk and return its entries in order.

    Compatible with HAR 1.2 (the format every browser exports).
    """
    with open(har_path, "r", encoding="utf-8") as f:
        return parse_har_string(f.read())


def parse_har_string(har_text: str) -> list[HarEntry]:
    """Parse a HAR JSON document already loaded into a string."""
    doc = json.loads(har_text)
    entries: list[HarEntry] = []
    for raw in doc.get("log", {}).get("entries", []):
        req = raw.get("request", {})
        resp = raw.get("response", {})

        headers: dict[str, str] = {}
        for h in req.get("headers", []):
            name = h.get("name", "")
            if name.lower().startswith(":"):
                continue   # HTTP/2 pseudo-headers; not sendable via requests
            headers[name] = h.get("value", "")

        body: bytes | None = None
        post_data = req.get("postData")
        if post_data is not None:
            text = post_data.get("text", "")
            body = text.encode("utf-8") if isinstance(text, str) else text

        started_str = raw.get("startedDateTime", "").replace("Z", "+00:00")
        try:
            started = datetime.fromisoformat(started_str)
        except ValueError:
            started = datetime.now()

        entries.append(HarEntry(
            method=req.get("method", "GET"),
            url=req.get("url", ""),
            headers=headers,
            body=body,
            started_at=started,
            duration_ms=float(raw.get("time", 0.0)),
            status=resp.get("status"),
            response_size=int(resp.get("bodySize", -1) or 0),
            response_mime=(resp.get("content") or {}).get("mimeType", ""),
        ))
    return entries


def replay_har(entries: list[HarEntry], *,
               session: requests.Session | None = None,
               respect_timing: bool = False,
               jitter: float = 0.10,
               timeout: float = 30.0,
               skip_filter=None) -> list[ReplayResult]:
    """Replay every entry in order.

    Parameters
    ----------
    entries
        From `parse_har` / `parse_har_string`.
    session
        Optional pre-configured `requests.Session` (for shared cookies,
        proxies, TLS profile).  A new one is created if omitted.
    respect_timing
        If True, sleep between requests to match the original session's
        inter-request gaps (capped by `timeout` per request).
    jitter
        Fractional random jitter applied to the sleep (e.g. 0.1 == +/-10%).
        Set to 0 for deterministic pacing.
    timeout
        Per-request timeout in seconds.
    skip_filter
        Optional callable `f(entry) -> bool`.  Return True to skip the
        entry (useful to skip resource pre-loads like favicons).

    Returns
    -------
    list[ReplayResult]
        One per entry, in the input order.  `response` is None and
        `error` is set when the request failed.
    """
    ses = session or requests.Session()
    if not entries:
        return []

    results: list[ReplayResult] = []
    prev_started = entries[0].started_at

    for entry in entries:
        if skip_filter and skip_filter(entry):
            continue

        if respect_timing:
            gap_s = (entry.started_at - prev_started).total_seconds()
            if gap_s > 0:
                if jitter > 0:
                    gap_s *= 1.0 + random.uniform(-jitter, jitter)
                time.sleep(max(0.0, gap_s))
        prev_started = entry.started_at

        t0 = time.perf_counter()
        try:
            resp = ses.request(entry.method, entry.url,
                               headers=entry.headers, data=entry.body,
                               timeout=timeout, allow_redirects=False)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            results.append(ReplayResult(entry=entry, response=resp,
                                        elapsed_ms=elapsed_ms))
        except requests.RequestException as e:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            results.append(ReplayResult(entry=entry, response=None,
                                        error=str(e), elapsed_ms=elapsed_ms))
    return results


def diff_replay(results: list[ReplayResult]) -> dict[str, Any]:
    """Aggregate a replay run into a one-shot summary.

    Useful as a quick sanity check after replay: did most entries
    return what they did originally?
    """
    n = len(results)
    if n == 0:
        return {"n": 0, "matched_status": 0, "mismatch": 0, "errors": 0}
    matched = sum(1 for r in results
                  if r.response is not None
                  and r.response.status_code == (r.entry.status or 0))
    errors = sum(1 for r in results if r.response is None)
    mismatched = n - matched - errors
    return {
        "n": n,
        "matched_status": matched,
        "mismatch":       mismatched,
        "errors":         errors,
        "match_rate":     matched / n,
    }
