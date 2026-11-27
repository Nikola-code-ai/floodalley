# ADR-0005: Frontend — Vite + React + TypeScript (SPA)

Date: 2026-11-27 · Status: Proposed (Nikola to confirm — master prompt allowed either)

## Context
Mobile-first map app: MapLibre GL base map, deck.gl rain/risk layers, time slider, gauge
panel, assistant drawer. Master prompt: "Next.js (or Vite + React) with TypeScript".
Everything interesting is client-side WebGL; data comes from our FastAPI over REST/SSE.

## Decision
**Vite + React + TypeScript as a pure SPA**, served as static files from nginx on K8s.
TanStack Query for data fetching/caching, Zustand (or plain context) for map/time state.
Performance budget (first meaningful map paint < 2 s on 4G) via code-splitting deck.gl,
vector tiles, and preloading the AOI style.

## Consequences
- No SSR server to containerize, scale, or secure — one less moving part on K8s; a static
  bundle is the cheapest, fastest thing AKS can serve.
- SSR/SEO benefits of Next.js are irrelevant for a map behind live data; WebGL layers
  render client-side regardless.
- We lose Next's file-based routing/image pipeline — minor for a ~4-route app.
- PWA stretch goal is straightforward from Vite (`vite-plugin-pwa`).
