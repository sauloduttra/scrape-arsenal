# scrape-arsenal

**Nine** advanced web-scraping techniques most tutorials never get to.
Battle-tested patterns from production crawlers and bug bounty work,
implemented as small focused modules with tests.

```
$ pytest tests/                    ->  77 passed in 0.29s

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

# v0.2.0 — production hardening

Four modules added in v0.2.0 cover what separates a "works on my machine"
scraper from one that survives in production:

### 6. HAR file replay — `arsenal.har_replay`

Record a real human session in DevTools (File -> Save all as HAR), then
replay it byte-for-byte in Python with optional timing-jitter.  Useful
when:

- the target uses behavioral analytics (timings + asset-load order count)
- session has dynamic CSRF / anti-replay tokens (baked into the HAR)
- you need to reproduce a one-off authenticated flow without writing
  bespoke auth code

```python
from arsenal import parse_har, replay_har, diff_replay

entries = parse_har("session.har")           # 1.2 spec compatible
results = replay_har(entries, respect_timing=True, jitter=0.10)
print(diff_replay(results))                  # {"matched_status": 47, "mismatch": 0, ...}
```

### 7. Honeypot detector — `arsenal.honeypot`

Sites plant invisible `<a>` and `<input>` elements as traps.  Any
scraper that follows or fills them flags the session as a bot.  The
module scans the DOM for the most common signals:

- `display:none`, `visibility:hidden`, `opacity:0`
- Off-screen positioning (`left:-9999px`)
- Color identical to background (white on white, etc.)
- Zero font-size / height / width
- `aria-hidden=true` on interactive tags
- Input names matching honeypot patterns (`honeypot`, `trap`, `real-name-do-not-fill`)

```python
from arsenal import detect_honeypots, is_safe_link

suspects = detect_honeypots(html)
for s in suspects:
    print(s.tag, s.href, s.reasons)
# a /trap-1 ['display:none']
# a /trap-4 ['color-equals-background']
# input honeypot ['display:none', "input-name='honeypot'"]
```

Or inline in an existing crawler:

```python
for a in tree.xpath('//a[@href]'):
    if is_safe_link(a):
        crawl(a.get("href"))
```

### 8. Fingerprint coherence validator — `arsenal.fingerprint`

Modern bot detection scores on consistency across three layers:
**transport** (TLS JA3/JA4, HTTP/2 frame order), **browser surface**
(User-Agent, Sec-CH-UA hints, timezone), and **session/behavior**
(cookies, pacing, asset loading).  A mismatch on any layer flags the
session regardless of IP.

This module catches **config-level** mismatches before you send any
requests — UA family vs declared TLS impersonation, Sec-CH-UA hints vs
UA, timezone vs proxy country, Accept-Language region vs proxy country.

```python
from arsenal import FingerprintProfile, check_coherence

p = FingerprintProfile(
    user_agent="Mozilla/5.0 ... Chrome/120 ...",
    tls_impersonation="firefox118",        # WRONG -- UA says Chrome
    sec_ch_ua_platform='"Windows"',
    timezone="Europe/Moscow",
    proxy_country="US",                    # WRONG -- Moscow vs US
)
for issue in check_coherence(p):
    print(issue)
# transport-vs-browser: UA = 'chrome' but TLS impersonation = 'firefox'
# timezone-vs-proxy: timezone = 'Europe/Moscow' but proxy country = 'US' (US typically uses ...)
```

### 9. Observability primitives — `arsenal.observability`

The scraper that survives in production isn't the cleverest — it's the
one with **categorized error counters** when something breaks.  This
module gives you a vocabulary:

- `classify(resp)`: maps an HTTP response to one of `ok` / `rate-limit`
  / `cloudflare` / `captcha` / `behavior-challenge` / `forbidden` /
  `not-found` / `server-error` / `network` etc.  Scans both status code
  AND body markers (Cloudflare 200-with-challenge, reCAPTCHA script,
  Akamai `_abck`, DataDome JS, etc.).
- `ScrapeLogger`: per-request event log + by-class counters + p50/p95/p99
  latency tracking, ready to ship to your log pipeline as JSON.
- `SessionLifetime`: per-fingerprint session-survival tracker — how
  many OK responses before the first challenge?  The metric that tells
  you which profile is actually working.

```python
from arsenal import ScrapeLogger, SessionLifetime
import time, requests

