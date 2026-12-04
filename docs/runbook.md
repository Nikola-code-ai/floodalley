# Runbook (local)

How to run, check and fix the local system. Every failure mode listed here actually
happened during the build.

## Bring-up

| Goal | Command | Where to look |
|---|---|---|
| Backing services (Postgres/PostGIS, Redis, MinIO, MLflow) | `make dev` | MinIO console :9091, MLflow :5000 |
| Everything on Kubernetes (API + web + CronJobs + HPA) | `make k8s-up` | **http://localhost:8088** |
| Both, in order | `make demo` | |
| Dev loop without kind | `make api` + `make web` | http://localhost:5173 (proxies `/api` → :8010) |
| Replay only (fresh clone, no data) | `make web` | the app falls back to Replay when the API is down |

The replay bundles (`web/public/replay/*.json`) and the ONNX model
(`models/nowcast/`) are committed, so a fresh clone can replay the 2015 floods without
any backfill.

## Rebuilding data and models (heavy: run one at a time)

```
uv run floodalley backfill gauges        # USGS IV history -> raw zone (resumable)
uv run floodalley backfill mrms          # radar archive, monthly (resumable)
uv run floodalley features build         # Spark: gauge_15min, basin_rain_hourly, training
uv run floodalley eval events            # event library
make train                               # baselines -> LightGBM -> LSTM -> ONNX (+MLflow)
make replay                              # rebuild replay bundles from the new model
```

Laptop budget: wrap heavy jobs in a cgroup so the desktop can't freeze —
`systemd-run --user --scope -p MemoryMax=4G -p CPUQuota=200% <cmd>` (what `make train`
does). Spark defaults to `local[2]` + 2 GB driver; override with `SPARK_MASTER` /
`SPARK_DRIVER_MEMORY`.

## Health checks

- `kubectl -n floodalley get pods,cronjobs,jobs,hpa` — a **failed `freshness` job is an
  alert**: some source is stale. `uv run floodalley freshness` prints which one.
- `curl localhost:8088/healthz` → `model_version` must be non-null.
- Map shows "No recent data" for a gauge → `online-refresh` job logs; the USGS feed for
  that site may be down (it happens — the UI says so instead of guessing).

## Known failure modes

| Symptom | Cause | Fix |
|---|---|---|
| Laptop freezes during Spark build | too many cores/memory next to kind + other containers | cgroup cap (above); `local[2]` |
| Spark job OOM-killed in its cap | a giant `applyInPandas` group | groups are site-*year* now; keep them small |
| `S3 ... minimum free drive threshold` (HTTP 507) | disk ~99% full; MinIO refuses writes | free disk (`uv cache prune`, unused images) |
| Spark stalls with ~0 CPU after session start | MinIO (compose) is down | `make dev`; then re-run |
| `ModuleNotFoundError: floodalley` in Spark workers | workers used system python | fixed: `PYSPARK_PYTHON` = venv interpreter |
| CronJobs fail with `connection refused` to postgres | compose stack stopped (e.g. after reboot) | `make dev` (kind reaches compose via the host gateway) |
| A gauge's stage flips ±18 ft every 15 min | two USGS series on different datums | fixed: `reference_series` (earliest instantaneous series) |
| Live rain windows all zero | realtime MRMS writes wet hours only | `online_features.rain_hours_covered` shows real coverage; backfill the archive month |
| Blank page after asking the assistant | effect returned a Promise (smooth `scrollIntoView`) | fixed in `Assistant.tsx` |

## Assistant modes

`FLOODALLEY_ANTHROPIC_API_KEY` set (note the prefix — unprefixed names are ignored) →
Claude (`claude-haiku-4-5`, ADR-0007) runs the tool loop. Unset or failing → the
deterministic offline mode answers from the same tools and corpus. Guardrails apply to
both. `make assistant-eval` must stay 11/11.
