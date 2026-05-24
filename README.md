# scrape-arsenal

Five **advanced web-scraping techniques** most tutorials never get to.
Battle-tested patterns from production crawlers and bug bounty work,
implemented as small focused modules with tests.

```
$ pytest tests/                    ->  31 passed in 0.21s

$ python -m arsenal https://en.wikipedia.org/wiki/Python_(programming_language)
  HTTP 200    253,492 bytes

============================================================
 1. Structured data (JSON-LD + microdata + RDFa)
============================================================
  jsonld       3 item(s)
      - Article  Python (programming language)
      - WebPage  Python (programming language)
      - BreadcrumbList
  microdata    0 item(s)
  rdfa         0 item(s)

============================================================
 2. GraphQL endpoint discovery
============================================================
  https://en.wikipedia.org/graphql   (source=default-path, conf=0.30)
  ...

============================================================
 3. Sitemap deep crawl
============================================================
  total URLs discovered: 124,856
```

Each module is **~150 lines and dependency-light** (just `requests` +
`lxml`).  Designed to drop into an existing crawler or to be used
standalone.

## What's here and why most tutorials miss it

### 1. Structured-data harvester — `arsenal.structured`

Most modern sites publish their data **explicitly** in
[schema.org](https://schema.org) markup so search engines can index it.
This is **vastly more reliable than HTML parsing**:

- the data is canonical (no rendering-time JS to wait for, no fragile CSS selectors)
- the schema is stable across redesigns
- it's the polite form of scraping — you're consuming exactly what the publisher meant to expose

Three encodings are supported:

```python
from arsenal import extract_jsonld, extract_microdata, extract_rdfa, harvest_all

items = extract_jsonld(html)               # <script type="application/ld+json">
items = extract_microdata(html)            # itemscope / itemprop attributes
items = extract_rdfa(html)                 # typeof / property attributes (RDFa Lite)
all_data = harvest_all(html)               # dict with all three
```

The JSON-LD extractor **recursively flattens `@graph` wrappers** so each
schema.org item is a top-level dict (otherwise nested-graph items get
missed by most extractors).

The microdata extractor implements the W3C scoping rules: an `itemprop`
belongs to its **nearest ancestor `itemscope`**, so nested entities
(a Product's `brand` Organization, a Recipe's `author` Person) decode
to nested dicts the right way.

### 2. Sitemap deep crawler — `arsenal.sitemap`

A sitemap.xml file can either be a **flat urlset** OR a **sitemap-index
pointing to other sitemaps** (up to 50,000 sub-sitemaps each, recursively).
Almost every tutorial parses a flat sitemap and misses everything
reachable through the index hierarchy.

```python
from arsenal import iter_sitemap_urls

for url in iter_sitemap_urls("https://example.com/", session=my_session):
    print(url.loc, url.lastmod)
```

Features:

- **Recursive index traversal** — follows `<sitemap>` pointers until all leaf urlsets are exhausted
- **robots.txt discovery** — reads `Sitemap:` directives from `/robots.txt` automatically
- **Bloom-filter deduplication** (RAM-efficient — see module 4)
- **Streaming iterator** — yields URLs as found, no millions-in-memory list

### 3. GraphQL endpoint discovery + introspection — `arsenal.graphql`

Modern SPAs (Shopify, GitHub, Twitter clones, anything built with
Apollo / urql / Relay) ship their data via a single GraphQL endpoint
instead of REST.  Once you find it, the canonical introspection query
returns the **entire server schema** — every type, field, query,
mutation, subscription.

```python
from arsenal import discover_graphql_endpoints, introspect

# Step 1: find candidate endpoints from the page HTML
endpoints = discover_graphql_endpoints(html, base_url="https://app.example.com/")
for ep in endpoints:
    print(ep)
# https://api.example.com/graphql  (source=url-pattern, conf=0.95)
# https://app.example.com/graphql  (source=default-path, conf=0.30)

# Step 2: run introspection (often enabled by default in dev / sometimes prod)
schema = introspect(endpoints[0].url)
if schema:
    print(schema.summary())
```

The detector scans for:

- explicit `/graphql` paths in `<script>` tags and `src=` URLs
- Apollo/urql `uri: "..."` config literals
- Persisted-query manifest URLs
- Common default paths as low-confidence fallback

Introspection sometimes exposes **unannounced admin types and fields**
that aren't reachable from the public UI — useful for security review.

### 4. Bloom filter for URL deduplication — `arsenal.bloom`

A Python `set()` of 10 million URLs costs ~1.5 GB of RAM (each URL ~150
bytes average + dict overhead).  A Bloom filter for the same 10 million
URLs at 1% false-positive rate fits in **~12 MB** — 125× saving with
O(1) insert / contains.

```python
from arsenal import BloomFilter

bf = BloomFilter.optimal(capacity=10_000_000, fpr=0.01)
bf.add("https://example.com/page1")
"https://example.com/page1" in bf       # True (no false negatives)
"https://example.com/page2" in bf       # False, with ~1% false-positive risk

bf.size_bytes                            # ~12 MB
blob = bf.to_bytes()                     # persist to disk
restored = BloomFilter.from_bytes(blob)  # cold-resume across runs
```

Implementation details:

- Optimal `m` (bits) and `k` (hash count) via the **Mitzenmacher & Upfal**
  formulas for given (capacity, FPR)
- **Kirsch-Mitzenmacher double-hashing** (2006) — derive k hash positions
  from just two 64-bit SHA-1 splits, ~3× faster than k independent hashes
- **Swamidass-Baldi bit-count estimator** for approximate `len()`
- Serialized format with magic-byte header for cold-start resume

### 5. Conditional GET cache — `arsenal.conditional`

The HTTP spec (RFC 7232) defines two header pairs that let you ask
"has this resource changed since I last saw it?" **without downloading
the body**:

- `ETag` + `If-None-Match` (opaque server fingerprint)
- `Last-Modified` + `If-Modified-Since` (timestamp-based)

If the resource hasn't changed, the server replies `304 Not Modified`
with an empty body and we serve the cached copy.  For a monitoring
crawler checking 10,000 URLs every hour, this is **transferring tens
of GB/day vs tens of MB/day**.

```python
from arsenal import ConditionalSession

with ConditionalSession(cache_dir="./.http-cache") as ses:
    for hour in range(24):
        resp = ses.get("https://example.com/feed.json")
        # resp.content is always the latest body
        # ses.last_was_cached  tells you if it was a 304 hit
        # ses.stats             counts {fresh, cached_304, no_validators}
```

State persists across process restarts (cache dir is just a JSON index
+ body files).  Compatible with any `requests.Session` instance.

---

## Tests (31/31 passing in 0.21s)

```
tests/test_structured.py     - 12 tests covering JSON-LD recursion,
                                microdata nesting, RDFa scoping, repeated
                                itemprops, special tag value attrs
tests/test_bloom.py          -  8 tests including FPR-matches-target sanity,
                                10M-item size check, serialization roundtrip,
                                len() estimator accuracy
tests/test_sitemap_and_graphql.py  -  9 tests with mocked HTTP for
                                sitemap-index recursion, dedup, Apollo
                                config detection, default-path fallback
tests/test_conditional.py    -  5 tests for fresh / 304-cached / no-
                                validator paths, header round-trip,
                                cross-session persistence
```

All tests are hermetic — no live HTTP, fixtures in `tests/fixtures/`.

## Layout

```
arsenal/
  structured.py     - JSON-LD + microdata + RDFa harvester
  sitemap.py        - sitemap.xml deep crawler (with index recursion)
  graphql.py        - GraphQL endpoint discovery + introspection
  bloom.py          - Bloom filter for URL dedup at scale
  conditional.py    - HTTP ETag / If-Modified-Since cache
  cli.py            - `python -m arsenal <url>` unified detector
tests/
  fixtures/         - static HTML and XML test inputs
  test_*.py         - 31 tests, all hermetic
```

## Install + run

```bash
pip install -r requirements.txt

pytest tests/                              # 31 passed
python -m arsenal https://example.com/     # run every detector on a URL
python -m arsenal https://example.com/ --gql-introspect
```

## Roadmap

- **v0.2.0 — Streaming HTML parser** for huge documents (`lxml.iterparse`
  + low-level callbacks, processes GB-scale pages without OOM)
- **v0.2.0 alt — JA3/JA4 fingerprint analyzer** that compares the local
  Python TLS handshake against Chrome's, with `curl_cffi` impersonation
  examples
- **v0.3.0 — CDP direct client** — talk to Chrome DevTools Protocol over
  WebSocket without Playwright/Selenium, for lower-level browser control
- **v0.3.0 alt — WebSocket scraping toolkit** — protocol replay + JSON
  message demuxing for sites that stream data via WS

## References

- **Mitzenmacher, M. & Upfal, E. (2005).** *Probability and Computing:
  Randomized Algorithms and Probabilistic Analysis.* Cambridge UP.
  (Bloom filter sizing formulas, Ch. 5)
- **Kirsch, A. & Mitzenmacher, M. (2006).** *Less Hashing, Same
  Performance: Building a Better Bloom Filter.* Random Struct. Algo.
  33(2): 187-218. (Double-hashing technique used here)
- **Swamidass, S. & Baldi, P. (2007).** *Mathematical correction for
  fingerprint similarity measures.* J. Chem. Inf. Model 47(3): 952-964.
  (Bit-count estimator for Bloom cardinality)
- **W3C HTML Microdata** spec, [whatwg.org/microdata](https://html.spec.whatwg.org/multipage/microdata.html)
- **Schema.org** vocabularies, [schema.org/docs](https://schema.org/docs/full.html)
- **Sitemaps XML format**, [sitemaps.org/protocol.html](https://www.sitemaps.org/protocol.html)
- **GraphQL introspection** spec, [spec.graphql.org/draft/#sec-Introspection](https://spec.graphql.org/draft/#sec-Introspection)
- **RFC 7232** — Conditional Requests
