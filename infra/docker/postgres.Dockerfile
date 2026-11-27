# Postgres 16 with both extensions we need:
#  - PostGIS (gauge/basin geometry, online feature store)
#  - pgvector (assistant retrieval, ADR-0003)
# Keep the tag current: old tags (e.g. 16-3.4) sit on EOL Debian bases whose
# apt repos 404, so the pgvector install below breaks on them.
FROM postgis/postgis:17-3.6

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-17-pgvector \
    && rm -rf /var/lib/apt/lists/*
