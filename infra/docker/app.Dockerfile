# Runtime image for the API and ingestion CronJobs.
# Deliberately excludes the spark extra (batch pipeline runs outside the cluster
# for now) and dev tools. ~1.2 GB mostly from the scientific stack (pandas/pyarrow/
# xarray/eccodes) that ingestion genuinely needs.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1

# layer-cache dependencies separately from source
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY README.md ./
COPY src ./src
COPY configs ./configs
# runtime assets: the ONNX nowcast model, the assistant corpus + golden set, and the
# built SPA (scripts/k8s-local.sh runs `npm run build` first) — one image, one origin
COPY models ./models
COPY corpus ./corpus
COPY eval ./eval
COPY web/dist ./web/dist
# install ONLY the project itself: a second full `uv sync` re-links the whole venv,
# which duplicates ~3 GB into this layer (observed: a 7.6 GB image)
RUN uv pip install --no-deps .

ENV PATH="/app/.venv/bin:$PATH" AOI_PATH=/app/configs/aoi.yaml

RUN useradd --uid 10001 --no-create-home app
USER 10001

ENTRYPOINT ["floodalley"]
CMD ["--help"]
