# ADR-0003: Vector store — pgvector locally, Azure AI Search in azure-dev

Date: 2026-11-27 · Status: Accepted 2026-11-27

## Context
The assistant needs hybrid retrieval (vector + keyword, reranked) over a small corpus
(hundreds of documents, not millions). Local candidates: pgvector, Qdrant. Azure target:
Azure AI Search (per master prompt). We already run Postgres for the online feature store.

## Decision
- **Local: pgvector** inside the existing Postgres container. Hybrid = pgvector cosine
  search + Postgres full-text search, fused with reciprocal-rank fusion in our code.
- **Azure: Azure AI Search** (free tier F — 50 MB, 3 indexes — fits our corpus; Basic at
  ~$75/mo would blow the budget) with its native hybrid + semantic ranking.
- Both behind one `Retriever` protocol (`index(docs)`, `search(query, k) -> [Chunk]`,
  chunks carry source URL + fetched-date for citations). The backend is a config switch.

## Consequences
- Zero extra local containers; one fewer thing in Compose than Qdrant would cost us.
- The swappable-interface requirement from the master prompt is enforced by construction,
  and makes a nice interview talking point (ports & adapters).
- pgvector hybrid fusion is hand-rolled (teachable, ~30 lines); AI Search's reranker will
  likely retrieve better — the golden eval runs against both so we can say by how much.
- Revisit if the corpus grows past ~10⁵ chunks (unlikely).

## Amendment — 2026-12-04 (M8 as built)
The shipped corpus is ~40 chunks (NWS guidance summaries, generated gauge pages and
event-library pages, methodology). At that size the local backend is **in-memory BM25
behind the `Retriever` interface**, wrapped in `HybridRetriever` (reciprocal-rank fusion).
The dense leg (pgvector + an open embedding model) is not wired yet: it adds an embedding
model download and a second index for no measurable gain on the golden set (11/11 with
BM25 alone). It plugs into `HybridRetriever([...])` without touching the agent; revisit
when the corpus grows (county pages, after-action reports) or the golden set shows misses
on paraphrased questions. Azure AI Search remains the M9 target.