logger, lifetimes = ScrapeLogger(), SessionLifetime()
for url in urls:
    t0 = time.perf_counter()
    r = requests.get(url, headers=...)
    ev = logger.record(r, elapsed_ms=(time.perf_counter()-t0)*1000,
                       profile_id="chrome120-us-proxy-1")
    lifetimes.feed(ev)

print(logger.summary())
# {"total": 1000, "by_class": {"ok": 873, "rate-limit": 91, "cloudflare": 36},
#  "latency_ms": {"p50": 248, "p95": 1812, "p99": 4200}, "ok_rate": 0.873}

print(lifetimes.report())
# {"chrome120-us-proxy-1": {"ok_before_first_block": 47, "still_alive": False}, ...}
```

---

## Tests (77/77 passing in 0.29s)

```
tests/test_structured.py        - 12 tests  JSON-LD recursion, microdata
                                            nesting, RDFa, repeated
                                            itemprops, special tag attrs
tests/test_bloom.py             -  8 tests  FPR-matches-target, 10M-item
                                            size, serialization roundtrip,
                                            len() estimator
tests/test_sitemap_and_graphql.py -  6 tests  mocked HTTP for index recursion,
                                              Apollo detection, default-path
                                              fallback (+ robots.txt parse)
tests/test_conditional.py       -  5 tests  fresh / 304 / no-validators /
                                            persistence across runs
tests/test_har_replay.py        - 10 tests  HAR parse, replay order, skip
                                            filter, error handling, diff
tests/test_honeypot.py          - 10 tests  display:none, off-screen,
                                            color==bg, aria-hidden,
                                            named-input trap detection
tests/test_fingerprint.py       - 11 tests  UA-vs-TLS-family, version skew,
                                            Sec-CH-UA mismatch, platform,
                                            mobile, timezone, language
tests/test_observability.py     - 15 tests  classify() taxonomy, percentile
                                            tracking, session lifetime
```

All tests are hermetic — no live HTTP, fixtures in `tests/fixtures/`.

## Layout

```
arsenal/
  # v0.1.0 - extraction and crawl efficiency
  structured.py     - JSON-LD + microdata + RDFa harvester
  sitemap.py        - sitemap.xml deep crawler (with index recursion)
  graphql.py        - GraphQL endpoint discovery + introspection
  bloom.py          - Bloom filter for URL dedup at scale
  conditional.py    - HTTP ETag / If-Modified-Since cache
  cli.py            - `python -m arsenal <url>` unified detector

  # v0.2.0 - production hardening (evasion + observability)
  har_replay.py     - parse + replay a real browser session from a HAR
  honeypot.py       - detect invisible / trap elements before clicking
  fingerprint.py    - three-layer fingerprint coherence validator
  observability.py  - structured error classification + session lifetime
tests/
  fixtures/         - static HTML, XML and HAR test inputs
  test_*.py         - 77 tests, all hermetic
```

## Install + run

```bash
pip install -r requirements.txt

pytest tests/                              # 31 passed
python -m arsenal https://example.com/     # run every detector on a URL
python -m arsenal https://example.com/ --gql-introspect
```

## Roadmap

- **v0.3.0 — ScrapeGraphAI wrapper** — semantic extraction with an LLM
  instead of CSS/XPath; resilient to layout changes
- **v0.3.0 alt — WebSocket scraping toolkit** — protocol replay + JSON
  message demuxing for sites that stream data via WS
- **v0.3.0 — `curl_cffi` Chrome impersonation profile factory** —
  pre-built `FingerprintProfile` constructors that pair declared UA
  with the matching TLS handshake automatically
- **v0.4.0 — CDP direct client** — talk to Chrome DevTools Protocol over
  WebSocket without Playwright/Selenium, for lower-level browser control
- **v0.4.0 alt — Distributed crawler frontier** — Redis-Streams backed
  workers with dead-letter retry + per-worker fingerprint isolation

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
