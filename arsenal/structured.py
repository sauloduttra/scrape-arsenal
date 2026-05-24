"""Structured-data harvester: JSON-LD, microdata, RDFa.

Most modern sites (e-commerce, news, recipes, govt portals, IMDb, NYT,
Amazon listings, Google's own search results) publish their data
explicitly using schema.org markup so search engines can index it.
This is **vastly more reliable than parsing HTML by hand**:

- the data is canonical (no rendering-time JS to wait for)
- the schema is stable across releases (sites don't change schema.org
  shape when they redesign the page)
- it's the "polite" form of scraping -- you're consuming exactly what
  the publisher wanted you to consume

Three encodings are supported:

  - **JSON-LD**: <script type="application/ld+json"> ... </script>
    The cleanest format.  Apple, Google, Yandex all prefer this.

  - **Microdata**: itemscope / itemprop / itemtype attributes
    Inline in the HTML body.  Common on older / hand-written sites.

  - **RDFa**: vocab / typeof / property attributes
    A W3C alternative to microdata.  Less common but still used in
    European govt portals and some news sites.

`harvest_all(html)` runs all three and returns a deduplicated list of
schema.org dicts.
"""
from __future__ import annotations

import json
from typing import Any

from lxml import html as lxml_html


# ---------------------------------------------------------------------------
#  JSON-LD
# ---------------------------------------------------------------------------

def extract_jsonld(html: str) -> list[dict[str, Any]]:
    """Find every <script type="application/ld+json"> block, parse, and
    recursively flatten @graph wrappers so each item is a top-level dict.

    Returns a list of dicts.  Each dict has at least an "@type" key when
    the source did.  Empty list if no JSON-LD found.
    """
    if not html:
        return []
    try:
        tree = lxml_html.fromstring(html)
    except (ValueError, lxml_html.etree.ParserError):
        return []

    out: list[dict] = []
    for script in tree.xpath('//script[@type="application/ld+json"]'):
        raw = (script.text or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        out.extend(_flatten_jsonld(data))
    return out


def _flatten_jsonld(node: Any) -> list[dict]:
    """Recursively expand @graph arrays into a flat list of dicts."""
    if isinstance(node, list):
        result = []
        for item in node:
            result.extend(_flatten_jsonld(item))
        return result
    if isinstance(node, dict):
        if "@graph" in node and isinstance(node["@graph"], list):
            # Carry the @context down to the children
            ctx = node.get("@context")
            results = []
            for child in node["@graph"]:
                if ctx is not None and isinstance(child, dict) and "@context" not in child:
                    child = {"@context": ctx, **child}
                results.extend(_flatten_jsonld(child))
            return results
        return [node]
    return []


# ---------------------------------------------------------------------------
#  Microdata (itemscope / itemprop / itemtype)
# ---------------------------------------------------------------------------

def extract_microdata(html: str) -> list[dict[str, Any]]:
    """Walk all elements with itemscope and recursively collect their
    itemprop children into dicts.

    Nested itemscopes (a Product whose itemprop "brand" is itself an
    Organization itemscope) are recursed.
    """
    if not html:
        return []
    try:
        tree = lxml_html.fromstring(html)
    except (ValueError, lxml_html.etree.ParserError):
        return []
    # Only TOP-LEVEL itemscopes (those not inside another itemscope)
    out = []
    for el in tree.xpath('//*[@itemscope]'):
        if el.xpath('ancestor::*[@itemscope]'):
            continue
        out.append(_extract_item(el))
    return out


def _extract_item(el) -> dict:
    item: dict[str, Any] = {}
    itype = el.get("itemtype")
    if itype:
        item["@type"] = _last_url_segment(itype)
    iid = el.get("itemid")
    if iid:
        item["@id"] = iid
    # Collect itemprops belonging to THIS itemscope (not nested ones)
    for prop_el in _direct_itemprops(el):
        name = prop_el.get("itemprop")
        val = _itemprop_value(prop_el)
        if name in item:
            existing = item[name]
            if isinstance(existing, list):
                existing.append(val)
            else:
                item[name] = [existing, val]
        else:
            item[name] = val
    return item


def _direct_itemprops(scope_el) -> list:
    """All itemprop descendants of scope_el that do NOT cross another
    itemscope (microdata scoping rules)."""
    # An itemprop belongs to scope_el iff its nearest itemscope ancestor IS scope_el.
    out = []
    for el in scope_el.xpath('.//*[@itemprop]'):
        ancestors_with_scope = el.xpath('ancestor::*[@itemscope]')
        # nearest ancestor with itemscope (last in document order) must equal scope_el
        if ancestors_with_scope and ancestors_with_scope[-1] is scope_el:
            out.append(el)
    return out


def _itemprop_value(el) -> Any:
    """Microdata value extraction rules (W3C HTML Microdata spec)."""
    if el.get("itemscope") is not None:
        return _extract_item(el)
    tag = el.tag.lower()
    if tag in ("meta",):
        return el.get("content", "")
    if tag in ("audio", "embed", "iframe", "img", "source", "track", "video"):
        return el.get("src", "")
    if tag in ("a", "area", "link"):
        return el.get("href", "")
    if tag in ("object",):
        return el.get("data", "")
    if tag in ("data", "meter"):
        return el.get("value", el.text_content().strip())
    if tag in ("time",):
        return el.get("datetime", el.text_content().strip())
    return el.text_content().strip()


def _last_url_segment(url: str) -> str:
    # http://schema.org/Product -> "Product"
    return url.rstrip("/").split("/")[-1]


# ---------------------------------------------------------------------------
#  RDFa (vocab / typeof / property)
# ---------------------------------------------------------------------------

def extract_rdfa(html: str) -> list[dict[str, Any]]:
    """Minimal RDFa-Lite extractor.  Walks elements with typeof= and collects
    descendant property= values until a child typeof= is hit (= new scope).

    Real RDFa is much more complex (CURIEs, prefix mappings, language tags);
    we implement the common subset that covers schema.org pages.
    """
    if not html:
        return []
    try:
        tree = lxml_html.fromstring(html)
    except (ValueError, lxml_html.etree.ParserError):
        return []
    out = []
    for el in tree.xpath('//*[@typeof]'):
        if el.xpath('ancestor::*[@typeof]'):
            continue
        out.append(_extract_rdfa_item(el))
    return out


def _extract_rdfa_item(el) -> dict:
    item: dict[str, Any] = {"@type": _last_url_segment(el.get("typeof", ""))}
    res = el.get("resource") or el.get("about")
    if res:
        item["@id"] = res
    for prop_el in el.xpath('.//*[@property]'):
        ancestors = prop_el.xpath('ancestor::*[@typeof]')
        if ancestors and ancestors[-1] is not el:
            continue   # property belongs to a nested typeof scope
        name = prop_el.get("property")
        val = (prop_el.get("content") or prop_el.text_content() or "").strip()
        if name in item:
            existing = item[name]
            if isinstance(existing, list):
                existing.append(val)
            else:
                item[name] = [existing, val]
        else:
            item[name] = val
    return item


# ---------------------------------------------------------------------------
#  Combined harvester
# ---------------------------------------------------------------------------

def harvest_all(html: str) -> dict[str, list[dict]]:
    """Run all three extractors; return a dict with keys 'jsonld',
    'microdata', 'rdfa'.  Counts at a glance:
        {k: len(v) for k, v in harvest_all(html).items()}
    """
    return {
        "jsonld":    extract_jsonld(html),
        "microdata": extract_microdata(html),
        "rdfa":      extract_rdfa(html),
    }
