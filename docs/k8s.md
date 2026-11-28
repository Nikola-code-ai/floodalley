# Kubernetes (M6): local kind cluster

One command: `make k8s-up` (idempotent — rerun after any code or manifest change).
Also: `make k8s-status`, `make k8s-down`. Requires the compose stack (`make dev`)
running — the cluster hosts the *app*; the data services stay in compose.

## Shape

- `infra/k8s/base/` — environment-agnostic: API Deployment + Service, five CronJobs
  (usgs */5, nws */2, mrms */5, nwps daily, freshness */15), and **selector-less
  Services** named `postgres`/`minio`/`mlflow`/`redis`.
- `infra/k8s/overlays/local/` — kind specifics: image `floodalley-app:dev` with
  `imagePullPolicy: Never` (side-loaded by `kind load`), a Secret generated from the
  project `.env`, and generated `Endpoints` that point the selector-less Services at
  the docker-compose ports published on the host (the kind network's **IPv4** gateway;
  the network is dual-stack and the IPv6 gateway must not be used — Endpoints have to
  match the Service's address family).
- An `azure` overlay (M9) will swap only the Endpoints/ExternalNames and image refs;
  workloads never change.

The API is reachable at http://localhost:8088 (NodePort 30080 mapped by
`infra/k8s/kind-config.yaml`; 8010 stays the bare-metal `make api`).

## Operations cheat sheet

```
kubectl -n floodalley get pods,cronjobs,jobs     # what's running
kubectl -n floodalley logs job/<name>            # why a job did what it did
kubectl -n floodalley create job --from=cronjob/ingest-usgs manual-usgs   # run now
```

**Alerting without an alerting stack:** the `freshness` CronJob exits non-zero when a
source is stale, so a failed Job in `kubectl get jobs` *is* the alert, and its log
names the stale source and its age. Observed working: with MinIO out of disk, MRMS
jobs failed and `freshness` reported exactly `mrms/* STALE` while `nws/alerts` stayed
OK on its 2-minute cadence — partial degradation, visible per pipeline.

## Config contract

All settings env vars use the `FLOODALLEY_` prefix (pydantic `env_prefix`) —
unprefixed names are silently ignored, in pods and in `.env` alike. The manifests'
explicit `env` entries override anything from the generated Secret (`env` beats
`envFrom` in Kubernetes).

## Image notes

`infra/docker/app.Dockerfile` → ~2.9 GB (the scientific stack ingestion needs).
Two hard-won rules: regenerate `uv.lock` after moving deps to extras (a stale lock
reinstalls them silently), and never run a second full `uv sync` in a later layer —
it re-links the entire venv and duplicates ~3 GB into the image (observed 7.6 GB).
