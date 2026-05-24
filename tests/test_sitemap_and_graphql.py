"""Tests for sitemap parsing helpers and GraphQL endpoint discovery.

We avoid the network: sitemap iteration is exercised via a mocked
session, GraphQL endpoint scanning is pure-string.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from arsenal.graphql import discover_graphql_endpoints
from arsenal.sitemap import (
    SitemapUrl,
    iter_sitemap_urls,
    parse_robots_sitemaps,
)


FIXTURE_DIR = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
#  robots.txt parsing
# ---------------------------------------------------------------------------

def test_parse_robots_sitemaps_case_insensitive():
    robots = """
User-agent: *
Allow: /
sitemap: https://example.com/a.xml
Sitemap: https://example.com/b.xml
SITEMAP:   https://example.com/c.xml
    """
    out = parse_robots_sitemaps(robots)
    assert out == [
        "https://example.com/a.xml",
        "https://example.com/b.xml",
        "https://example.com/c.xml",
    ]


def test_parse_robots_sitemaps_empty_when_no_directives():
    robots = "User-agent: *\nDisallow: /private/\n"
    assert parse_robots_sitemaps(robots) == []


# ---------------------------------------------------------------------------
#  Sitemap iteration (with mocked HTTP)
# ---------------------------------------------------------------------------

def _make_mock_session(url_to_content: dict[str, bytes]):
    ses = MagicMock()

    def _get(url, timeout=30):
        resp = MagicMock()
        if url in url_to_content:
            resp.status_code = 200
            resp.content = url_to_content[url]
            resp.text = url_to_content[url].decode("utf-8", errors="ignore")
        else:
            resp.status_code = 404
            resp.content = b""
            resp.text = ""
        return resp

    ses.get.side_effect = _get
    return ses


def test_iter_sitemap_urls_flat_urlset():
    fix = (FIXTURE_DIR / "sitemap_urls.xml").read_bytes()
    ses = _make_mock_session({
        "https://example.com/sitemap.xml": fix,
    })
    urls = list(iter_sitemap_urls("https://example.com/sitemap.xml", session=ses))
    assert len(urls) == 3
    locs = [u.loc for u in urls]
    assert "https://example.com/page-1" in locs
    assert urls[0].lastmod == "2026-05-15"
    assert urls[0].priority == 0.8
    assert urls[0].changefreq == "weekly"


def test_iter_sitemap_urls_recurses_into_index():
    index = (FIXTURE_DIR / "sitemap_index.xml").read_bytes()
    urls_2024 = b"""<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://example.com/post/a</loc></url>
          <url><loc>https://example.com/post/b</loc></url>
        </urlset>"""
    urls_2025 = b"""<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://example.com/post/c</loc></url>
        </urlset>"""
    urls_products = b"""<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://example.com/product/x</loc></url>
          <url><loc>https://example.com/product/y</loc></url>
          <url><loc>https://example.com/product/x</loc></url> <!-- duplicate -->
        </urlset>"""
    ses = _make_mock_session({
        "https://example.com/main.xml": index,
        "https://example.com/sitemaps/posts-2024.xml": urls_2024,
        "https://example.com/sitemaps/posts-2025.xml": urls_2025,
        "https://example.com/sitemaps/products.xml": urls_products,
    })
    urls = list(iter_sitemap_urls("https://example.com/main.xml", session=ses))
    # 2 + 1 + 2 = 5 unique (duplicate filtered by Bloom)
    locs = sorted(u.loc for u in urls)
    assert locs == [
        "https://example.com/post/a",
        "https://example.com/post/b",
        "https://example.com/post/c",
        "https://example.com/product/x",
        "https://example.com/product/y",
    ]


# ---------------------------------------------------------------------------
#  GraphQL endpoint discovery
# ---------------------------------------------------------------------------

def test_graphql_finds_apollo_config_endpoint():
    html = (FIXTURE_DIR / "graphql_apollo.html").read_text(encoding="utf-8")
    endpoints = discover_graphql_endpoints(html, "https://app.example.com/")
    urls = [e.url for e in endpoints]
    # Should detect the api.example.com/graphql URL from inline JS
    assert any("api.example.com/graphql" in u for u in urls)
    # Highest-confidence endpoint comes first
    assert endpoints[0].confidence >= 0.9


def test_graphql_includes_default_paths_as_low_confidence():
    """Even without any in-page hint, common /graphql defaults should be
    suggested at low confidence so callers can probe them."""
    html = "<html><body>no GraphQL here</body></html>"
    endpoints = discover_graphql_endpoints(html, "https://example.com/")
    paths = {e.url for e in endpoints}
    assert "https://example.com/graphql" in paths
    assert "https://example.com/api/graphql" in paths
    # All defaults should be tagged low confidence
    for e in endpoints:
        if e.source == "default-path":
            assert e.confidence < 0.5
