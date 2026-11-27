# ADR-0007: Assistant LLM — Anthropic Claude API from day one

Date: 2026-11-27 · Status: Accepted 2026-11-27

## Context
Nikola has no existing Foundry/Azure OpenAI access and chose a **paid API key from day
one** over running a local model. The assistant (M8) needs tool calling, solid
grounded-citation behavior, and a cheap way to run the golden eval in CI without burning
money.

## Decision
**Anthropic Claude API** as the single LLM provider, behind a thin `LLMClient` interface
(the same seam that already hides the retriever per ADR-0003):

- Default/tools/CI eval: `claude-haiku-4-5` (cheap, fast, good tool use).
- Quality switch for demos: `claude-sonnet-5-5` via config, no code change.
- Embeddings: an open local model (e.g. a sentence-transformers family model) — Anthropic
  doesn't sell embeddings, and local embeddings keep indexing free and offline.
- Key handling: `ANTHROPIC_API_KEY` in local `.env` (gitignored) → Key Vault + CSI in
  azure-dev. CI gets a repo secret and runs the golden eval with a strict token budget
  and response caching so a PR storm can't run up the bill.

## Consequences
- One provider end-to-end; the Foundry integration planned for M9 becomes optional
  show-off material rather than a dependency (Azure AI Search stays, per ADR-0003).
- Vendor coupling is confined to `LLMClient`; swapping providers later is a config +
  one-adapter change.
- Action item for Nikola (before M8): create an Anthropic API key, set a monthly spend
  limit in the console (suggest $10/mo to start), and add it to `.env`.
