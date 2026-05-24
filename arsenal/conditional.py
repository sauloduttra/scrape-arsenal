"""Conditional GET cache for incremental scraping.

The HTTP spec (RFC 7232) defines two header pairs that let the client
ask "has this resource changed since I last saw it?" without downloading
the body:

  - **ETag / If-None-Match**       (opaque server-side fingerprint)
  - **Last-Modified / If-Modified-Since**  (timestamp-based)

If the resource hasn't changed, the server responds with
`304 Not Modified` + empty body.  We save the body from the previous
200 response on disk and return it on every 304.

For a monitoring crawler that re-checks 10,000 URLs every hour, this is
the difference between **transferring tens of GB/day vs tens of MB/day**.
And it's invisible to the target server -- 304 responses are explicitly
designed to be cheap.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import requests
from requests.models import Response


@dataclass
class CacheEntry:
    url:           str
    etag:          str | None
    last_modified: str | None
    body_path:     str

    def to_dict(self) -> dict:
        return {"url": self.url, "etag": self.etag,
                "last_modified": self.last_modified, "body_path": self.body_path}


class ConditionalSession:
    """`requests.Session` wrapper that automatically sends
    `If-None-Match` / `If-Modified-Since` headers based on what we've
    seen for this URL, and treats 304 responses transparently as the
    cached body.

    Usage:
        with ConditionalSession(cache_dir="./cache") as ses:
            resp = ses.get("https://example.com/feed")
            # resp.text always has the latest body
            # resp.status_code is 200 (fresh download) or 304 (cache hit)
            # ses.last_was_cached is True iff 304 was returned
    """

    def __init__(self, cache_dir: str = ".http-cache", *,
                 session: requests.Session | None = None):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._index_path = self.cache_dir / "index.json"
        self._session = session or requests.Session()
        self._index: dict[str, CacheEntry] = self._load_index()
        self.last_was_cached: bool = False
        # Telemetry counters (handy for benchmarks)
        self.stats = {"fresh": 0, "cached_304": 0, "no_validators": 0, "errors": 0}

    # ---- index persistence -----------------------------------------------

    def _load_index(self) -> dict[str, CacheEntry]:
        if not self._index_path.exists():
            return {}
        try:
            with self._index_path.open() as f:
                raw = json.load(f)
            return {k: CacheEntry(**v) for k, v in raw.items()}
        except (OSError, ValueError):
            return {}

    def _save_index(self) -> None:
        with self._index_path.open("w") as f:
            json.dump({k: v.to_dict() for k, v in self._index.items()}, f)

    # ---- body file naming ------------------------------------------------

    def _body_filename(self, url: str) -> str:
        h = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
        return str(self.cache_dir / f"body_{h}")

    # ---- the actual GET --------------------------------------------------

    def get(self, url: str, **kwargs) -> requests.Response:
        """Conditional GET.  Returns a `requests.Response`-like object
        whose `.text` is always the most-recent body (from cache on
        304)."""
        headers = dict(kwargs.pop("headers", None) or {})
        entry = self._index.get(url)
        if entry:
            if entry.etag:
                headers.setdefault("If-None-Match", entry.etag)
            if entry.last_modified:
                headers.setdefault("If-Modified-Since", entry.last_modified)

        try:
            resp = self._session.get(url, headers=headers, **kwargs)
        except requests.RequestException:
            self.stats["errors"] += 1
            raise

        if resp.status_code == 304 and entry and os.path.exists(entry.body_path):
            self.stats["cached_304"] += 1
            self.last_was_cached = True
            # Construct a fresh `Response` with the cached body so callers
            # see a 200 with the up-to-date content (rather than mutating
            # the server's 304 in place, which is fragile across mock
            # implementations).
            with open(entry.body_path, "rb") as f:
                body = f.read()
            cached = Response()
            cached.status_code = 200
            cached._content = body            # noqa: SLF001 -- requests sets it this way internally
            cached.url = url
            # Forward any useful headers the 304 actually carried
            try:
                cached.headers.update(resp.headers or {})
            except (AttributeError, TypeError):
                pass
            return cached

        if resp.status_code == 200:
            self.last_was_cached = False
            etag = resp.headers.get("ETag")
            lm   = resp.headers.get("Last-Modified")
            if etag or lm:
                body_path = self._body_filename(url)
                with open(body_path, "wb") as f:
                    f.write(resp.content)
                self._index[url] = CacheEntry(url=url, etag=etag,
                                              last_modified=lm,
                                              body_path=body_path)
                self._save_index()
                self.stats["fresh"] += 1
            else:
                self.stats["no_validators"] += 1
            return resp

        return resp

    def __enter__(self) -> "ConditionalSession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._save_index()
        self._session.close()
