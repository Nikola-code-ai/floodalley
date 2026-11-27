# MLflow tracking server with Postgres backend + S3-compatible (MinIO) artifact store.
# Built from python-slim rather than the mlflow image so the psycopg2/boto3
# extras are baked in and the tag is under our control.
FROM python:3.12-slim

# psycopg v3: current SQLAlchemy resolves postgresql:// to it (not psycopg2)
RUN pip install --no-cache-dir "mlflow>=3,<4" "psycopg[binary]" boto3

COPY create_buckets.py /create_buckets.py

# ensure buckets exist (retries until MinIO is up), then run whatever command compose gives us
ENTRYPOINT ["/bin/sh", "-c", "python /create_buckets.py && exec \"$@\"", "--"]

EXPOSE 5000
