"""Classic Bloom filter for URL deduplication at crawl scale.

Why not just a set()?  A Python set of 10M URLs costs ~1.5 GB of RAM
(each URL string ~150 B average + dict overhead).  A Bloom filter for
10M URLs with 1% false-positive rate fits in **~12 MB** (a 100x saving)
and has O(1) insert/contains regardless of size.

False positive = "the filter says we've seen this URL when we haven't",
which manifests as missing a URL that was actually new.  No false
negatives, so we never re-crawl a URL we've already crawled.  For a
crawler this trade-off is usually fine -- missing 1% of pages is much
better than running out of RAM at the 100M URL mark.

Design follows Mitzenmacher & Upfal (2005) and the seminal Bloom 1970.

  Given n items and target false-positive rate p:
      m = -(n * ln(p)) / (ln(2))^2     bits in the filter
      k = (m / n) * ln(2)              optimal number of hash functions

We use two SHA-1 splits + double-hashing (Kirsch-Mitzenmacher 2006) to
derive k hash values from just two 64-bit hashes, which is significantly
faster than running k independent hashes.
"""
from __future__ import annotations

import hashlib
import math
import struct
from typing import Iterable


class BloomFilter:
    """Approximate-membership data structure.

    Example:
        bf = BloomFilter.optimal(capacity=10_000_000, fpr=0.01)
        bf.add("https://example.com/page1")
        "https://example.com/page1" in bf   # True
        "https://example.com/page2" in bf   # almost certainly False
    """

    def __init__(self, m_bits: int, k_hashes: int):
        if m_bits <= 0 or k_hashes <= 0:
            raise ValueError("m_bits and k_hashes must be positive")
        self.m = m_bits
        self.k = k_hashes
        n_bytes = (m_bits + 7) // 8
        self._bits = bytearray(n_bytes)
        self._count = 0

    @classmethod
    def optimal(cls, capacity: int, fpr: float = 0.01) -> "BloomFilter":
        """Build a filter sized for `capacity` items with target false-positive
        rate `fpr` at full capacity."""
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if not 0 < fpr < 1:
            raise ValueError("fpr must be in (0, 1)")
        m = int(math.ceil(-capacity * math.log(fpr) / (math.log(2) ** 2)))
        k = max(1, int(round((m / capacity) * math.log(2))))
        return cls(m_bits=m, k_hashes=k)

    # --- hashing -----------------------------------------------------------

    def _hashes(self, item: str) -> Iterable[int]:
        """Generate k hash positions via double-hashing (Kirsch-Mitzenmacher).

        h_i(x) = h1(x) + i * h2(x)    mod m
        """
        b = item.encode("utf-8") if isinstance(item, str) else bytes(item)
        digest = hashlib.sha1(b).digest()        # 20 bytes
        h1, h2 = struct.unpack(">QQ", digest[:16])
        for i in range(self.k):
            yield (h1 + i * h2) % self.m

    # --- API --------------------------------------------------------------

    def add(self, item: str) -> None:
        new = False
        for pos in self._hashes(item):
            byte_idx, bit_idx = divmod(pos, 8)
            old = self._bits[byte_idx]
            mask = 1 << bit_idx
            if not (old & mask):
                new = True
            self._bits[byte_idx] = old | mask
        if new:
            self._count += 1

    def __contains__(self, item: str) -> bool:
        for pos in self._hashes(item):
            byte_idx, bit_idx = divmod(pos, 8)
            if not (self._bits[byte_idx] & (1 << bit_idx)):
                return False
        return True

    def __len__(self) -> int:
        """Approximate number of distinct items added (Swamidass-Baldi 2007).

        Counts set bits and inverts the saturation formula:
            n ≈ -(m / k) * ln(1 - X / m)
        where X = number of set bits.
        """
        x = sum(bin(b).count("1") for b in self._bits)
        if x == 0:
            return 0
        if x >= self.m:
            return self._count       # saturated -> fallback to exact
        return int(round(-(self.m / self.k) * math.log(1 - x / self.m)))

    @property
    def size_bytes(self) -> int:
        return len(self._bits)

    @property
    def bits_per_item_at_capacity(self) -> float:
        """Approximate bits-per-item assuming the filter is at its design n."""
        # Inverted: log2(p) = -(m/n) * (ln 2)^2 / ln 2 = -(m/n) * ln 2
        # Common rule of thumb at fpr=1% -> ~9.6 bits per item.
        return self.m / max(self._count, 1)

    def to_bytes(self) -> bytes:
        """Serialize: header (m, k) + bit array.  Versioned magic 'BLOOM\\0'."""
        header = b"BLOOM\x00" + struct.pack(">II", self.m, self.k)
        return header + bytes(self._bits)

    @classmethod
    def from_bytes(cls, blob: bytes) -> "BloomFilter":
        if not blob.startswith(b"BLOOM\x00"):
            raise ValueError("not a serialized BloomFilter")
        m, k = struct.unpack(">II", blob[6:14])
        bf = cls(m_bits=m, k_hashes=k)
        bf._bits = bytearray(blob[14:])
        return bf
