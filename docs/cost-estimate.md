# Azure dev environment — cost estimate (Phase 0, prices as of Nov 2026)

Estimates use East US / South Central US pay-as-you-go list prices, rounded. Re-price
with the Azure Pricing Calculator before M9; these are planning numbers, not quotes.
Budget target: **$50/month** (to be confirmed), with alerts at 50/80/100%.

## Scenario A — always-on (what we will NOT do)

| Resource | Sizing | ~$/month |
|---|---|---|
| AKS control plane | Free tier | 0 |
| AKS nodes | 2 × B2s (2 vCPU / 4 GB) | ~30 |
| Standard Load Balancer + public IP | 1 LB, 1 IP | ~22 |
| Azure Container Registry | Basic | 5 |
| ADLS Gen2 | ~50 GB + transactions | ~2–4 |
| PostgreSQL Flexible Server | B1ms + 32 GB | ~16–20 |
| Azure AI Search | **Free tier F** | 0 |
| Key Vault, Monitor/App Insights | light use | ~2–5 |
| Azure Databricks | Free Edition for dev; a few demo job-hours on 1 small node | ~5–10 |
| Foundry (Azure OpenAI) | small model, light eval/demo traffic | ~3–8 |
| **Total** | | **~85–110/mo → exceeds budget** |

Conclusion: always-on does not fit $50/month. That's fine — the master prompt already
says azure-dev is short-lived.

## Scenario B — ephemeral, ~10 h/week up (the plan)

Compute (AKS nodes, LB/IP, PG, Databricks clusters) billed only while up: ~40 h/mo ≈ 6%
of the month. Storage-class items (ACR, ADLS, Key Vault) persist between demos.

| Bucket | ~$/month |
|---|---|
| Compute @ ~40 h/mo (AKS nodes, LB, PG run-hours, Databricks demo jobs) | ~6–10 |
| Persistent: ACR Basic + ADLS + Key Vault + Monitor | ~8–11 |
| Foundry tokens (demos + golden eval runs) | ~3–8 |
| **Total** | **~$17–29/mo** ✅ comfortably inside $50 |

Caveats:
- PG Flexible Server supports stop (auto-restarts after 7 days); `make down-azure`
  destroys it entirely — demo data is reseedable by design, nothing precious lives only
  in Azure.
- Databricks Free Edition covers development; we only pay for the "real Azure Databricks
  job" demo needed for M9's story.
- The sneaky costs on student projects are the Load Balancer + public IP and forgotten
  disks — both die with `terraform destroy`, which is why teardown is a first-class
  Makefile target and every resource carries a `ttl` tag.

## Student credits

- **Azure for Students**: $100 credit / 12 months + free-tier services, no credit card.
  Scenario B fits ~4–6 months of demos inside that credit alone.
- Confirm what Nikola actually has (Azure for Students vs a personal pay-as-you-go sub)
  before M9; budget alert amount ($50 default) confirmed then too.
- Guardrails in Terraform: budget + alerts at 50/80/100%, `project/owner/ttl` tags on
  every resource, one-command teardown, and the operating rule: **no `terraform apply`
  without showing resources + cost + teardown command and getting a yes.**
