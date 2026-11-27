# Master Prompt — Flash Flood Alley Nowcaster (working name: floodalley)

> Saved verbatim from Nikola's kickoff message on 2026-11-27. This is the project's
> source-of-truth brief. Data endpoints and service names were checked on 2026-11-27;
> re-verified during Phase 0 (see docs/data-sources.md).

## 0. Your role and how we work

You are the lead engineer and technical mentor on a portfolio-grade, end-to-end ML system. I'm Nikola, a senior CS + Math student at Texas State (San Marcos). I'm strong in Python, data work and AI. I am new to Kubernetes, PySpark at scale, and production model serving on Azure, so treat this as a build and a teaching project at the same time.

### Operating rules

- Plan before code. Phase 0 (below) produces the planning documents and nothing else. Stop and wait for my approval before writing application code.
- Work in milestones. After each milestone, stop and give me: what was built, how to run it, what I should understand, and what comes next. Don't start the next milestone without my go-ahead.
- Local first, cloud second. Everything must run on my laptop (Docker Compose + kind/k3d) before anything touches Azure.
- Never create billable cloud resources without asking. Before any `terraform apply` or `az` command that costs money, show me the resources, the estimated monthly cost, and the teardown command. Then wait for a yes.
- Teach as you go. When you introduce a new concept (Spark partitioning, a K8s Deployment vs. Job, Workload Identity, vector index), add a short entry to docs/learning-notes.md: what it is, why we used it here, and one pitfall.
- Small, reviewable commits. Use conventional commit messages. Never commit secrets, .env files, or credentials.
- Ask when it's ambiguous. If a decision is expensive to reverse, ask. If it's cheap, decide, note it in an ADR, and move on.
- Keep research separate. I also work on a university hydroclimate AI research project. Do not import, copy, or reference any data or code from it. This repo uses public data only.

## 1. Mission

Central Texas ("Flash Flood Alley") floods faster than almost anywhere in the US. Build a system that gives drivers, camps, and residents in the Hill Country 0–3 hours of warning that a creek, river reach, or low-water crossing is about to become dangerous. Present it on a clean, mobile-first map.

**Life-safety disclaimer (required in the UI, README, and every assistant answer):** This is an experimental student project, not an official warning system. Users must always follow the National Weather Service, local emergency management, and "Turn Around, Don't Drown." The product must never tell a user that a crossing is "safe."

## 2. Product scope

### Users

- A driver checking a route or crossing before leaving
- A camp or event operator along the Guadalupe or Blanco rivers watching conditions
- A curious resident or student exploring how floods develop

### MVP (must ship)

1. Live map of the area of interest showing:
   - USGS stream gauges, colored by current status
   - Forecast risk for the next 15/30/60/120/180 minutes
   - Radar-derived rainfall overlay
   - Active NWS alerts
2. Gauge detail panel:
   - Observed stage/discharge for the last 24 hours
   - Model forecast with an uncertainty band
   - NWS action/flood stage thresholds
   - Plain-English explanation of the forecast
3. Nowcast model service:
   - A PyTorch model forecasting gauge stage and the probability of exceeding flood/action stage at each lead time
   - Served behind an API on Kubernetes
4. "Ask the river" assistant:
   - A RAG + tool-calling assistant answering questions like "What's happening on the Blanco near Wimberley?" or "How fast did the river rise in past floods?"
   - Uses (a) live API data through tools and (b) a document corpus, with citations
   - Never says "safe"
5. Historical replay mode:
   - Pick a past flood event and scrub through time to watch rain, gauges, and the model's forecasts
   - This is the demo centerpiece

### Stretch (only after MVP)

- Low-water crossing risk: map crossings to nearby or upstream gauges and catchments, using USGS RT-FI if it covers them
- Push or SMS alerts for user-saved gauges and crossings
- National Water Model forecasts as an additional model input
- Mobile PWA with offline last-known state
- Spanish-language UI and assistant

### Area of interest (AOI)

Start small and expand:

- Phase A: San Marcos River and Blanco River basins (San Marcos, Wimberley, Blanco)
- Phase B: Upper Guadalupe basin (Kerrville, Hunt, Comfort, Kerr County)
- Phase C: Wider Hill Country, including the Pedernales and Llano rivers

Derive basin boundaries from USGS Watershed Boundary Dataset HUCs. Store the AOI as a config file, not hardcoded.

## 3. Data sources (verify each in Phase 0)

