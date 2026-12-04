# Learning notes

Short entries, added whenever a new concept enters the project: what it is, why we used
it here, one pitfall. Newest on top.

## Guardrails are code, not prompt text — 2026-12-04
**What:** the assistant's life-safety rules ("never say safe", flag stale data, always cite
and disclaim) are enforced by a post-processor that rewrites every answer, LLM or not.
**Why here:** a system prompt *asks* the model; a guardrail *guarantees*. The golden set
(`eval/assistant_golden.yaml`) runs in CI in a deterministic offline mode, so the
guarantees are tested on every push without an API key or network.
**Pitfall:** our first refusal sentence contained the word "safe" itself ("can't tell you
… is safe") — the guardrail tripped on its own output and duplicated it. Test the
guardrail's own strings against the guardrail.

## BM25 + Reciprocal Rank Fusion — 2026-12-04
**What:** BM25 scores documents by term overlap, weighting rare terms up and long documents
down. RRF merges ranked lists from several retrievers with `sum 1/(60 + rank)` — no score
calibration needed between, say, keyword and vector search.
**Why here:** the corpus is a few dozen chunks; an in-memory BM25 behind a `Retriever`
interface is honest engineering, and `HybridRetriever` is where a dense retriever
(pgvector locally, Azure AI Search later) plugs in without touching the agent.
**Pitfall:** retrieval ranks *passages*, not answers — quoting a passage's first sentence
missed "12 inches" twice; pick the sentence that overlaps the question.

## One series per gauge: datums and interleaved sensors — 2026-12-04
**What:** USGS can publish two instantaneous stage series for one gauge. At 08170950
(Fischer) a second series added Dec 2023 reads ~18.3 ft higher (different datum), and the
two report at alternating timestamps. Our "median per timestamp" merge couldn't help —
each timestamp had one value — so the 15-min grid flipped 3 ft ↔ 21 ft every step.
**Why here:** it poisoned 3 training years, the 2025 test year and the live feed, and it
showed up only as "persistence MAE is 0.3 ft overall but 0.06 ft inside floods" — a
metric that made no physical sense. Fix: follow the earliest-started instantaneous series
(`UsgsClient.reference_series`) in backfill, latest and online paths.
**Pitfall:** never merge sensor streams without their IDs. Store `time_series_id` in the
raw zone; a 2-line "jump out and straight back" detector found every affected site-year.

## Sparse time series + windows + joins = silent zeros — 2026-12-04
**What:** `basin_rain_hourly` stores wet hours only. Windows over it were right, but the
15-min join then found no row for a dry hour and `fillna(0)` zeroed *every* window —
`rain_3h` … `rain_30d` read 0 the moment rain stopped, exactly when rivers rise.
**Why here:** the fix is a dense hourly calendar (`sequence(t0, t1, interval 1 hour)`
crossJoined with sites) before windowing. 100% of dry hours now carry their antecedent
rain. The online path uses the same dense-window semantics (`online.rain_windows`).
**Pitfall:** "zero-implied" storage is great until something left-joins against it. Test
the hour *after* rain stops — that's the case that matters.

## Quantile (pinball) loss and exceedance probabilities — 2026-12-04
**What:** pinball loss `max(q·e, (q−1)·e)` trains an output to be the q-th quantile. One
head predicts P10/P50/P90 for 5 lead times; P(stage > threshold) comes from a split-normal
fit through the three quantiles (`models.features.exceedance_probability`).
**Why here:** flash floods are skewed — a forecast must say "probably 9 ft, possibly 14".
A band + probability is what lets the UI say "40% chance of reaching action stage".
**Pitfall:** separately-trained quantiles can cross (P90 < P50). Sort them before use,
and check calibration (reliability table, Brier) — a probability nobody calibrated is
just a number.

## The served artifact is the scored artifact — 2026-12-04
**What:** training exports the LSTM to ONNX, and the *ONNX file* — through ONNX Runtime,
the same code path the API uses — is what the harness scores and what replay bundles
are built with. Parity test at export: max |torch − onnx| ≈ 3e-8.
**Why here:** "the model we evaluated" and "the model users see" can drift apart through
export bugs, opset quirks or preprocessing differences. One artifact removes the gap.
**Pitfall:** the TorchScript exporter is deprecated; torch 2.15 uses the dynamo exporter,
which needs `onnxscript` and `dynamic_shapes` (not `dynamic_axes`) for a variable batch.

## Train/serve skew and one feature implementation — 2026-12-04
**What:** skew = features computed differently in training (Spark, batch) and serving
(Python, online). We share the code instead: `features.gauge_grid.resample_site` runs
inside Spark's `applyInPandas` AND in the online job; `models.features.engineer` builds
model inputs for training, evaluation, replay and serving alike.
**Why here:** an online feature store (Postgres `online_features`, refreshed by a
CronJob) keeps the API cheap — one row per gauge, then ONNX.
**Pitfall:** the feature code is shared but the *inputs* aren't: realtime MRMS writes only
wet hours, so "no file" means dry only after realtime ingestion verifiably started. We
persist that start time and expose `rain_hours_covered` instead of guessing.

## Memory caps: cgroups via systemd-run — 2026-12-04
**What:** `systemd-run --user --scope -p MemoryMax=4G -p CPUQuota=200% <cmd>` runs a
command in its own cgroup. Over the cap, the kernel OOM-kills *that job*, not the desktop.
**Why here:** a 6-thread Spark build froze the laptop (kind + Penpot + containers already
held 10 of 15 GB). Capped, the next attempt was cleanly killed — which exposed the real
bug: whole-site `applyInPandas` groups (40 years of 5-min data). Site-*year* groups fixed it.
**Pitfall:** page cache counts toward `MemoryCurrent` — a job sitting "at the cap" may be
fine. Also: MinIO refuses writes below its minimum free-disk threshold (HTTP 507) — at
1.3% free the build failed with "Storage backend has reached its minimum free drive".

## Parquet schema is per-file; Spark infers from one — 2026-11-29
**What:** the full-history rebuild died with `SchemaColumnConvertNotSupportedException:
column [value], physicalType: DOUBLE, logicalType: bigint`. 21 of 297 raw files (dry
1990s–2000s years at the two long-record sites) had `value` as int64: a year where
every reading is a whole number makes `pd.to_numeric` infer int64, and pyarrow writes
what pandas hands it. Spark infers the zone's schema from a sample file, then the
vectorized reader refuses to reconcile int64 vs double at read time.
**Why here:** our raw zone is append-only across *years of ingestion runs* — the
schema is a contract between files written months apart, so the writer must pin dtypes
(`.astype("float64")`), not trust inference on each batch's happened-to-be values.
**Pitfall:** the error only fires when a mixed pair lands in one scan, so it passes on
subsets (our 2-site era) and detonates later. `pq.read_schema` on every file footer is
a cheap full-zone audit — seconds for hundreds of files, no data read.
**What:** the gauge backfill went 90 min with no new watermark. Three reads told the
story without touching the process: `/proc/<pid>/status` (State: S), `/proc/<pid>/wchan`
(`hrtimer_nanosleep` = it's in `time.sleep()`), and a 20 s `ps -o cputime` delta of
zero (so a *long* sleep, not short page-pause sleeps). `ss -tnp` showed one idle
keep-alive to the USGS API — connected, waiting, not hung on a read.
**Why here:** our client trusts the 429 `Retry-After` header verbatim with no cap, so
a throttled bulk query can legally sleep the process for an hour per attempt. Alive +
asleep + idle socket = "waiting out a backoff", which is let-it-run, not restart.
**Pitfall:** restarting a process that is politely backing off turns one slow client
into a rude one — you re-trigger the rate limiter from zero and lose the position the
watermark hadn't saved yet. Diagnose sleep vs. deadlock first; cap `Retry-After`
(e.g. `min(wait, 900)`) so one header can't park a job for hours.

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
