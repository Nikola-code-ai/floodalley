"""SparkSession factory: local Delta + S3A-on-MinIO, same code Databricks will run.

On Databricks the session already exists and the storage config comes from the
workspace, so get_spark() is only used locally — jobs take the session as an argument.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pyspark
from delta import configure_spark_with_delta_pip
from pyspark.sql import SparkSession

from floodalley.common.config import Settings


def _hadoop_aws_coordinate() -> str:
    """Pick the hadoop-aws version matching pyspark's bundled hadoop client."""
    jars = Path(pyspark.__file__).parent / "jars"
    for jar in jars.glob("hadoop-client-api-*.jar"):
        m = re.match(r"hadoop-client-api-(.+)\.jar", jar.name)
        if m:
            return f"org.apache.hadoop:hadoop-aws:{m.group(1)}"
    raise RuntimeError("could not determine the bundled hadoop version from pyspark jars")


def get_spark(settings: Settings, app_name: str = "floodalley") -> SparkSession:
    # Python UDF workers must use this interpreter (the project venv), not whatever
    # `python3` is first on PATH — otherwise applyInPandas can't import floodalley
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    builder = (
        SparkSession.builder.appName(app_name)
        .master(os.environ.get("SPARK_MASTER", "local[2]"))
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config(
            "spark.sql.catalog.spark_catalog",
            "org.apache.spark.sql.delta.catalog.DeltaCatalog",
        )
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.hadoop.fs.s3a.endpoint", settings.s3_endpoint_url)
        .config("spark.hadoop.fs.s3a.access.key", settings.s3_access_key)
        .config("spark.hadoop.fs.s3a.secret.key", settings.s3_secret_key)
        .config("spark.hadoop.fs.s3a.path.style.access", "true")
        .config("spark.hadoop.fs.s3a.connection.ssl.enabled", "false")
        # local MinIO stalls under 16 concurrent readers and S3A's 60 s request timeout
        # killed the full-history build; classic stream + longer timeout + fewer
        # connections trade a little speed for a build that finishes
        .config("spark.hadoop.fs.s3a.input.stream.type", "classic")
        .config("spark.hadoop.fs.s3a.connection.request.timeout", "300s")
        .config("spark.hadoop.fs.s3a.connection.maximum", "16")
        .config("spark.hadoop.fs.s3a.attempts.maximum", "10")
        .config("spark.sql.shuffle.partitions", "8")  # laptop-sized; cluster overrides
        .config("spark.driver.memory", os.environ.get("SPARK_DRIVER_MEMORY", "2g"))
    )
    return configure_spark_with_delta_pip(
        builder, extra_packages=[_hadoop_aws_coordinate()]
    ).getOrCreate()
