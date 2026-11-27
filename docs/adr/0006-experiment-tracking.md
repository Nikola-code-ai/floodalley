# ADR-0006: Experiment tracking & registry — MLflow (self-hosted locally, Databricks-managed in Azure)

Date: 2026-11-27 · Status: Accepted 2026-11-27

## Context
Master prompt asks us to decide: Azure ML vs MLflow on Databricks for tracking and
registry. Local-first rule means tracking must work offline on the laptop from M4 onward,
long before any Azure resource exists.

## Decision
**MLflow everywhere.** Locally: `mlflow server` in Docker Compose (artifacts in MinIO,
backend store in Postgres). In Azure: the managed MLflow built into Azure Databricks —
same client API, just a different `MLFLOW_TRACKING_URI`. Model lifecycle: experiments →
registered model + alias (`champion`) → ONNX export job reads the registry.

## Consequences
- One API from first LightGBM run to Azure demo; no code changes, only config.
- No Azure ML workspace at all → fewer resources, simpler Terraform, lower cost; we skip
  Azure ML's endpoints/pipelines, which ADR-0002/0004 already cover differently.
- Trade-off: we don't get Azure ML's model catalog/compute UX on the CV — but
  "MLflow on Databricks" is itself a mainstream industry stack, and the registry story
  is what interviews probe.
