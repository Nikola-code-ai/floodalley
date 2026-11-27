"""Idempotently create the local object-store buckets, waiting for MinIO to come up.

Runs as the mlflow container's entrypoint step (it already ships boto3), replacing the
former minio/mc init container — MinIO withdrew its public Docker images in Sep 2026,
and the Chainguard replacement image carries no mc client.
"""

import os
import sys
import time

import boto3
import botocore

BUCKETS = ("raw", "curated", "mlflow")

s3 = boto3.client(
    "s3",
    endpoint_url=os.environ["MLFLOW_S3_ENDPOINT_URL"],
    aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
)

for _attempt in range(60):
    try:
        existing = {b["Name"] for b in s3.list_buckets()["Buckets"]}
        for name in BUCKETS:
            if name not in existing:
                s3.create_bucket(Bucket=name)
                print(f"created bucket: {name}", flush=True)
        print(f"buckets ready: {', '.join(BUCKETS)}", flush=True)
        sys.exit(0)
    except (botocore.exceptions.EndpointConnectionError, botocore.exceptions.ClientError) as e:
        print(f"waiting for object store ({e.__class__.__name__})...", flush=True)
        time.sleep(2)

print("object store never became ready", file=sys.stderr)
sys.exit(1)