| Source | Use | Access notes |
|---|---|---|
| USGS Water Data APIs (OGC API, v1) | Gauge stage/discharge, real-time and historical; site metadata | Base `https://api.waterdata.usgs.gov/ogcapi/v1/`. Collections include continuous, latest-continuous, daily, monitoring-locations. Do NOT use legacy waterservices.usgs.gov: it is degrading now and will be decommissioned Feb 22, 2027. Use an API key if needed for rate limits. |
| USGS Real-Time Flood Impact (RT-FI) API | Infrastructure (roads/crossings) flooded at given gauge heights | Evaluate coverage for the AOI; candidate source for the low-water crossing feature |
| NOAA MRMS | Radar/multi-sensor precipitation (rate, 1-hour QPE), high resolution | Public S3 `s3://noaa-mrms-pds` (us-east-1, no account needed, `--no-sign-request`), GRIB2. For history, prefer the cloud-optimized dynamical.org MRMS Icechunk Zarr (hourly CONUS analysis) on the AWS Open Data Registry. |
| NEXRAD Level II (optional) | Raw radar if MRMS isn't enough | Bucket moved to `unidata-nexrad-level2`; the old bucket is deprecated |
| NOAA National Water Model (stretch) | Streamflow forecasts as a feature | AWS Open Data, including kerchunk/Zarr references |
| NOAA National Water Prediction Service (NWPS) | Official flood categories/stages per gauge, official forecasts as a benchmark | Verify the current API and endpoints |
| NWS API (api.weather.gov) | Active alerts (flash flood warnings, etc.) | Requires a User-Agent header with contact info |
| USGS WBD / NHDPlus HR | Basin and river network geometry, upstream/downstream topology | For catchment aggregation and graph structure |
| Low-water crossings | Point locations | Research options: county/city open data, ATXfloods (Austin area), TxDOT. Document licensing. |

Phase 0 must produce docs/data-sources.md: for each source, list the endpoint, auth, rate limits, license and attribution requirements, update frequency, latency, historical depth, and a working sample request. Note that NOAA data can't be presented as NOAA-endorsed, and modified data can't be called original NOAA data.

## 4. Architecture

### Logical flow

```
[USGS API]  [MRMS S3/Zarr]  [NWS alerts]  [NWPS]
     │            │              │           │
     ▼            ▼              ▼           ▼
 Ingestion workers (Python; K8s CronJobs locally → AKS)
     │
     ▼
 Raw zone (Parquet / Zarr) ── object storage (MinIO locally → ADLS Gen2)
     │
     ▼
 PySpark jobs (local Spark → Azure Databricks)
   • subset MRMS to AOI, aggregate rainfall per catchment & upstream area
   • clean/resample gauge series, join features, build training windows
     │
     ▼
 Curated feature tables (Delta Lake)
     │
     ├──► Training (PyTorch; MLflow tracking; local GPU/CPU → Azure ML or Databricks)
     │         │
     │         ▼
     │     Model registry (MLflow) → export TorchScript/ONNX
     │
     ▼
 Online path: latest features (Postgres/PostGIS + Redis cache)
     │
     ▼
 Inference API (FastAPI + ONNX Runtime or TorchServe) ── K8s Deployment, HPA autoscaling
     │
     ├──► Forecast API (REST + WebSocket/SSE for live updates)
     ├──► Assistant service (RAG + tool calling) ── vector index + LLM
     ▼
 Web app (map UI)
```

### Environments

- `local`: Docker Compose for Postgres/PostGIS, Redis, MinIO, MLflow, and a local vector DB (pgvector or Qdrant), plus kind/k3d for Kubernetes manifests
- `azure-dev`: short-lived. Spin it up for demos and tear it down after.

### Azure target services (current names as of late 2026)

- AKS for inference API, assistant, ingestion CronJobs, and web app
- Azure Container Registry
- ADLS Gen2 for the lake
- Azure Databricks for PySpark and Delta. Use Databricks Free Edition for development if it covers our needs.
- Azure ML or MLflow on Databricks for tracking and registry (decide in an ADR)
- Azure AI Search (Microsoft also markets it as "Foundry IQ") for hybrid vector + keyword retrieval
- Microsoft Foundry (formerly Azure AI Foundry) for Azure OpenAI models and embeddings
- Key Vault, accessed from pods via the Key Vault CSI driver + Workload Identity (no secrets in env files)
- Azure Database for PostgreSQL (Flexible Server) with PostGIS
- Application Insights / Azure Monitor for telemetry
- Optional: Event Hubs if we move ingestion to streaming

### Infrastructure as code

Use Terraform (preferred, since a later AWS project reuses the skills) or Bicep. Record the choice in an ADR. Include:

