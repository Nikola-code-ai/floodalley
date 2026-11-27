# floodalley — Flash Flood Alley Nowcaster

An end-to-end ML system for 0–3 hour flash-flood nowcasts in the Texas Hill Country
(San Marcos & Blanco basins first), built as a portfolio + learning project.

> ⚠️ **This is an experimental student project, not an official warning system.**
> Always follow the National Weather Service, local emergency management, and
> **"Turn Around, Don't Drown."** This product never declares any crossing or river
> "safe", and neither should you.

## Status

**Phase 0 (planning) — complete, awaiting approval.** No application code yet.

- [Project plan, milestones, risks](docs/PLAN.md)
- [Data sources (verified 2026-11-27)](docs/data-sources.md)
- [Architecture](docs/architecture.md) · [ADRs](docs/adr/) · [Cost estimate](docs/cost-estimate.md)
- [Master prompt (project brief)](docs/MASTER_PROMPT.md)

## Ground rules

- Public data only (USGS, NOAA/NWS, WBD). No data or code from any university research
  project. NOAA/NWS data is not NOAA-endorsed; modified data is not "original NOAA data".
- Local first (Docker Compose + kind), Azure second and ephemeral.
- No secrets in this repo. Ever.
