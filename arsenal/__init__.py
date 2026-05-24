"""scrape-arsenal - five advanced scraping techniques most tutorials miss.

  1. arsenal.structured  - JSON-LD + microdata + RDFa harvester
  2. arsenal.sitemap     - sitemap.xml deep crawler with index recursion
  3. arsenal.graphql     - GraphQL endpoint discovery + introspection
  4. arsenal.bloom       - Bloom filter for URL dedup at scale
  5. arsenal.conditional - HTTP conditional GET (ETag / If-Modified-Since)
"""
from arsenal.bloom import BloomFilter
from arsenal.conditional import ConditionalSession
from arsenal.graphql import (
    GraphQLEndpoint,
    discover_graphql_endpoints,
    introspect,
)
from arsenal.sitemap import iter_sitemap_urls, parse_robots_sitemaps
from arsenal.structured import (
    extract_jsonld,
    extract_microdata,
    extract_rdfa,
    harvest_all,
)

__all__ = [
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
]

__version__ = "0.1.0"
