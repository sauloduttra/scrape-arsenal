"""Tests for the observability primitives."""
from __future__ import annotations

from unittest.mock import MagicMock

from arsenal.observability import (
    ScrapeLogger,
    SessionLifetime,
    classify,
)


def _resp(status=200, body=b"ok", url="https://example.com/"):
    r = MagicMock()
    r.status_code = status
    r.content = body
    r.text = body.decode("utf-8", errors="ignore")
    r.url = url
    r.request = MagicMock(method="GET")
    return r


# ---------------------------------------------------------------------------
#  classify()
# ---------------------------------------------------------------------------

def test_classify_ok_200():
    assert classify(_resp(status=200, body=b"<html>hello</html>")) == "ok"


def test_classify_429_is_rate_limit():
    assert classify(_resp(status=429, body=b"Too Many Requests")) == "rate-limit"


def test_classify_403_with_cloudflare_marker():
    body = b"<html>Checking your browser before accessing example.com</html>"
    assert classify(_resp(status=403, body=body)) == "cloudflare"


def test_classify_403_plain_forbidden():
    assert classify(_resp(status=403, body=b"Forbidden")) == "forbidden"


def test_classify_200_with_captcha_in_body():
    """Cloudflare often serves the challenge with HTTP 200 + JS."""
    body = b'<script src="//www.google.com/recaptcha/g-recaptcha.js"></script>'
    assert classify(_resp(status=200, body=body)) == "captcha"


def test_classify_503_behavior_challenge():
    body = b"<html>px-captcha challenge here</html>"
    assert classify(_resp(status=503, body=body)) == "behavior-challenge"


def test_classify_404():
    assert classify(_resp(status=404)) == "not-found"


def test_classify_500_server_error():
    assert classify(_resp(status=500)) == "server-error"


def test_classify_none_means_network():
    assert classify(None) == "network"


# ---------------------------------------------------------------------------
#  ScrapeLogger
# ---------------------------------------------------------------------------

def test_logger_records_events_in_order():
    logger = ScrapeLogger()
    logger.record(_resp(status=200), elapsed_ms=50.0)
    logger.record(_resp(status=429), elapsed_ms=15.0)
    logger.record(_resp(status=200), elapsed_ms=70.0)
    assert len(logger.events) == 3
    by_class = logger.by_class()
    assert by_class["ok"] == 2
    assert by_class["rate-limit"] == 1


def test_logger_latency_percentiles():
    """100 samples 1..100 ms; percentiles unambiguous with nearest-rank
    convention (int(p * (n-1)))."""
    logger = ScrapeLogger()
    for ms in range(1, 101):
        logger.record(_resp(status=200), elapsed_ms=float(ms))
    pcts = logger.latency_percentiles()
    # nearest-rank: p50 -> index 49 -> 50 ms,  p95 -> index 94 -> 95 ms
    assert pcts["p50"] == 50.0
    assert pcts["p95"] == 95.0
    assert pcts["p99"] == 99.0


def test_logger_summary_has_ok_rate():
    logger = ScrapeLogger()
    logger.record(_resp(status=200), elapsed_ms=20)
    logger.record(_resp(status=200), elapsed_ms=20)
    logger.record(_resp(status=403), elapsed_ms=20)
    summary = logger.summary()
    assert summary["total"] == 3
    assert summary["ok_rate"] == 2 / 3


# ---------------------------------------------------------------------------
#  SessionLifetime
# ---------------------------------------------------------------------------

def test_session_lifetime_counts_oks_before_block():
    logger = ScrapeLogger()
    sl = SessionLifetime()

    # Profile A: 5 OKs then blocked
    for _ in range(5):
        ev = logger.record(_resp(status=200), elapsed_ms=20, profile_id="A")
        sl.feed(ev)
    blocked = logger.record(_resp(status=403, body=b"blocked"), elapsed_ms=20, profile_id="A")
    sl.feed(blocked)
    # Subsequent events on the same profile should not change the report
    sl.feed(logger.record(_resp(status=200), elapsed_ms=20, profile_id="A"))

    report = sl.report()
    assert report["A"]["ok_before_first_block"] == 5
    assert report["A"]["still_alive"] is False


def test_session_lifetime_still_alive_profile():
    logger = ScrapeLogger()
    sl = SessionLifetime()
    for _ in range(3):
        sl.feed(logger.record(_resp(status=200), elapsed_ms=20, profile_id="B"))
    report = sl.report()
    assert report["B"]["ok_before_first_block"] == 3
    assert report["B"]["still_alive"] is True


def test_session_lifetime_isolates_profiles():
    logger = ScrapeLogger()
    sl = SessionLifetime()
    # A: 2 OKs then blocked
    for _ in range(2):
        sl.feed(logger.record(_resp(status=200), elapsed_ms=20, profile_id="A"))
    sl.feed(logger.record(_resp(status=403), elapsed_ms=20, profile_id="A"))
    # B: 10 OKs, no block
    for _ in range(10):
        sl.feed(logger.record(_resp(status=200), elapsed_ms=20, profile_id="B"))

    report = sl.report()
    assert report["A"]["ok_before_first_block"] == 2
    assert report["A"]["still_alive"] is False
    assert report["B"]["ok_before_first_block"] == 10
    assert report["B"]["still_alive"] is True
