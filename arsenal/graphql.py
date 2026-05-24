"""GraphQL endpoint discovery + introspection.

Modern SPAs (Shopify, GitHub, Twitter clones, anything built with
Apollo/urql/Relay) ship their data via a single GraphQL endpoint
instead of a REST surface.  Once you find the endpoint, a single
introspection query returns the **complete server schema** -- every
type, field, query, mutation, subscription.  Often this exposes
unannounced fields and admin-only types still wired in.

This module:

  1. `discover_graphql_endpoints(html, base_url)` --
        scan inline scripts and `<script src=...>` URLs for common
        GraphQL endpoint patterns (`/graphql`, `/api/graphql`, urql /
        Apollo Client config, persisted-query manifests).

  2. `introspect(endpoint)` --
        send the canonical introspection query and parse the result
        into a `Schema` namedtuple (queries, mutations, types).

The introspection query body is the official one from the GraphQL
working group -- we only ask for what's needed for human-readable
schema discovery (skip directives/deprecation reasons to keep output
under a few KB).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import requests


# ---------------------------------------------------------------------------
#  Discovery
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GraphQLEndpoint:
    url:         str
    source:      str           # how we found it ("inline-script", "config", "default")
    confidence:  float         # 0..1 heuristic confidence

    def __str__(self) -> str:
        return f"{self.url}  (source={self.source}, conf={self.confidence:.2f})"


# Common URL fragments that almost always indicate a GraphQL endpoint
_GQL_URL_PATTERNS = [
    re.compile(r'["\']([^"\']*?/graphql(?:[?/][^"\']*)?)["\']'),
    re.compile(r'["\']([^"\']*?/api/graphql[^"\']*)["\']'),
    re.compile(r'["\']([^"\']*?/v\d+/graphql[^"\']*)["\']'),
    # Apollo/urql config: uri: "..."
    re.compile(r'uri\s*:\s*["\']([^"\']+)["\']'),
    # __APOLLO_STATE__ blobs sometimes hint at the endpoint
    re.compile(r'apollo[^"\']*?["\']([^"\']*?/graphql[^"\']*)["\']', re.IGNORECASE),
]

_COMMON_DEFAULT_PATHS = ["/graphql", "/api/graphql", "/v1/graphql", "/v2/graphql"]


def discover_graphql_endpoints(html: str, base_url: str) -> list[GraphQLEndpoint]:
    """Scan an HTML page for likely GraphQL endpoints.

    Returns a list ranked by confidence (highest first).  Empty list
    means none found via scanning -- caller may still wish to probe
    `_COMMON_DEFAULT_PATHS` directly.
    """
    found: dict[str, GraphQLEndpoint] = {}

    if html:
        for pat in _GQL_URL_PATTERNS:
            for m in pat.finditer(html):
                raw = m.group(1)
                abs_url = urljoin(base_url, raw)
                if not abs_url.startswith(("http://", "https://")):
                    continue
                # Score: explicit /graphql in path > uri config > anything else
                if "/graphql" in abs_url:
                    conf = 0.95
                    src = "url-pattern"
                else:
                    conf = 0.6
                    src = "apollo-config"
                if abs_url not in found or found[abs_url].confidence < conf:
                    found[abs_url] = GraphQLEndpoint(abs_url, src, conf)

    # Always include the conventional defaults at low confidence so callers
    # can probe them if scanning yielded nothing
    parsed = urlparse(base_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    for path in _COMMON_DEFAULT_PATHS:
        candidate = origin + path
        if candidate not in found:
            found[candidate] = GraphQLEndpoint(candidate, "default-path", 0.30)

    return sorted(found.values(), key=lambda e: -e.confidence)


# ---------------------------------------------------------------------------
#  Introspection
# ---------------------------------------------------------------------------

INTROSPECTION_QUERY = """
query IntrospectionQuery {
  __schema {
    queryType { name }
    mutationType { name }
    subscriptionType { name }
    types {
      kind
      name
      description
      fields(includeDeprecated: true) {
        name
        description
        args { name type { ...TypeRef } }
        type { ...TypeRef }
      }
      inputFields { name type { ...TypeRef } }
      interfaces { ...TypeRef }
      enumValues(includeDeprecated: true) { name description }
      possibleTypes { ...TypeRef }
    }
  }
}

fragment TypeRef on __Type {
  kind name
  ofType { kind name ofType { kind name ofType { kind name } } }
}
""".strip()


@dataclass
class IntrospectionResult:
    endpoint:        str
    types:           list[dict]
    query_type:      str | None
    mutation_type:   str | None
    subscription_type: str | None

    def summary(self) -> str:
        n_obj = sum(1 for t in self.types if t.get("kind") == "OBJECT"
                    and not (t.get("name") or "").startswith("__"))
        n_total = sum(1 for t in self.types
                      if not (t.get("name") or "").startswith("__"))
        return (f"Endpoint:  {self.endpoint}\n"
                f"  Query:        {self.query_type}\n"
                f"  Mutation:     {self.mutation_type}\n"
                f"  Subscription: {self.subscription_type}\n"
                f"  Types:        {n_total} ({n_obj} OBJECT)")


def introspect(endpoint: str, *, session: requests.Session | None = None,
               timeout: float = 15.0, headers: dict | None = None
               ) -> IntrospectionResult | None:
    """Run the introspection query against `endpoint`.  Returns None if
    the server returns an error response or introspection is disabled.
    """
    ses = session or requests.Session()
    hdrs = {"Content-Type": "application/json",
            "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    try:
        resp = ses.post(endpoint,
                        json={"query": INTROSPECTION_QUERY},
                        headers=hdrs, timeout=timeout)
    except requests.RequestException:
        return None
    if resp.status_code != 200:
        return None
    try:
        payload = resp.json()
    except ValueError:
        return None
    data = payload.get("data")
    if not data:
        return None
    schema = data.get("__schema")
    if not schema:
        return None
    return IntrospectionResult(
        endpoint=endpoint,
        types=schema.get("types", []),
        query_type=(schema.get("queryType") or {}).get("name"),
        mutation_type=(schema.get("mutationType") or {}).get("name"),
        subscription_type=(schema.get("subscriptionType") or {}).get("name"),
    )
