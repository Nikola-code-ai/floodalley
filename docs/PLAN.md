# floodalley — Project Plan (Phase 0, 2026-11-27)

Status: **draft awaiting Nikola's approval.** No application code exists yet, by design.

## 1. Scope confirmation

Building the MVP from the master prompt, in this order of truth:

1. Live map (gauges, nowcast risk at +15/30/60/120/180 min, rainfall overlay, NWS alerts)
2. Gauge detail panel (24 h observed, forecast + uncertainty band, NWS thresholds, plain-English explanation)
3. Nowcast model service (PyTorch → ONNX, served on Kubernetes)
4. "Ask the river" assistant (RAG + tools, citations, never says "safe")
5. Historical replay (demo centerpiece)

Stretch (explicitly after MVP): low-water crossings, push/SMS alerts, NWM input, PWA, Spanish.

**AOI Phase A** = HUC8 `12100203` (San Marcos subbasin, which contains the entire Blanco
River). Stored in `configs/aoi.yaml`, not hardcoded. Phase B = `12100201` + `12100202`
(Upper/Middle Guadalupe incl. Kerrville→New Braunfels). Phase C = wider Hill Country.

Life-safety disclaimer appears in UI, README, and every assistant answer. The product
never says "safe".

## 2. Phase A gauge network (verified live 2026-11-27)

Stream gauges in HUC8 12100203 with stage (00065) records, from the USGS OGC API joined
to NWPS. "active" = reporting as of 2026-11-26/27.

| USGS site | Name | River | Drainage (mi²) | Stage record | NWS LID | Action / Flood stage (ft) |
|---|---|---|---|---|---|---|
| 08171000 | Blanco Rv at Wimberley | Blanco | 355 | 1924→active | WMBT2 | 10 / 13 |
| 08171300 | Blanco Rv nr Kyle | Blanco | 412 | 1929→active | KYET2 | not defined |
| 08171350 | Blanco Rv at San Marcos | Blanco | 436 | 2015→active | BSMT2 | 13 / 18 |
| 08171290 | Blanco Rv at Halifax Rch nr Kyle | Blanco | 391 | 2008→active | HFXT2 | not defined |
| 08170950 | Blanco Rv at Fischer Store Rd | Blanco | 269 | 2016→active | BFST2 | 12 / 17 |
| 08170905 | Blanco Rv at Valley View Rd nr Fischer | Blanco | 256 | 2018→active | — | — |
| 08170890 | Little Blanco Rv at FM 32 | Little Blanco | 50 | 2016→active | LBFT2 | 8 / 12 |
| 08170800 | Blanco Rv at Crabapple Rd nr Blanco | Blanco | 53 | 2016→active | BAPT2 | 4 / 7 |
| 08170860 | Blanco Rv at Blanco | Blanco | — | 2025→active | — | — |
| 08170500 | San Marcos Rv at San Marcos | San Marcos | 49 | 1995→active (Q: 1915) | SRUT2 | not defined |
| 08170000 | San Marcos Springs | San Marcos | — | Q: 1956→active | — | — |
| 08171400 | San Marcos Rv nr Martindale | San Marcos | 547 | 2011→active | SMRT2 | not defined |
| 08172000 | San Marcos Rv at Luling | San Marcos | 838 | 1939→active | LLGT2 | 11 / 20 |
| 08173000 | Plum Ck nr Luling | Plum Ck | 309 | 1930→active | LULT2 | 20 / 23 |
| 08172400 | Plum Ck at Lockhart | Plum Ck | 112 | 1959→active | LCPT2 | 12 / 14 |

Notes:
- The Blanco has a beautiful upstream→downstream chain (Blanco → Fischer → Wimberley →
  Kyle → San Marcos): ideal for upstream-gauge features and later the GNN.
- Five gauges have 60–100 y records; the dense modern network dates from after the 2015
  floods (2015–2018 installs), which is exactly when training labels matter most.
- Phase B anchors verified too: 08167500 Guadalupe nr Spring Branch (1922→, SRGT2 25/30),
  Sattler/New Braunfels chain, Comal at New Braunfels. Kerrville/Hunt gauges sit west of
  the Phase A query box and will be inventoried when Phase B starts.
