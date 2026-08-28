"""Text vectors.

The default is a dependency-free hashed n-gram embedder. It is deliberately
*not* a semantic model: it is a deterministic lexical vector that makes
retrieval work offline, in tests, and in CI without a model download.

Swap it for a real embedding model in production by implementing `Embedder`
and setting `set_embedder(...)` at startup. The retrieval layer only ever
sees this interface, so nothing else changes.
"""

from __future__ import annotations

import hashlib
import math
import re
import struct
from typing import Protocol

from .config import CONFIG

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = {
    "the", "a", "an", "and", "or", "but", "if", "of", "to", "in", "on", "for",
    "is", "are", "was", "were", "be", "been", "it", "its", "that", "this",
    "which", "you", "i", "we", "they", "he", "she", "as", "at", "by", "with",
    "from", "so", "not", "do", "does", "did", "have", "has", "had", "there",
}


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


class Embedder(Protocol):
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """Hashed unigram+bigram vector, L2-normalised, sublinear term weighting."""

    def __init__(self, dim: int | None = None):
        self.dim = dim or CONFIG.embed_dim

    def _bucket(self, term: str) -> tuple[int, float]:
        h = hashlib.blake2b(term.encode(), digest_size=8).digest()
        n = struct.unpack("<Q", h)[0]
        # Second bit stream gives a sign, which keeps collisions from
        # systematically inflating similarity.
        return n % self.dim, 1.0 if (n >> 33) & 1 else -1.0

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        toks = tokenize(text)
        terms: dict[str, int] = {}
        for t in toks:
            terms[t] = terms.get(t, 0) + 1
        for a, b in zip(toks, toks[1:]):
            bg = f"{a}_{b}"
            terms[bg] = terms.get(bg, 0) + 1

        vec = [0.0] * self.dim
        for term, count in terms.items():
            idx, sign = self._bucket(term)
            vec[idx] += sign * (1.0 + math.log(count))

        norm = math.sqrt(sum(v * v for v in vec))
        if norm:
            vec = [v / norm for v in vec]
        return vec


_EMBEDDER: Embedder = HashingEmbedder()


def set_embedder(e: Embedder) -> None:
    global _EMBEDDER
    _EMBEDDER = e


def get_embedder() -> Embedder:
    return _EMBEDDER


def embed(texts: list[str]) -> list[list[float]]:
    return _EMBEDDER.embed(texts)


def embed_one(text: str) -> list[float]:
    return _EMBEDDER.embed([text])[0]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def pack(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))
