# Learning notes

Short entries, added whenever a new concept enters the project: what it is, why we used
it here, one pitfall. Newest on top.

## HUC (Hydrologic Unit Code) — 2026-11-27
**What:** USGS's nested watershed addressing: 2 digits = region, 8 = subbasin, 12 =
subwatershed; each longer code is contained in the shorter prefix.
**Why here:** our AOI is defined as HUC8 codes (Phase A = 12100203 "San Marcos") instead
of a hand-drawn box, so basin boundaries, gauge membership, and catchment aggregation all
come from one authoritative dataset (WBD).
**Pitfall:** HUC boundaries are drainage divides, not rivers — a town can sit in a
different HUC than the river reach you care about. Wimberley (on the Blanco) is in
12100203 "San Marcos"; don't assume names match intuition.

## OGC API — Features — 2026-11-27
**What:** a REST/JSON standard for geospatial data (`/collections/{c}/items` returning
GeoJSON with `bbox`, `limit`, property filters). USGS rebuilt its water data on it.
**Why here:** it replaces the legacy USGS waterservices (decommissioned Feb 2027), and
its uniform shape means one small client covers sites, time series, and metadata.
**Pitfall:** pagination — `items` responses cap at `limit` and provide `next` links; a
bbox query that silently returns exactly `limit` features is probably truncated.

## ADR (Architecture Decision Record) — 2026-11-27
**What:** a one-page note per significant decision: context, decision, consequences.
**Why here:** the master prompt's rule — cheap-to-reverse decisions get decided and
recorded, expensive ones get asked about first. The records double as interview prep.
**Pitfall:** ADRs describe *why*, not *how* — implementation detail goes in code and
docs; an ADR that reads like a tutorial has lost its job.
