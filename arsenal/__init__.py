"""scrape-arsenal - advanced scraping techniques most tutorials miss.

v0.1.0 modules (extraction + crawl efficiency):
  1. arsenal.structured  - JSON-LD + microdata + RDFa harvester
  2. arsenal.sitemap     - sitemap.xml deep crawler with index recursion
  3. arsenal.graphql     - GraphQL endpoint discovery + introspection
  4. arsenal.bloom       - Bloom filter for URL dedup at scale
  5. arsenal.conditional - HTTP conditional GET (ETag / If-Modified-Since)

v0.2.0 modules (evasion + production hardening):
  6. arsenal.har_replay     - replay a real browser session from a HAR file
  7. arsenal.honeypot       - detect invisible / trap elements before clicking
  8. arsenal.fingerprint    - three-layer fingerprint coherence validator
  9. arsenal.observability  - structured error classification + session lifetime
"""
from arsenal.bloom import BloomFilter
from arsenal.conditional import ConditionalSession
from arsenal.fingerprint import (
    FingerprintProfile,
    check_coherence,
    is_coherent,
)
from arsenal.graphql import (
    GraphQLEndpoint,
    discover_graphql_endpoints,
    introspect,
)
from arsenal.har_replay import (
    HarEntry,
    ReplayResult,
    diff_replay,
    parse_har,
    parse_har_string,
    replay_har,
)
from arsenal.honeypot import (
    HoneypotSuspect,
    detect_honeypots,
    is_safe_link,
)
from arsenal.observability import (
    ScrapeEvent,
    ScrapeLogger,
    SessionLifetime,
    classify,
)
from arsenal.sitemap import iter_sitemap_urls, parse_robots_sitemaps
from arsenal.structured import (
    extract_jsonld,
    extract_microdata,
    extract_rdfa,
    harvest_all,
)

__all__ = [
    # v0.1.0
    "extract_jsonld",
    "extract_microdata",
    "extract_rdfa",
    "harvest_all",
    "iter_sitemap_urls",
    "parse_robots_sitemaps",
    "discover_graphql_endpoints",
    "introspect",
    "GraphQLEndpoint",
    "BloomFilter",
    "ConditionalSession",
    # v0.2.0
    "HarEntry",
    "ReplayResult",
    "parse_har",
    "parse_har_string",
    "replay_har",
    "diff_replay",
    "HoneypotSuspect",
    "detect_honeypots",
    "is_safe_link",
    "FingerprintProfile",
    "check_coherence",
    "is_coherent",
    "ScrapeEvent",
    "ScrapeLogger",
    "SessionLifetime",
    "classify",
]

__version__ = "0.2.0"
