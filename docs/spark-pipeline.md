# Feature pipeline (M3): raw zone → curated Delta tables

Run: `floodalley features basins` (one-time prep), then `floodalley features build`
(all steps) or `--step gauge|rain|training`. Local Spark (`local[*]`); the same job
code runs on Databricks later (session comes from the workspace there).

## Tables

| Table (curated bucket) | Grain | Partitioning | Source |
|---|---|---|---|
| `static/cell_membership.parquet` | (site, MRMS cell) | none (one small file) | NLDI basins rasterized to the 0.01° grid |
| `gauge_15min` | (site, 15-min ts) | `site, year` | raw `usgs/iv` |
| `basin_rain_hourly` | (site, hour) | `site` | raw `mrms/qpe01h_hist` × membership |
| `training` | (site, 15-min ts) | `site, year` | both tables above |

## Design decisions

**Partitioning = future query shape.** Everything downstream (event library, training
splits, replay) asks for "one site, one time range", so `site` is always the first
partition key, `year` keeps partitions bounded (~35k rows each — comfortably over the
tiny-file threshold, well under skew territory). `basin_rain_hourly` skips `year`:
~100k rows/site total doesn't justify 12 more directories per site.

**Sparse rain with implied zeros.** Raw MRMS keeps only wet cells, so a basin's mean is
`sum(wet cells) / n_cells_total` (membership carries `n_cells`), and hours with no row
are dry. Spark window `rangeBetween` sums over *epoch-second ranges*, so rolling 3h/6h/
24h/3d/7d/30d accumulations are correct on the sparse series without densifying —
missing rows contribute exactly 0.

**Gauge resampling** (`applyInPandas` per site): 15-min bucket **mean** absorbs 5-min
sites and odd offsets; duplicate sensors are reduced by **median** per timestamp first;
forward-fill is capped at 4 steps (1 h) so real outages stay as gaps and later drop out
of training rows instead of fabricating flat lines.

**Leakage rules.**
- A 15-min row at time *t* joins the hourly rain record at `floor_hour(t)`, whose
  accumulation window ended at or before *t*. Rolling windows use `rangeBetween(…, 0]`
  — nothing to the right of *t*.
- Targets are `lead(stage)` — strictly future.
- Known **train/serve skew**: the archive QPE is effectively available instantly, but
  the real-time Pass1 product lags ~1 h. The online feature builder (M6) must use the
  same "last *published* hour" rule, and we should measure how much skill that costs.
- Event-based train/test splitting is **not** done here — the training table is the
  full history; M4's evaluation harness owns splits so every model sees identical folds.

**Rerun semantics: full overwrite.** Each step rewrites its output completely
(`mode("overwrite")`). At Phase A scale every step is seconds-to-minutes; incremental
MERGE logic would be premature complexity. Revisit at Phase C.

**Gotcha log.** Raw files store a `site` column *and* live under `site=…/` directories;
plain `spark.read.parquet(root)` dies on the duplicate between data and inferred
partition schema. We read raw data with `recursiveFileLookup=true` (disables partition
inference, uses the columns in the files). Curated Delta tables don't have this problem
— Delta owns its own schema.
