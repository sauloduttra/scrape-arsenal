"""Sitemap.xml deep crawler with sitemap-index recursion.

A sitemap can be a plain list of <url> entries OR a sitemap-index
pointing to other sitemaps (which themselves can be more indices, up to
50,000 sub-sitemaps each in the spec).  Naive tutorials parse a flat
sitemap and miss everything reachable through the index hierarchy.

This crawler:

  1. Reads robots.txt to discover all `Sitemap:` directives
  2. Recurses through sitemap-index files
  3. Deduplicates URLs via Bloom filter (RAM-efficient at scale)
  4. Streams as an iterator -- never holds millions of URLs in memory
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator
from urllib.parse import urljoin, urlparse

import requests
from lxml import etree

from arsenal.bloom import BloomFilter


# Sitemap.xml uses the sitemap protocol XML namespace
_SM_NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}


@dataclass(frozen=True)
class SitemapUrl:
    loc:        str
    lastmod:    str | None = None
    changefreq: str | None = None
    priority:   float | None = None


def parse_robots_sitemaps(robots_txt: str) -> list[str]:
    """Extract every `Sitemap:` line from a robots.txt body.

    The spec is case-insensitive for the directive name."""
    out = []
    for line in robots_txt.splitlines():
        m = re.match(r"^\s*sitemap\s*:\s*(\S+)", line, re.IGNORECASE)
        if m:
            out.append(m.group(1).strip())
    return out


def fetch_robots_sitemaps(base_url: str, session: requests.Session | None = None,
                          timeout: float = 10.0) -> list[str]:
    """Fetch <base_url>/robots.txt and return all Sitemap URLs declared."""
    ses = session or requests.Session()
    parsed = urlparse(base_url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        resp = ses.get(robots_url, timeout=timeout)
        if resp.status_code != 200:
            return []
        return parse_robots_sitemaps(resp.text)
    except requests.RequestException:
        return []


def iter_sitemap_urls(start_url: str, *, session: requests.Session | None = None,
                      max_urls: int = 10_000_000, fpr: float = 0.001,
                      timeout: float = 30.0) -> Iterator[SitemapUrl]:
    """Yield every unique SitemapUrl reachable from `start_url`.

    `start_url` may be a sitemap.xml, a sitemap-index.xml, or even a
    site root (we'll then auto-discover from robots.txt).

    Memory: O(m_bits) of Bloom + O(depth) recursion stack -- not O(N).
    """
    ses = session or requests.Session()
    seen = BloomFilter.optimal(capacity=max_urls, fpr=fpr)

    # If they gave us a site root, find sitemaps via robots.txt
    parsed = urlparse(start_url)
    is_xml = start_url.endswith(".xml") or start_url.endswith(".xml.gz")
    queue: list[str] = []
    if is_xml:
        queue.append(start_url)
    else:
        queue.extend(fetch_robots_sitemaps(start_url, ses, timeout))
        if not queue:
            # Fall back to the common default location
            default = f"{parsed.scheme}://{parsed.netloc}/sitemap.xml"
            queue.append(default)

    visited_sitemaps: set[str] = set()

    while queue:
        sm_url = queue.pop()
        if sm_url in visited_sitemaps:
            continue
        visited_sitemaps.add(sm_url)
        try:
            r = ses.get(sm_url, timeout=timeout)
            if r.status_code != 200 or not r.content:
                continue
            content = r.content
        except requests.RequestException:
            continue

        # Detect: sitemap-index (contains <sitemap><loc>...</loc></sitemap>)
        #         vs urlset (contains <url><loc>...</loc></url>)
        try:
            root = etree.fromstring(content)
        except etree.XMLSyntaxError:
            continue
        local = etree.QName(root).localname

        if local == "sitemapindex":
            # Add all sub-sitemaps to the queue (recursive)
            for sm in root.findall("s:sitemap", _SM_NS):
                loc = sm.findtext("s:loc", default="", namespaces=_SM_NS).strip()
                if loc and loc not in visited_sitemaps:
                    queue.append(loc)
        elif local == "urlset":
            for u in root.findall("s:url", _SM_NS):
                loc = u.findtext("s:loc", default="", namespaces=_SM_NS).strip()
                if not loc:
                    continue
                if loc in seen:
                    continue
                seen.add(loc)
                lastmod    = (u.findtext("s:lastmod",    namespaces=_SM_NS) or None)
                changefreq = (u.findtext("s:changefreq", namespaces=_SM_NS) or None)
                pri_text   = u.findtext("s:priority",   namespaces=_SM_NS)
                priority = float(pri_text) if pri_text else None
                yield SitemapUrl(loc=loc, lastmod=lastmod,
                                 changefreq=changefreq, priority=priority)
