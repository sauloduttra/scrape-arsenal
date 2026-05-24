"""Tests for the structured-data harvester."""
from __future__ import annotations

from pathlib import Path

import pytest

from arsenal.structured import (
    extract_jsonld,
    extract_microdata,
    extract_rdfa,
    harvest_all,
)


FIXTURE_DIR = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURE_DIR / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
#  JSON-LD
# ---------------------------------------------------------------------------

def test_jsonld_finds_product_and_graph_items():
    items = extract_jsonld(_fixture("jsonld_product.html"))
    # 1 Product script + @graph with 2 items = 3 total
    assert len(items) == 3
    types = sorted(it.get("@type") for it in items)
    assert "Product" in types
    assert "WebPage" in types
    assert "BreadcrumbList" in types


def test_jsonld_preserves_nested_offers():
    items = extract_jsonld(_fixture("jsonld_product.html"))
    product = next(it for it in items if it.get("@type") == "Product")
    assert product["offers"]["price"] == "129.99"
    assert product["offers"]["priceCurrency"] == "USD"
    assert product["aggregateRating"]["ratingValue"] == "4.6"


def test_jsonld_propagates_context_into_graph_children():
    items = extract_jsonld(_fixture("jsonld_product.html"))
    web_page = next(it for it in items if it.get("@type") == "WebPage")
    # @context should have been carried from the parent @graph wrapper
    assert "@context" in web_page


def test_jsonld_empty_on_no_scripts():
    assert extract_jsonld("<html><body></body></html>") == []


def test_jsonld_skips_invalid_json():
    bad = '<script type="application/ld+json">{not json,,}</script>'
    assert extract_jsonld(bad) == []


# ---------------------------------------------------------------------------
#  Microdata
# ---------------------------------------------------------------------------

def test_microdata_extracts_recipe_with_nested_scopes():
    items = extract_microdata(_fixture("microdata_recipe.html"))
    # One top-level Recipe (nested Person and NutritionInformation are NOT top-level)
    assert len(items) == 1
    recipe = items[0]
    assert recipe["@type"] == "Recipe"
    assert recipe["name"] == "Lemon Tart"
    # author is a nested itemscope -> dict
    assert isinstance(recipe["author"], dict)
    assert recipe["author"]["@type"] == "Person"
    assert recipe["author"]["name"] == "Julia Child"
    # nutrition is nested too
    assert recipe["nutrition"]["@type"] == "NutritionInformation"
    assert recipe["nutrition"]["calories"] == "320 kcal"


def test_microdata_handles_repeated_itemprops_as_lists():
    items = extract_microdata(_fixture("microdata_recipe.html"))
    recipe = items[0]
    # three recipeIngredient values should be aggregated into a list
    assert isinstance(recipe["recipeIngredient"], list)
    assert len(recipe["recipeIngredient"]) == 3
    assert "2 lemons" in recipe["recipeIngredient"]


def test_microdata_reads_special_tag_value_attrs():
    """<meta itemprop content=...>, <img itemprop src=...>, etc."""
    items = extract_microdata(_fixture("microdata_recipe.html"))
    recipe = items[0]
    assert recipe["cookTime"] == "PT45M"             # <meta content="...">
    assert recipe["image"].endswith("tart.jpg")      # <img src="...">


def test_microdata_empty_on_no_itemscope():
    assert extract_microdata("<html><body><p>no markup</p></body></html>") == []


# ---------------------------------------------------------------------------
#  RDFa
# ---------------------------------------------------------------------------

def test_rdfa_extracts_basic_typeof():
    html = """
    <div vocab="http://schema.org/" typeof="Movie">
      <span property="name">Inception</span>
      <span property="director">Christopher Nolan</span>
    </div>
    """
    items = extract_rdfa(html)
    assert len(items) == 1
    assert items[0]["@type"] == "Movie"
    assert items[0]["name"] == "Inception"
    assert items[0]["director"] == "Christopher Nolan"


# ---------------------------------------------------------------------------
#  Combined harvester
# ---------------------------------------------------------------------------

def test_harvest_all_returns_three_keys():
    out = harvest_all(_fixture("jsonld_product.html"))
    assert set(out.keys()) == {"jsonld", "microdata", "rdfa"}
    assert len(out["jsonld"]) > 0


def test_harvest_all_empty_input():
    out = harvest_all("")
    assert out == {"jsonld": [], "microdata": [], "rdfa": []}
