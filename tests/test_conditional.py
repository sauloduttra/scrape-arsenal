"""Tests for the conditional GET cache."""
from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from arsenal.conditional import ConditionalSession


def _make_resp(status: int = 200, body: bytes = b"hello",
               etag: str | None = None, last_modified: str | None = None):
    r = MagicMock()
    r.status_code = status
    r.content = body
    r.text = body.decode(errors="ignore")
    r.headers = {}
    if etag:
        r.headers["ETag"] = etag
    if last_modified:
        r.headers["Last-Modified"] = last_modified
    return r


def test_first_request_is_fresh_and_caches_validators():
    with tempfile.TemporaryDirectory() as tmpdir:
        mock_session = MagicMock()
        mock_session.get.return_value = _make_resp(
            status=200, body=b"v1", etag='"abc"',
            last_modified="Wed, 01 May 2026 00:00:00 GMT",
        )
        ses = ConditionalSession(cache_dir=tmpdir, session=mock_session)
        resp = ses.get("https://example.com/feed")
        assert resp.status_code == 200
        assert resp.text == "v1"
        assert ses.last_was_cached is False
        assert ses.stats["fresh"] == 1
        # Index now has the validators
        index_path = Path(tmpdir) / "index.json"
        assert index_path.exists()


def test_304_returns_cached_body_transparently():
    with tempfile.TemporaryDirectory() as tmpdir:
        mock_session = MagicMock()
        # First call: fresh 200
        mock_session.get.return_value = _make_resp(
            status=200, body=b"v1", etag='"abc"',
        )
        ses = ConditionalSession(cache_dir=tmpdir, session=mock_session)
        ses.get("https://example.com/feed")
        # Second call: server says 304
        mock_session.get.return_value = _make_resp(status=304, body=b"")
        resp = ses.get("https://example.com/feed")
        # Transparent: status looks 200, body is the cached one
        assert resp.status_code == 200
        assert resp.content == b"v1"
        assert ses.last_was_cached is True
        assert ses.stats["cached_304"] == 1


def test_no_validators_does_not_cache():
    """If the server returns 200 but no ETag and no Last-Modified, we
    shouldn't even try to cache it -- there's no way to revalidate."""
    with tempfile.TemporaryDirectory() as tmpdir:
        mock_session = MagicMock()
        mock_session.get.return_value = _make_resp(status=200, body=b"v1")
        ses = ConditionalSession(cache_dir=tmpdir, session=mock_session)
        ses.get("https://example.com/feed")
        assert ses.stats["no_validators"] == 1
        # No index entry
        assert ses._index == {}


def test_if_none_match_header_is_sent_on_revisit():
    with tempfile.TemporaryDirectory() as tmpdir:
        mock_session = MagicMock()
        mock_session.get.return_value = _make_resp(
            status=200, body=b"v1", etag='"first-etag"',
        )
        ses = ConditionalSession(cache_dir=tmpdir, session=mock_session)
        ses.get("https://example.com/feed")
        # Second call: check headers sent
        ses.get("https://example.com/feed")
        call_kwargs = mock_session.get.call_args.kwargs
        assert call_kwargs["headers"]["If-None-Match"] == '"first-etag"'


def test_index_survives_session_close_and_reopen():
    """Persisting the cache across runs is the whole point."""
    with tempfile.TemporaryDirectory() as tmpdir:
        mock_session_1 = MagicMock()
        mock_session_1.get.return_value = _make_resp(
            status=200, body=b"v1", etag='"persisted"',
        )
        with ConditionalSession(cache_dir=tmpdir, session=mock_session_1) as ses1:
            ses1.get("https://example.com/feed")

        # New session, fresh process emulated
        mock_session_2 = MagicMock()
        mock_session_2.get.return_value = _make_resp(status=304)
        with ConditionalSession(cache_dir=tmpdir, session=mock_session_2) as ses2:
            resp = ses2.get("https://example.com/feed")
            assert ses2.last_was_cached is True
            assert resp.content == b"v1"
