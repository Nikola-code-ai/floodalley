# floodalley — Flash Flood Alley Nowcaster

0–3 hour river-stage nowcasts for the Texas Hill Country (San Marcos & Blanco basins),
built end to end: public-data ingestion → Spark/Delta features → PyTorch model → ONNX on
Kubernetes → a live map with historical replay and a guardrailed "Ask the river" assistant.

> ⚠️ **This is an experimental student project, not an official warning system.**
> Always follow the National Weather Service, local emergency management, and
> **"Turn Around, Don't Drown."** This product never declares any crossing or river
> "safe", and neither should you.

## Run it

| You want… | Do this | Then open |
|---|---|---|
| **The full system** (live map, replay, assistant, on Kubernetes) | `make demo` (= `make dev` + `make k8s-up`) | http://localhost:8088 |
| Just the historical replay (fresh clone, no data needed) | `make web` | http://localhost:5173 → Replay |
| Dev loop | `make dev`, `make api`, `make web` | http://localhost:5173 |

Prereqs: Docker, kind, kubectl, uv, Node 22. The ONNX model and the replay bundles are
committed, so the replay works without any backfill. Rebuilding data and models:
[docs/runbook.md](docs/runbook.md).

The assistant uses Claude (`claude-haiku-4-5`) when `FLOODALLEY_ANTHROPIC_API_KEY` is set
in `.env`; otherwise a deterministic offline mode answers from the same tools and sources.

## What's inside

```mermaid
flowchart LR
  subgraph sources[Public data]
    USGS[USGS gauges<br/>OGC API]; MRMS[NOAA MRMS radar<br/>S3 + Zarr archive]; NWS[NWS alerts]; NWPS[NWPS thresholds]
  end
  subgraph kind[kind cluster]
    CJ[CronJobs<br/>ingest · online-refresh · freshness]
    API[API pod — FastAPI + ONNX Runtime<br/>serves the SPA too · HPA 1–3]
  end
  subgraph compose[docker compose]
    PG[(Postgres/PostGIS<br/>online features)]; S3[(MinIO<br/>raw + Delta)]; ML[MLflow]
  end
  sources --> CJ --> PG & S3
  S3 -->|Spark: features build| S3
  S3 -->|floodalley train| ML
  ML -. ONNX .-> API
  PG --> API --> UI[Map · gauge panel · replay · Ask the river]
```

| Milestone | What it delivers | Docs |
|---|---|---|
| M1–M2 | uv/ruff/mypy/CI skeleton; USGS, NWS, NWPS, MRMS ingestion + 12-year backfills | [data-sources](docs/data-sources.md) |
| M3 | PySpark + Delta features: 15-min gauge grid, basin rain windows, training table | [spark-pipeline](docs/spark-pipeline.md) |
| M4 | Event library, baselines, lead-time-aware evaluation harness (MLflow) | |
| M5 | LightGBM + **LSTM quantile nowcaster → ONNX**, event/time-blocked split | [**model card**](docs/model-card.md) |
| M6 | kind: API Deployment, CronJobs, HPA, probes, load test | [k8s](docs/k8s.md) |
| M7 | MapLibre map, gauge panel + forecast band, alerts, **replay of 2 floods** | |
| M8 | RAG + tools assistant, guardrails, golden eval in CI | [ADR-0007](docs/adr/0007-assistant-llm.md) |
| M9 | Azure (Terraform, AKS, …) — **not started**: needs a cost go-ahead | [cost estimate](docs/cost-estimate.md) |

## Headline results (held-out 2015 + 2025, all 15 gauges)
The served LSTM gives **45 min median warning at the 1-hour horizon** (LightGBM 15,
persistence 0) and **105 min at 3 hours**, but LightGBM is more accurate (event MAE at
+3 h 0.40 ft vs 0.47) with fewer false alarms. On the held-out Memorial Day 2015 flood it
raised a Watch ~4 h before Wimberley crossed action stage — and under-forecast the
record 40.2 ft crest by ~30 ft. All of it, including the failures:
[docs/model-card.md](docs/model-card.md).

## Ground rules
- Public data only (USGS, NOAA/NWS, WBD). No data or code from any university research
  project. NOAA/NWS data is not NOAA-endorsed; modified data is not "original NOAA data".
  MRMS archive via dynamical.org (CC BY 4.0). Basemap © OpenFreeMap / OpenStreetMap.
- Local first (Docker Compose + kind), Azure second and ephemeral.
- No secrets in this repo. Ever.

More: [plan](docs/PLAN.md) · [architecture](docs/architecture.md) · [ADRs](docs/adr/) ·
[learning notes](docs/learning-notes.md) · [runbook](docs/runbook.md)
