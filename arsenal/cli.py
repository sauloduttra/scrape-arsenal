"""Unified CLI: `python -m arsenal <url>` runs every detector on the URL
and prints a concise summary.

Example:
    python -m arsenal https://en.wikipedia.org/wiki/Python_(programming_language)
"""
from __future__ import annotations

import argparse
import json
import sys
from urllib.parse import urlparse

import requests

from arsenal.graphql import discover_graphql_endpoints, introspect
from arsenal.sitemap import iter_sitemap_urls
from arsenal.structured import harvest_all


def _section(title: str) -> None:
    print()
    print("=" * 72)
    print(f" {title}")
    print("=" * 72)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="arsenal",
                                 description="Run every scrape-arsenal detector on a URL.")
    ap.add_argument("url", help="Target URL to inspect")
    ap.add_argument("--sitemap-max", type=int, default=50,
                    help="Print at most N URLs from the sitemap crawl (default 50)")
    ap.add_argument("--gql-introspect", action="store_true",
                    help="Try the introspection query on the highest-confidence GraphQL endpoint")
    args = ap.parse_args(argv)

    print(f"Target: {args.url}")
    try:
        resp = requests.get(args.url, timeout=15.0,
                            headers={"User-Agent": "scrape-arsenal/0.1"})
    except requests.RequestException as e:
        print(f"  [!] fetch failed: {e}")
        return 1
    html = resp.text
    print(f"  HTTP {resp.status_code}    {len(html):,} bytes")

    # 1) Structured data ------------------------------------------------------
    _section("1. Structured data (JSON-LD + microdata + RDFa)")
    harvest = harvest_all(html)
    for kind, items in harvest.items():
        print(f"  {kind:10s}  {len(items):4d} item(s)")
        for it in items[:3]:
            t = it.get("@type", "?")
            name = it.get("name") or it.get("headline") or it.get("@id") or ""
            print(f"      - {t}  {name[:60]}")
        if len(items) > 3:
            print(f"      ... +{len(items)-3} more")

    # 2) GraphQL --------------------------------------------------------------
    _section("2. GraphQL endpoint discovery")
    parsed = urlparse(args.url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    endpoints = discover_graphql_endpoints(html, base)
    for ep in endpoints[:5]:
        print(f"  {ep}")
    if not endpoints:
        print("  (no candidates found)")

    if args.gql_introspect and endpoints:
        top = endpoints[0]
        print(f"\n  Trying introspection on {top.url} ...")
        intro = introspect(top.url)
        if intro:
            print(f"    {intro.summary()}")
        else:
            print("    (failed or introspection disabled)")

    # 3) Sitemap --------------------------------------------------------------
    _section("3. Sitemap deep crawl")
    n = 0
    print(f"  Walking sitemap tree from {base}/ ...")
    try:
        for u in iter_sitemap_urls(base):
            n += 1
            if n <= args.sitemap_max:
                lm = f" (lastmod: {u.lastmod})" if u.lastmod else ""
                print(f"    {u.loc}{lm}")
            if n >= 50_000:
                print(f"    ... stopping at 50,000 URLs (bump cap if needed)")
                break
        print(f"  total URLs discovered: {n}")
    except KeyboardInterrupt:
        print(f"  interrupted at {n}")

    print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