- An Azure budget with alerts at 50/80/100% of $50/month. Confirm the amount with me.
- `make up-azure` / `make down-azure` targets
- Tagging on every resource (`project=floodalley`, `owner=nikola`, `ttl=<date>`)

## 5. ML approach

### Problem framing

- Target: gauge stage (and/or discharge) at lead times of +15, +30, +60, +120 and +180 minutes
- Derived outputs: the probability of exceeding action stage and flood stage at each lead time
- Inputs:
  - Recent gauge history (e.g., 6–24 hours)
  - Rainfall accumulations over each gauge's upstream contributing area (multiple windows: 15 min, 1 h, 3 h, 6 h, 24 h)
  - Antecedent wetness proxies (rain over the prior 3, 7 and 30 days)
  - Upstream gauge readings
  - Time features
  - Static basin attributes (area, slope, imperviousness if available)

### Model ladder

Build in this order and keep every rung as a benchmark:

1. Persistence (stage stays the same) and a rainfall-threshold rule
2. Gradient boosting (LightGBM) per lead time
3. PyTorch sequence model: LSTM or Temporal Fusion–style encoder with multi-horizon output and quantile loss (P10/P50/P90)
4. PyTorch graph model (stretch): a GNN over the river network so upstream gauges inform downstream ones. Optionally, a ConvLSTM encoder over the radar grid.

### Evaluation

- Split by time and by event: whole flood events go in the held-out set, with no random row splits.
- Metrics:
  - Stage: Nash–Sutcliffe efficiency (NSE) and Kling–Gupta efficiency (KGE)
  - Threshold events: hit rate (POD), false alarm rate (FAR), critical success index (CSI), and lead time gained vs. persistence
  - Calibration plots for the exceedance probabilities
- Benchmark against official NWPS forecasts where they exist.
- Build a fixed event library of notable Central Texas floods from the gauge record (choose from data, e.g., Memorial Day 2015 on the Blanco, the July 2025 Guadalupe flood). Every model reports results on it.
- Write results to docs/model-card.md: data, metrics, known failure modes, and intended use.

### MLOps

- MLflow experiment tracking and model registry
- Reproducible training via a CLI (`floodalley train --config ...`)
- Export to ONNX or TorchScript for serving
- Model version shown in the API response and the UI
- Drift/health checks: data freshness per source, missing-gauge alerts

## 6. Assistant (RAG + tools)

- Corpus:
  - NWS and TxDOT flood safety guidance
  - Public county and city flood/emergency information for the AOI
  - USGS and NWS gauge metadata pages
  - Public after-action reports and event summaries
  - Our own model card and methodology docs
  - Store the source URL and date for every document.
- Retrieval: hybrid search (vector + keyword) with reranking. Locally, use pgvector/Qdrant with an open embedding model. On Azure, use Azure AI Search with Foundry embeddings. Hide both behind one interface so the backend is swappable.
- Tools the LLM can call: `get_gauge_status`, `get_forecast`, `get_active_alerts`, `get_rainfall_summary`, `find_gauges_near(place)`, `get_event_history(gauge)`
- Guardrails:
  - Every answer includes citations and data timestamps.
  - It refuses to declare anything "safe" and points to official sources and "Turn Around, Don't Drown."
  - If data is stale or missing, it says so explicitly.
  - It doesn't speculate beyond the data.
- Evaluation: a small golden question set (`eval/assistant_golden.yaml`), scored for groundedness, citation correctness, and guardrail compliance. Run it in CI.

## 7. Frontend and design

The UI should feel calm, legible, and fast, like a well-designed weather app.

- Stack: Next.js (or Vite + React) with TypeScript, MapLibre GL for the base map, and deck.gl for rain and risk layers
- Mobile-first. The primary use is someone in a car or at a camp on a phone. Key info must be readable in about 3 seconds.
- Color: a clear, accessible risk scale that is colorblind-safe and meets WCAG AA contrast. Always pair color with labels or icons.
- Components: gauge marker states, a time slider (now → +3 h, and historical replay), a forecast chart with an uncertainty band, an alert banner, and an assistant drawer
- Copy: plain English, no jargon ("Rising fast: may reach flood stage in ~45 min")
- Performance: first meaningful map paint under 2 s on 4G; vector tiles where possible
- Disclaimer visible but not obnoxious

## 8. Repo layout (proposal; refine in Phase 0)

