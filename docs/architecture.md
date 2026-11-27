# floodalley — Architecture (Phase 0 draft)

Three views: data flow, local deployment, Azure deployment. The contract between them:
**the same containers and manifests run in both environments; only backing services and
configuration change** (MinIO→ADLS, local Spark→Databricks, Qdrant/pgvector→AI Search,
Ollama/free-tier→Foundry).

## 1. Data flow

```mermaid
flowchart TB
    subgraph sources["External sources (all public)"]
        USGS["USGS OGC API<br/>stage + discharge, 5–15 min"]
        MRMS["NOAA MRMS<br/>S3 GRIB2 (2 min) + dynamical Zarr (hourly, 2014→)"]
        NWS["NWS API<br/>active alerts"]
        NWPS["NWPS API<br/>flood categories, official forecasts,<br/>USGS↔NWM crosswalk"]
        WBD["USGS WBD / NHDPlus HR<br/>basins + river network (static)"]
    end

    subgraph ingest["Ingestion (Python workers, K8s CronJobs)"]
        IU["usgs sync (5 min)"]
        IM["mrms fetch + AOI crop (2–10 min)"]
        IN["nws alerts poll (1–2 min)"]
        IP["nwps thresholds sync (daily)"]
        IB["backfill CLI (one-shot)"]
    end

    RAW[("Raw zone<br/>Parquet / Zarr<br/>MinIO → ADLS Gen2")]
    SPARK["PySpark + Delta<br/>• catchment & upstream rainfall windows<br/>• gauge series cleaning / 15-min grid<br/>• training window assembly"]
    FEAT[("Curated feature tables<br/>Delta Lake")]

    subgraph train["Training"]
        BASE["baselines: persistence, threshold, LightGBM"]
        SEQ["PyTorch seq model<br/>multi-horizon quantile (P10/P50/P90)"]
        MLF["MLflow tracking + registry"]
        ONNX["ONNX export"]
    end

    subgraph online["Online path"]
        PG[("Postgres/PostGIS<br/>latest features, gauge metadata")]
        REDIS[("Redis<br/>hot cache")]
        INF["Inference API<br/>FastAPI + ONNX Runtime"]
        ASSIST["Assistant service<br/>RAG + tools"]
        VEC[("Vector index<br/>pgvector → Azure AI Search")]
    end

    WEB["Web app<br/>MapLibre + deck.gl<br/>REST + SSE"]

    USGS --> IU --> RAW
    MRMS --> IM --> RAW
    NWS --> IN --> PG
    NWPS --> IP --> PG
    USGS --> IB --> RAW
    WBD --> SPARK
    RAW --> SPARK --> FEAT
    FEAT --> BASE & SEQ
    BASE & SEQ --> MLF --> ONNX --> INF
    IU --> PG
    IM --> PG
    PG --> INF
    REDIS <--> INF
    INF --> WEB
    INF -- "tools" --> ASSIST
    VEC --> ASSIST --> WEB
    FEAT -. "replay slices" .-> INF
```

Replay mode reads frozen event slices (rain tiles + gauge series + stored model outputs)
through the same API, so the UI codepath is identical for "now" and "then".

## 2. Local deployment (daily development)

```mermaid
flowchart LR
    subgraph laptop["Nikola's laptop"]
        subgraph compose["Docker Compose (make dev)"]
            PG[("Postgres + PostGIS")]
            REDIS[("Redis")]
            MINIO[("MinIO<br/>raw + curated zones")]
            MLF["MLflow server"]
            QD[("pgvector (in PG)<br/>or Qdrant")]
        end
        subgraph kind["kind cluster (make k8s-dev)"]
            CRON["CronJobs: usgs / mrms / nws / nwps"]
            API["Deployment: inference API + HPA + probes"]
            AST["Deployment: assistant"]
            FE["Deployment: web (static via nginx)"]
        end
        SPARKL["local PySpark (uv-run, Delta on MinIO)"]
        TRAIN["training runs (CPU/GPU) → MLflow"]
        BROWSER["browser → localhost"]
    end
    EXT(("public data APIs"))
    EXT --> CRON
    CRON --> MINIO & PG
    SPARKL <--> MINIO
    TRAIN <--> MLF
    API --> PG & REDIS
    BROWSER --> FE --> API
    AST --> API & QD
```

Two tiers on purpose: plain Compose for stateful backing services (fast, simple), kind
only for things we actually want to learn/demo on Kubernetes (our own workloads). We do
not run databases inside kind.

## 3. Azure deployment (azure-dev, ephemeral)

```mermaid
flowchart TB
    subgraph azure["Azure (terraform envs/dev — up for demos, down after)"]
        subgraph aks["AKS (1–2 small nodes, Workload Identity)"]
            CRONA["CronJobs: ingestion"]
            APIA["inference API + HPA"]
            ASTA["assistant"]
            FEA["web app"]
            CSI["Key Vault CSI driver"]
        end
        ACR["Container Registry"]
        ADLS[("ADLS Gen2<br/>raw + curated")]
        DBX["Azure Databricks<br/>feature job (Delta)"]
        PGA[("PG Flexible Server<br/>+ PostGIS")]
        KV["Key Vault"]
        AIS["Azure AI Search<br/>hybrid retrieval"]
        FOUND["Microsoft Foundry<br/>LLM + embeddings"]
        MON["Azure Monitor /<br/>App Insights"]
        BUD["Budget: $50/mo<br/>alerts 50/80/100%"]
    end
    USERS(("demo users")) --> FEA
    GH["GitHub Actions"] -- "build/push" --> ACR -- "pull" --> aks
    CRONA --> ADLS & PGA
    DBX <--> ADLS
    APIA --> PGA
    ASTA --> AIS & FOUND
    CSI --> KV
    aks --> MON
```

Secrets flow: pods authenticate via **Workload Identity** (federated, no stored
credentials) and mount secrets through the **Key Vault CSI driver** — no secrets in env
files, images, or the repo. Terraform tags every resource
`project=floodalley, owner=nikola, ttl=<date>`.

## 4. Service boundaries (planned packages → containers)

| Container | Source | Notes |
|---|---|---|
| `floodalley-ingest` | `src/floodalley/ingest` | one image, CronJob args pick the worker |
| `floodalley-api` | `src/floodalley/serving` | FastAPI + ONNX Runtime; REST + SSE; model version in every response |
| `floodalley-assistant` | `src/floodalley/assistant` | tools call the API over HTTP (same interface users get) |
| `floodalley-web` | `web/` | static build served by nginx |
| Spark job | `src/floodalley/spark_jobs` | spark-submit locally; Databricks wheel job in Azure |

Decisions behind this document are recorded in `docs/adr/`.
