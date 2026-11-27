# ADR-0004: Orchestration — Kubernetes CronJobs (+ Databricks Workflows for Spark in Azure)

Date: 2026-11-27 · Status: Accepted 2026-11-27

## Context
Recurring work: USGS sync (~5 min), MRMS fetch (~2–10 min), NWS alerts (~1–2 min), NWPS
thresholds (daily), feature refresh, training (manual). Candidates: K8s CronJobs,
Airflow/Dagster, Databricks Workflows.

## Decision
**Kubernetes CronJobs** for all recurring ingestion, locally (kind) and on AKS — same
manifests. Each job is idempotent, writes watermarks to Postgres, and exposes freshness
metrics; a tiny `freshness` check alerts when any source goes stale. The Spark feature
job runs by `spark-submit` locally and as a **Databricks Workflow** in Azure (it's the
native wrapper there, not a second orchestrator). Training stays a manual CLI
(`floodalley train`) by design — reproducibility over automation at this stage.

## Consequences
- Zero extra infrastructure; CronJobs are part of the K8s learning goal anyway
  (Deployment vs Job vs CronJob goes in learning-notes).
- We give up DAG dependencies, backfill UI, and retry graphs. Our "DAG" is two edges
  deep (ingest → features), and idempotency + watermarks cover it. If pipeline complexity
  grows real dependencies, Dagster is the first candidate — revisit then.
- Pitfall to teach: CronJob concurrency policy (`Forbid`) and missed-schedule behavior;
  a slow MRMS fetch must not stampede.
