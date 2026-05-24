"""Tests for the Bloom filter."""
from __future__ import annotations

import math
import random

import pytest

from arsenal.bloom import BloomFilter


def test_basic_add_and_contains():
    bf = BloomFilter.optimal(capacity=1000, fpr=0.01)
    bf.add("https://example.com/a")
    assert "https://example.com/a" in bf
    # Some other URL we never added should almost certainly NOT be there.
    # (No false negatives possible -> if it IS there it's a false positive
    # which at fpr=0.01 with one inserted item is ~0.)
    assert "https://example.com/zzz" not in bf


def test_no_false_negatives():
    """Adding then checking the same items MUST return True for every one."""
    bf = BloomFilter.optimal(capacity=10_000, fpr=0.01)
    urls = [f"https://example.com/page-{i}" for i in range(10_000)]
    for u in urls:
        bf.add(u)
    for u in urls:
        assert u in bf, "false negative -- this should never happen for a Bloom filter"


def test_false_positive_rate_close_to_target():
    """Insert exactly capacity items, then test 10x as many novel items;
    the observed FPR should be close to the target."""
    capacity = 5_000
    target_fpr = 0.01
    bf = BloomFilter.optimal(capacity=capacity, fpr=target_fpr)
    inserted = {f"item-in-{i}" for i in range(capacity)}
    for x in inserted:
        bf.add(x)
    novel = [f"item-out-{i}" for i in range(10 * capacity)]
    fp = sum(1 for x in novel if x in bf)
    observed_fpr = fp / len(novel)
    # Allow generous tolerance; the bound is asymptotic
    assert observed_fpr < target_fpr * 3, \
        f"observed FPR {observed_fpr:.4f} far above target {target_fpr}"


def test_optimal_sizing_matches_formula():
    n = 10_000
    p = 0.01
    bf = BloomFilter.optimal(capacity=n, fpr=p)
    # m ~ -n*ln(p) / (ln 2)^2  ;  k ~ (m/n) * ln 2
    expected_m = int(math.ceil(-n * math.log(p) / (math.log(2) ** 2)))
    assert bf.m == expected_m
    assert bf.k == max(1, int(round((bf.m / n) * math.log(2))))


def test_serialization_roundtrip():
    bf = BloomFilter.optimal(capacity=1000, fpr=0.05)
    items = [f"key-{i}" for i in range(100)]
    for it in items:
        bf.add(it)
    restored = BloomFilter.from_bytes(bf.to_bytes())
    for it in items:
        assert it in restored
    assert restored.m == bf.m
    assert restored.k == bf.k


def test_len_estimator_close_to_truth():
    """The bit-count-based len() should approximate the true insertion count."""
    bf = BloomFilter.optimal(capacity=10_000, fpr=0.01)
    n_inserted = 5_000
    for i in range(n_inserted):
        bf.add(f"u-{i}")
    est = len(bf)
    # Within 10% is plenty good for this estimator
    assert abs(est - n_inserted) / n_inserted < 0.10


def test_invalid_params_raise():
    with pytest.raises(ValueError):
        BloomFilter.optimal(capacity=0, fpr=0.01)
    with pytest.raises(ValueError):
        BloomFilter.optimal(capacity=100, fpr=1.5)
    with pytest.raises(ValueError):
        BloomFilter(m_bits=0, k_hashes=1)


def test_size_in_megabytes_for_10M_items():
    """Sanity: at fpr=1%, 10M items should fit in ~12 MB."""
    bf = BloomFilter.optimal(capacity=10_000_000, fpr=0.01)
    mb = bf.size_bytes / (1024 * 1024)
    assert 10 < mb < 15, f"expected ~12 MB, got {mb:.1f} MB"