- "not defined" = NWPS returns `-9999`; for those gauges exceedance targets use
  percentile-based thresholds instead (documented in the model card when we get there).

### Candidate event library (to finalize in M4 from the data)

| Event | Primary gauges | Why |
|---|---|---|
| Memorial Day flood, May 23–26 2015 | 08171000 Wimberley, 08171300 Kyle | Record Blanco rise (~5 ft→40+ ft in hours); the canonical replay |
| All Saints / Halloween flood, Oct 30 2015 | 08170500, 08171000, Plum Ck | Second 2015 extreme; tests repeat-event generalization |
| Oct 2013 Onion/Plum event | 08172400, 08173000 | Plum Creek response |
| July 4 2025 Guadalupe flood | 08167500 Spring Branch (Phase B) | Recent, nationally significant; replay once Phase B AOI lands |
| 2–3 moderate (action-stage) events 2017–2024 | various | Models must not only fit catastrophes |

## 3. Milestones → tasks with effort

Assuming **10–15 h/week**. "Week" columns are elapsed calendar weeks at that pace, not
hours. Each milestone ends with a demo command, green CI, updated docs — and a stop for
Nikola's review.

| M | Deliverable | Key tasks | Est. hours | Elapsed |
|---|---|---|---|---|
| M0 | This plan | done — awaiting approval | ~10 | week 0 |
| M1 | Repo skeleton + local stack | uv/pyproject, ruff+mypy+pytest+pre-commit, docker-compose (Postgres/PostGIS, Redis, MinIO, MLflow, Qdrant-or-pgvector), `make dev`, empty FastAPI `/healthz`, web shell, GitHub Actions CI | 12–16 | 1–1.5 wk |
| M2 | Ingestion | USGS client (continuous + latest), NWS alerts poller, MRMS fetch+AOI-crop, NWPS thresholds sync; raw zone layout (Parquet/Zarr on MinIO); backfill CLI (gauges: full IV depth; MRMS: dynamical Zarr 2014→); freshness checks; fixtures for all clients | 25–35 | 2–3 wk |
| M3 | Spark feature pipeline | local PySpark + Delta; WBD/NHDPlus catchments; per-catchment & upstream rainfall windows (15m/1h/3h/6h/24h, antecedent 3/7/30 d); gauge resampling to 15-min grid; training windows; partitioning doc | 25–35 | 2–3 wk |
| M4 | Baselines + event library | event detection from record; frozen event library; persistence + rain-threshold + LightGBM per lead; eval harness (NSE/KGE/POD/FAR/CSI/lead-time-gained); metrics report | 20–28 | 2 wk |
| M5 | PyTorch nowcast | sequence model (LSTM/TFT-style, multi-horizon quantile head); MLflow tracking/registry; ONNX export + parity test; beat-LightGBM-or-document-why | 25–35 | 2–3 wk |
| M6 | Serving on k8s (local) | FastAPI + ONNX Runtime; online feature read (PG/Redis); kind manifests (Deployments, CronJobs, HPA, probes); load test | 20–28 | 2 wk |
| M7 | Map UI + replay | MapLibre + deck.gl layers; gauge panel + forecast chart; time slider; replay of ≥2 events; alert banner; disclaimer | 30–40 | 3 wk |
| M8 | Assistant | tool layer over our APIs; corpus ingest + hybrid retrieval behind one interface; citations + guardrails; golden eval in CI | 20–30 | 2–2.5 wk |
| M9 | Azure | Terraform modules + envs/dev; AKS (Workload Identity, KV CSI), ACR, ADLS, PG Flexible, AI Search, Foundry; Databricks job port; budget alerts; `make up-azure`/`down-azure` | 25–35 | 2–3 wk |
| M10 | Polish | README + GIFs, model card final, demo video script, "what I'd do next" | 8–12 | 1 wk |

**Total ≈ 220–290 h ≈ 20–24 elapsed weeks** → MVP demo (through M8) around **mid-April
2027**, full Azure + polish by **mid-May 2027** at 12 h/wk average. If that's too slow,
the cuts that preserve the portfolio story are: M8 assistant → minimal (tools only, small
corpus), M3 on pandas/Polars first with Spark port later (we'd lose some of the Spark
learning goal — flag before doing this).

## 4. Dependencies

