"""Retrieval behind one interface (ADR-0003): `Retriever.search(query, k) -> [Hit]`.

Local backend: Okapi BM25 over the in-memory corpus (a few hundred chunks — an index
server would be pure overhead at this size). `HybridRetriever` fuses any number of
retrievers with Reciprocal Rank Fusion, which is where a dense retriever (pgvector
locally, Azure AI Search on Azure) plugs in without touching the agent.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from floodalley.assistant.corpus import Chunk

_STOP = set(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
        "does",
        "do",
        "did",
        "my",
        "me",
        "about",
    ]
)


def tokenize(text: str) -> list[str]:
    toks = re.findall(r"[a-z0-9]+", text.lower())
    out = []
    for t in toks:
        if t in _STOP:
            continue
        for suffix in ("ing", "ed", "es", "s"):  # crude stemming: rising/rises/rise
            if len(t) > 4 and t.endswith(suffix):
                t = t[: -len(suffix)]
                break
        out.append(t)
    return out


@dataclass
class Hit:
    chunk: Chunk
    score: float


class Retriever(Protocol):
    def search(self, query: str, k: int = 4) -> list[Hit]: ...


class BM25Retriever:
    def __init__(self, chunks: Sequence[Chunk], k1: float = 1.4, b: float = 0.75) -> None:
        self.chunks = list(chunks)
        self.docs = [tokenize(c.title + " " + c.text) for c in self.chunks]
        self.k1, self.b = k1, b
        self.avgdl = sum(map(len, self.docs)) / max(len(self.docs), 1)
        df: Counter[str] = Counter()
        for d in self.docs:
            df.update(set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in self.docs]

    def search(self, query: str, k: int = 4) -> list[Hit]:
        q = tokenize(query)
        scored = []
        for i, tf in enumerate(self.tf):
            dl = len(self.docs[i])
            s = 0.0
            for t in q:
                if t in tf:
                    f = tf[t]
                    s += (
                        self.idf[t]
                        * f
                        * (self.k1 + 1)
                        / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
                    )
            if s > 0:
                scored.append(Hit(self.chunks[i], s))
        return sorted(scored, key=lambda h: -h.score)[:k]


class HybridRetriever:
    """Reciprocal Rank Fusion: score = sum over retrievers of 1 / (60 + rank)."""

    def __init__(self, retrievers: Sequence[Retriever], k_rrf: int = 60) -> None:
        self.retrievers = list(retrievers)
        self.k_rrf = k_rrf

    def search(self, query: str, k: int = 4) -> list[Hit]:
        fused: dict[str, Hit] = {}
        for r in self.retrievers:
            for rank, hit in enumerate(r.search(query, k * 3)):
                cur = fused.setdefault(hit.chunk.chunk_id, Hit(hit.chunk, 0.0))
                cur.score += 1.0 / (self.k_rrf + rank + 1)
        return sorted(fused.values(), key=lambda h: -h.score)[:k]
