"""Tests for HAR parsing and replay."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from arsenal.har_replay import (
    HarEntry,
    diff_replay,
    parse_har,
    parse_har_string,
    replay_har,
)


FIX = Path(__file__).parent / "fixtures"


def test_parse_har_loads_two_entries():
    entries = parse_har(str(FIX / "session.har"))
    assert len(entries) == 2
    assert entries[0].method == "GET"
    assert entries[0].url == "https://example.com/"
    assert entries[1].method == "POST"
    assert entries[1].url == "https://example.com/api/login"


def test_parse_har_extracts_headers_and_body():
    entries = parse_har(str(FIX / "session.har"))
    # POST has a JSON body
    post = entries[1]
    assert post.body is not None
    assert b"alice" in post.body
    assert post.headers["Content-Type"] == "application/json"


def test_parse_har_strips_pseudo_headers():
    """HTTP/2 pseudo-headers like :authority cannot be sent by requests;
    parser must drop them."""
    entries = parse_har(str(FIX / "session.har"))
    for entry in entries:
        for hname in entry.headers:
            assert not hname.startswith(":")


def test_parse_har_metadata_status_size_mime():
    entries = parse_har(str(FIX / "session.har"))
    assert entries[0].status == 200
    assert entries[0].response_size == 1024
    assert entries[0].response_mime == "text/html"


def test_replay_har_calls_session_in_order():
    entries = parse_har(str(FIX / "session.har"))
    mock_session = MagicMock()
    fake_resp = MagicMock(status_code=200, content=b"ok")
    mock_session.request.return_value = fake_resp

    results = replay_har(entries, session=mock_session, respect_timing=False)
    assert len(results) == 2
    # Calls happened in order
    calls = mock_session.request.call_args_list
    assert calls[0].args[0] == "GET"
    assert calls[1].args[0] == "POST"
    # POST body forwarded
    assert calls[1].kwargs["data"] is not None
    assert b"alice" in calls[1].kwargs["data"]


def test_replay_har_handles_network_errors_gracefully():
    import requests as _r
    entries = parse_har(str(FIX / "session.har"))
    mock_session = MagicMock()
    mock_session.request.side_effect = _r.ConnectionError("blocked")
    results = replay_har(entries, session=mock_session)
    assert all(r.response is None for r in results)
    assert all(r.error is not None for r in results)


def test_replay_har_skip_filter():
    entries = parse_har(str(FIX / "session.har"))
    mock_session = MagicMock()
    mock_session.request.return_value = MagicMock(status_code=200, content=b"")
    # Skip POSTs
    results = replay_har(entries, session=mock_session,
                         skip_filter=lambda e: e.method == "POST")
    assert len(results) == 1
    assert results[0].entry.method == "GET"


def test_diff_replay_summary():
    entries = parse_har(str(FIX / "session.har"))
    mock_session = MagicMock()
    # First call -> 200 (matches), second -> 500 (mismatch)
    mock_session.request.side_effect = [
        MagicMock(status_code=200, content=b""),
        MagicMock(status_code=500, content=b""),
    ]
    results = replay_har(entries, session=mock_session)
    diff = diff_replay(results)
    assert diff["n"] == 2
    assert diff["matched_status"] == 1
    assert diff["mismatch"] == 1
    assert diff["match_rate"] == 0.5


def test_parse_har_string_directly():
    raw = (FIX / "session.har").read_text(encoding="utf-8")
    entries = parse_har_string(raw)
    assert len(entries) == 2


def test_empty_har_returns_empty_replay():
    results = replay_har([])
    assert results == []