```
M1 ──► M2 ──► M3 ──► M4 ──► M5 ──► M6 ──► M7
        │                           │      │
        └────────► M8 (needs M2 data + M6 API; corpus work can start anytime)
M9 needs M6 (manifests) + M3 (Databricks port) + M8 (AI Search swap)
M10 last
```

External/account dependencies to resolve during M1–M2 (none block local work):
- USGS API key (free sign-up) before the M2 backfill
- GitHub repo named **floodalley** (CI from M1) — Nikola creates it
- Azure **for Students** subscription confirmed (M9; $100 credit — see cost estimate)
- **Anthropic API key** with a monthly spend limit, before M8 (ADR-0007; paid key from
  day one per Nikola)
- RT-FI manual browser check (stretch only — deferred by Nikola on 2026-11-27)

## 5. Risk register

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | 15-min gauge history shallower than metadata suggests (verified: `begin` dates can include non-IV records) | High | Medium — less training data | M2 backfill probes true IV depth per site; daily+peaks supplement; 2015+ era (dense network) carries most label value anyway |
| R2 | USGS API rate limits throttle backfill | Medium | Medium | API key, 429/Retry-After backoff, resumable backfill, cache raw pulls in MinIO so we never re-fetch |
| R3 | MRMS 2-min real-time products not retained far back; replay needs sub-hourly rain for 2015 events | Medium | Medium | dynamical.org hourly Zarr (2014→) for training; NEXRAD Level II (KEWX) for sub-hourly replay visuals of old events |
| R4 | Azure cost overrun | Medium | High (budget $50/mo) | azure-dev is ephemeral (`make down-azure` after demos); budget alerts 50/80/100%; cost estimate (docs/cost-estimate.md) shows always-on exceeds budget → don't run always-on |
| R5 | Model fails to beat baselines at long leads (180 min is genuinely hard for flash floods) | Medium | Medium — honesty is the mitigation | Model ladder keeps every rung; model card documents failures; lead-time-gained vs persistence is the honest headline metric |
| R6 | Flood events are rare → class imbalance, few test events | High | Medium | Event-based splits, include action-stage (not just flood-stage) events, pool across all AOI gauges, quantile regression rather than pure classification |
| R7 | Nikola's K8s/Spark learning curve slows milestones | Medium | Low–Medium | Teaching notes per concept; local-first keeps iteration cheap; milestones sized small |
| R8 | NWPS official forecasts sparse for flashy gauges (verified: many AOI gauges event-driven only) | High | Low | Benchmark vs NWPS only where forecasts exist; persistence is the universal baseline |
| R9 | Scope creep (assistant, stretch features) | Medium | Medium | Stretch gate: nothing starts before MVP demo works end-to-end |
| R10 | Research-project separation | Low | High if violated | Public data only, this repo only; rule restated in README; no cross-imports |

## 6. Engineering standards (apply from M1)

uv + Python 3.12; ruff (lint+format); mypy on `src/`; pytest with recorded-response
fixtures (no live API calls in unit tests); pre-commit; conventional commits; GitHub
Actions (lint, type, test, build, assistant eval); structured logging; config via YAML +
env vars; no secrets in the repo, ever.

## 7. Decisions from Phase 0 review (Nikola, 2026-11-27)

All ten Phase 0 questions answered; plan approved. Recorded decisions:

1. Timeline accepted (~MVP mid-April 2027 at 10–15 h/wk).
2. Azure **for Students** account; cloud env stays ephemeral (Scenario B of the cost estimate).
3. Assistant uses a **paid Anthropic API key from day one** → ADR-0007.
4. Laptop has an **NVIDIA GPU** → M5 training runs locally; no cloud GPU planned.
5. Backfill depth approved (full IV gauge history + hourly MRMS Zarr 2014→ + raw 2-min
   MRMS only for replay windows). Explanation owed to Nikola when M2 ships.
6. Frontend: Vite + React SPA confirmed → ADR-0005 accepted.
7. Event library: Memorial Day 2015 + Oct 2015 for MVP; July 2025 Guadalupe when Phase B lands.
8. GitHub repo name: **floodalley** (directory may stay FloodMonitor).
9. Percentile-based thresholds OK for gauges without NWS categories (label as unofficial).
10. RT-FI browser check deferred — revisit when the crossing stretch feature is scheduled.
