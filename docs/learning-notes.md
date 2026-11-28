# Learning notes

Short entries, added whenever a new concept enters the project: what it is, why we used
it here, one pitfall. Newest on top.

## CronJobs are the ops unit; a failing check is an alert — 2026-11-28
**What:** each ingest worker is a K8s CronJob (`concurrencyPolicy: Forbid`,
`backoffLimit`, `activeDeadlineSeconds`); the freshness check is a CronJob whose
non-zero exit makes a *visible failed Job* — alerting with zero alerting infra.
**Why here:** the M2 watermark design pays off: killed/overlapping/rerun jobs are
safe, so K8s can treat workers as disposable. We watched it degrade partially in real
time: MinIO full → MRMS jobs fail → freshness says `mrms/* STALE` while NWS stays OK.
**Pitfall:** `backoffLimit: 0` on the freshness job on purpose — retrying a staleness
check can't make data fresher, it only hides the failed Job you wanted to see.

## Services without selectors — 2026-11-28
**What:** a Service with no pod selector gets its backends from a hand-written
Endpoints object. Pods use one DNS name (`postgres`) in every environment; only the
Endpoints change (local: the host's docker gateway IP; Azure: managed endpoints).
**Why here:** workloads stay identical from kind to AKS — the environment overlay
swaps plumbing, never app config.
**Pitfall #1:** address family. The kind docker network is dual-stack and
`IPAM.Config[0]` was the *IPv6* gateway; an IPv6 endpoint behind an IPv4 ClusterIP =
"connection refused" with zero hints. Select the IPv4 gateway explicitly.
**Pitfall #2:** our Settings use `env_prefix="FLOODALLEY_"` — the pods' unprefixed
`DATABASE_URL` was silently ignored (so was the unprefixed `USGS_API_KEY` in `.env`!).
Config has exactly one spelling; "silently ignored" is the worst failure mode, so
prefer startup logs that print which config source won.

## Container image size is a budget — 2026-11-28
**What:** the app image hit **7.6 GB** from two compounding mistakes: a stale
`uv.lock` still listing pyspark as a core dep (moving it to an extra in pyproject
does nothing until `uv lock` runs), and a second full `uv sync` layer re-linking the
whole venv (~3 GB duplicated). Fixed: lock regenerated + final layer is
`uv pip install --no-deps .` → 2.9 GB.
**Why here:** a 7.6 GB image filled the disk via tripling (docker + load tar + inside
the kind node) and took MinIO down with it — image bloat is an *operational* failure.
**Pitfall:** `docker history <image>` is the five-second diagnosis: one fat layer =
one guilty RUN instruction.

## Forecast verification: POD, FAR, CSI — 2026-11-28
**What:** the NWS trio for yes/no event forecasts. POD = detected events / all events;
FAR = false alarm runs / all alarm runs; CSI = hits / (hits + misses + false alarms) —
one number balancing both failure modes. We add median *lead time*: minutes between
the first alarm and the actual threshold crossing.
**Why here:** MAE can't distinguish "useful warning" from "useless hindsight". Our
persistence baseline scored POD 1.0, FAR 0.0 — and **0 minutes of lead time**. It
"predicts" the crossing at the moment it happens. Rate-of-rise bought a 22-minute
median lead and paid FAR 0.40. That trade *is* the problem the ML model must beat.
**Pitfall:** count false alarm *runs* (contiguous episodes), not false alarm rows — or
one long bogus alarm counts 100× and short ones vanish.

## Event library before models — 2026-11-28
**What:** detect flood episodes (threshold crossings + buffer, merged within 48 h)
once, store them as data (`curated/events`), and make every split and metric refer to
them.
**Why here:** rivers are quiet ~99% of the time, so row-level metrics are dominated by
"flat line predicts flat line" (persistence overall MAE: 0.013 ft at 1 h — absurdly
flattering; event-window MAE is 76× worse). And random row splits would put minute
t in train and t+15min in test — memorization, not forecasting. Whole events stay on
one side of every split.
**Pitfall:** define events from *data* (official action stage, else a quantile), not
from memory of famous floods — the detector found Memorial Day *and* the October 2015
flood without being told about either.

## Baselines first, always — 2026-11-28
**What:** persistence (tomorrow = today) and linear extrapolation, wired through the
exact harness ML models will use (same data, same events, same MLflow experiment).
**Why here:** every later claim ("the GNN adds 18 minutes of lead time") is only
meaningful relative to these numbers, logged before any model existed.
**Pitfall:** a baseline that doesn't share the evaluation path with the models can't
be compared to them — "model_fn(df, horizon) -> predictions" is the contract.

## NLDI: upstream basins as an API — 2026-11-28
**What:** the USGS Network Linked Data Index serves the NHDPlus river network as REST:
`/linked-data/nwissite/USGS-<site>/basin` returns the full upstream drainage polygon
for a gauge; other endpoints walk the network up/downstream.
**Why here:** rainfall only matters where it drains to the gauge. NLDI gave us all 15
basin polygons in seconds — no NHDPlus GeoPackage downloads, no GIS tracing. Sanity
check: Wimberley's polygon rasterized to 857 cells ≈ 351 mi² vs the official 355 mi².
**Pitfall:** a basin is bigger than you think — ours overflowed the hand-drawn AOI bbox
on *both* sides, which would have silently under-counted rain. Derive boxes from data,
never eyeball them.

## Spark window rangeBetween on epoch seconds — 2026-11-28
**What:** `Window.orderBy(unix_timestamp).rangeBetween(-3*3600+1, 0)` makes a rolling
window over a *value range* (last 3 hours), unlike `rowsBetween`, which counts rows.
**Why here:** our hourly rain series stores only wet hours. Range windows sum whatever
rows fall in the time span — absent rows contribute exactly the 0 they represent, so we
get correct 3h/24h/30d accumulations without densifying millions of dry rows.
**Pitfall:** `rowsBetween(-3, 0)` on a sparse series silently spans *months* of sparse
rows. If the row grid isn't guaranteed dense, range windows are the only honest option.

## applyInPandas: per-group escape hatch — 2026-11-28
**What:** `df.groupBy("site").applyInPandas(fn, schema)` hands each group to a plain
pandas function and stitches the results back into a distributed DataFrame.
**Why here:** time-series resampling (bucket means, capped forward-fill) is one pandas
line but painful in pure Spark SQL. Per-site groups are small, so each fits comfortably
in a worker's memory — the sweet spot for this API.
**Pitfall:** one group must fit in memory on one executor (fine for gauges; never do
this keyed on something huge), and the declared output schema is a hard contract —
pandas dtype drift (e.g. object columns) fails at runtime, not at plan time.

## Watermarks make ingestion idempotent — 2026-11-27
**What:** each (source, key) stores the timestamp of the last data it fully processed
(`ingest_watermarks` table). A run asks "what's newer than my watermark?", processes
only that, then advances the mark.
**Why here:** CronJobs get killed, overlap, and rerun. With watermarks + deterministic
output paths (same input → same parquet path), any run can die anywhere and the next
one heals it. This is the whole trick behind "exactly-once-ish" ingestion without a
fancy framework.
**Pitfall:** advance the watermark only past *complete* units (our gauge backfill never
marks the current, still-growing year), or you'll permanently skip data.

## Raw zone layout is an API — 2026-11-27
**What:** `raw` bucket paths follow `source/dataset/partition=value/file.parquet`
(e.g. `usgs/iv/site=08171000/year=2015/data.parquet`). Hive-style `key=value` partitions.
**Why here:** Spark (M3) discovers these partitions automatically and prunes them —
"May 2015 for one site" reads one file, not the lake. Choosing partitions = choosing
your future query patterns: ours are per-site time ranges and per-month rain.
**Pitfall:** tiny-file explosion. 2-min MRMS gets one file per timestep (fine, bounded),
but gauges get one file per site-YEAR, not per reading. If a partition scheme produces
millions of KB-sized files, object storage throughput dies.

## GRIB2 vs cloud-optimized Zarr — 2026-11-27
**What:** GRIB2 = compressed per-timestep weather-grid files; you must download a whole
file to read one pixel. Zarr/Icechunk = the same array chunked in object storage; a
reader fetches only the chunks covering its slice (our AOI = ~0.03% of CONUS).
**Why here:** real-time MRMS only exists as GRIB2 (we download, crop, discard), while
backfilling 12 years went through dynamical.org's Icechunk Zarr — May 2015 for the AOI
took ~10 seconds instead of downloading ~720 CONUS files.
**Pitfall:** GRIB2 uses 0–360 longitudes and descending latitudes; Zarr datasets often
use -180..180 and either latitude order. Never assume — read the coordinates.

## Units are part of the schema — 2026-11-27
**What:** the dynamical MRMS variable is `kg m-2 s-1` (mm/s averaged over the hour),
not mm. Our first backfill looked absurd (wettest hour "0.0 mm") until we read the
attrs: ×3600 turned it into a perfectly sensible 57 mm/h storm.
**Why here:** every raw-zone dataset now documents its units in `rawzone.py`, and the
sanity check that caught this (does the Memorial-Day flood look like a flood?) is the
template: always validate ingested data against a known real-world event.
**Pitfall:** unit bugs don't crash; they train models on garbage. Cheap invariant
checks against known events beat perfect-looking pipelines.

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
