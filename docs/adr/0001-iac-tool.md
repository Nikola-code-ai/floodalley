# ADR-0001: Infrastructure as code — Terraform

Date: 2026-11-27 · Status: Accepted 2026-11-27 (re-check provider versions at M9 kickoff)

## Context
We need IaC for the ephemeral `azure-dev` environment (AKS, ACR, ADLS, PG Flexible, Key
Vault, AI Search, Databricks, budget). Candidates: Terraform, Bicep. Nikola plans a later
AWS project and wants transferable skills. The environment must be created and destroyed
with one command each, repeatedly.

## Decision
**Terraform** (azurerm + azuread + databricks providers), structured as
`infra/terraform/modules/*` + `infra/terraform/envs/dev`. Remote state in an Azure
Storage container created by a tiny bootstrap script (the only resource not managed by
the main stack). `make up-azure` / `make down-azure` wrap plan/apply/destroy; apply always
shows the plan and waits for explicit confirmation per the operating rules.

## Consequences
- Skills transfer directly to AWS later; one language for all clouds.
- Repeated create/destroy cycles are Terraform's home turf; `destroy` gives us a
  trustworthy teardown, which is our main cost control.
- Cost: azurerm occasionally lags brand-new Azure features vs Bicep; acceptable — we use
  mature services only.
- Pitfall to teach: state is the source of truth; never hand-edit resources the stack
  owns ("drift").
