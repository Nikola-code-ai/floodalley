# Learning notes

Short entries, added whenever a new concept enters the project: what it is, why we used
it here, one pitfall. Newest on top.

## Container images are a supply chain, not a given — 2026-11-27
**What:** base images can vanish or rot: MinIO deleted its Docker Hub images in Sep 2026
(we switched to Chainguard's build), and `postgis:16-3.4` sits on EOL Debian bullseye
whose apt repo now 404s (we moved to `17-3.6`).
**Why here:** `make dev` must work on a fresh machine a year from now; every image choice
is a dependency decision, commented in compose/Dockerfiles with the reason.
**Pitfall:** `:latest` hides breakage until the worst moment, but an old pinned tag can
break too (EOL base). Pin, note why, and expect to revisit.

## Compose healthchecks vs `depends_on` — 2026-11-27
**What:** `depends_on` alone only orders container *start*; with
`condition: service_healthy` it waits for the healthcheck to pass.
**Why here:** MLflow needs Postgres actually accepting connections, not merely started —
otherwise it crash-loops on boot ordering.
**Pitfall:** the healthcheck runs *inside* the container, so it can only use binaries the
image ships. Chainguard's MinIO has no curl/mc → no healthcheck possible; we made the
dependent service (mlflow's entrypoint) retry instead. Both patterns are legitimate.

## uv + dependency groups + .python-version — 2026-11-27
**What:** uv manages the venv, lockfile (`uv.lock`), and PEP 735 dependency groups
(`[dependency-groups] dev`); `.python-version` pins the interpreter.
**Why here:** one `uv sync --group dev` gives everyone (and CI) the identical
environment; the lockfile is committed.
**Pitfall:** without `.python-version`, uv happily picks the newest interpreter it can
find — it gave us Python 3.14 while the project targets 3.12. Pin it.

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