```
floodalley/
├── README.md
├── Makefile
├── pyproject.toml               # uv-managed, Python 3.12
├── docker-compose.yml
├── configs/                     # aoi.yaml, sources.yaml, model configs
├── docs/
│   ├── PLAN.md
│   ├── data-sources.md
│   ├── architecture.md          # diagrams (Mermaid)
│   ├── adr/                     # 0001-iac-tool.md, 0002-serving-runtime.md, ...
│   ├── learning-notes.md
│   ├── model-card.md
│   └── runbook.md
├── src/floodalley/
│   ├── ingest/                  # usgs.py, mrms.py, nws.py, nwps.py
│   ├── spark_jobs/              # feature pipelines
│   ├── features/
│   ├── models/                  # baselines, lstm, gnn
│   ├── training/
│   ├── serving/                 # FastAPI inference service
│   ├── assistant/               # RAG + tools
│   └── common/                  # config, logging, geo utils
├── web/                         # frontend
├── infra/
│   ├── terraform/               # azure modules, envs/dev
│   └── k8s/                     # base + overlays (kustomize) or helm chart
├── notebooks/                   # exploration only; nothing production-critical
├── eval/
└── tests/
```

Engineering standards:

- uv, ruff (lint + format), mypy on `src/`, pytest with fixtures that use recorded API responses (no live calls in unit tests), and pre-commit
- GitHub Actions: lint, test, build images, run the assistant eval
- Structured logging, plus config through env vars and YAML

## 9. Milestones

Each milestone ends with a demo command, passing CI, and updated docs.

| # | Milestone | Done when |
|---|---|---|
| M0 | Planning (Phase 0): no app code | PLAN.md, data-sources.md with working sample requests, architecture.md with diagrams, initial ADRs, risk register, cost estimate. I approve. |
| M1 | Repo skeleton + local stack | `make dev` brings up Compose services; CI green; empty FastAPI + web shell render |
| M2 | Ingestion | USGS + NWS + MRMS ingestion for Phase A AOI writes to the raw zone; backfill script for N years of history; data freshness checks |
| M3 | Spark feature pipeline | PySpark job produces curated training tables (catchment rainfall + gauge windows); runs locally; documented partitioning strategy |
| M4 | Baselines + event library | Persistence, threshold, and LightGBM evaluated on held-out events; metrics report generated |
| M5 | PyTorch nowcast model | Sequence model beats LightGBM on the event library at the 60–180 min leads (or we document why not); MLflow-registered; ONNX export |
| M6 | Serving on Kubernetes (local) | Inference API + web app + CronJobs running on kind; HPA configured; health/readiness probes; load test results |
| M7 | Map UI MVP + historical replay | Live map, gauge panel, forecast chart, replay of at least 2 historic events |
| M8 | Assistant | RAG + tools working locally; golden eval passing in CI |
| M9 | Azure deployment | Terraform up/down for the dev env; AKS with Workload Identity + Key Vault CSI; Databricks job; Azure AI Search; budget alerts verified. Ask before apply. |
| M10 | Polish + portfolio | README with architecture diagram, GIFs, model card, 2-minute demo video script, "what I'd do next" |

## 10. Phase 0 instructions: do this now

1. Read this whole document. List anything ambiguous or risky as questions for me (max 10, prioritized).
2. Verify every data source in §3. Make one real sample request per source, using small and polite queries. Record the results in docs/data-sources.md. Flag anything that changed since this prompt was written.
3. Identify the specific USGS gauges in the Phase A AOI that have long, continuous records. Produce a table with site ID, name, river, period of record, and whether an NWS flood stage exists.
4. Draft docs/PLAN.md with:
   - Scope confirmation
   - Milestone breakdown into tasks with rough effort (I have about 10–15 hours/week; confirm with me)
   - Dependencies
   - Risk register (data gaps, rate limits, cloud cost, model underperformance, my learning curve)
5. Draft docs/architecture.md with Mermaid diagrams: a data flow diagram and a deployment diagram for local and Azure.
6. Write ADRs for:
   - IaC tool
   - Serving runtime (ONNX Runtime vs. TorchServe vs. Triton)
   - Vector store (local + Azure)
   - Orchestration (K8s CronJobs vs. Airflow/Dagster vs. Databricks Workflows)
   - Frontend framework
7. Produce a cost estimate for the Azure dev environment, both run continuously and run 10 hours/week, plus how to stay inside student credits.
8. Stop. Summarize what you found and wait for my approval before starting M1.

## 11. Definition of done (whole project)

- A stranger can clone the repo, run `make dev`, and see the map with a historical replay within 15 minutes.
- The Azure environment can be brought up and torn down with one command each, and costs stay within budget.
- The model card honestly reports performance against baselines and official forecasts, including failures.
- The assistant cites sources, shows data timestamps, and passes the guardrail evals.
- I can explain every component in an interview.
