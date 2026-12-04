"""Feature pipeline: raw zone -> curated Delta tables.

Three steps, each independently rerunnable (full overwrite of its output — the inputs
are small enough that incremental complexity isn't worth it yet):

  gauge     raw usgs/iv            -> curated gauge_15min      (site, ts | stage, discharge)
  rain      raw mrms/qpe01h_hist   -> curated basin_rain_hourly (site, ts | rain_mm, max_cell_mm)
  training  both curated tables    -> curated training          (features + multi-horizon targets)

Partitioning strategy and leakage rules: docs/spark-pipeline.md.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

from pyspark.sql import Column, DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T
from pyspark.sql.window import Window

from floodalley.common.config import AoiConfig, Settings
from floodalley.features.basins import MEMBERSHIP_PATH
from floodalley.features.gauge_grid import resample_site

log = logging.getLogger(__name__)

HOUR = 3600  # window ranges are in epoch seconds
RAIN_WINDOWS_H = (3, 6, 24)
ANTECEDENT_D = (3, 7, 30)
STAGE_LAG_STEPS = (1, 2, 4, 8, 12, 24)  # x15 min
TARGET_STEPS = (1, 2, 4, 8, 12)  # +15/30/60/120/180 min

GAUGE_15MIN_SCHEMA = T.StructType(
    [
        T.StructField("site", T.StringType()),
        T.StructField("ts", T.TimestampType()),
        T.StructField("stage_ft", T.DoubleType()),
        T.StructField("discharge_cfs", T.DoubleType()),
    ]
)


def _curated(settings: Settings, name: str) -> str:
    return f"s3a://{settings.curated_bucket}/{name}"


def _raw(settings: Settings, name: str) -> str:
    return f"s3a://{settings.raw_bucket}/{name}"


def build_gauge_15min(spark: SparkSession, settings: Settings) -> DataFrame:
    raw = (
        spark.read.option("recursiveFileLookup", "true")
        .parquet(_raw(settings, "usgs/iv"))
        .where(F.col("parameter_code").isin("00065", "00060"))
        .where(F.col("value").isNotNull())
        # multiple sensors per site/param (e.g. two stage encoders): median per timestamp
        .groupBy("site", "parameter_code", "ts")
        .agg(F.median("value").alias("value"))
    )
    # group by site AND year: a whole-site group is up to 40 years of 5-min readings in
    # ONE pandas frame (~GBs for the long-record gauges) and OOM-killed the build on a
    # 4 GB budget. The only cost: the 1 h forward-fill can't bridge a New Year gap.
    grid = (
        raw.withColumn("y", F.year("ts"))
        .groupBy("site", "y")
        .applyInPandas(resample_site, schema=GAUGE_15MIN_SCHEMA)
    )
    out = _curated(settings, "gauge_15min")
    (
        grid.withColumn("year", F.year("ts"))
        .repartition("site")
        .write.format("delta")
        .mode("overwrite")
        .partitionBy("site", "year")
        .save(out)
    )
    df = spark.read.format("delta").load(out)
    log.info("gauge_15min: %d rows -> %s", df.count(), out)
    return df


def build_basin_rain_hourly(spark: SparkSession, settings: Settings) -> DataFrame:
    membership = spark.read.parquet(f"s3a://{settings.curated_bucket}/{MEMBERSHIP_PATH}")
    rain = (
        spark.read.option("recursiveFileLookup", "true")
        .parquet(_raw(settings, "mrms/qpe01h_hist"))
        .withColumn("lat_key", F.round(F.col("latitude") * 1000).cast("int"))
        .withColumn("lon_key", F.round(F.col("longitude") * 1000).cast("int"))
    )
    # wet cells only in storage -> basin mean = sum(wet) / total cells in basin
    joined = rain.join(membership, ["lat_key", "lon_key"])
    hourly = joined.groupBy("site", "ts", "n_cells").agg(
        F.sum("value").alias("wet_sum"),
        F.max("value").alias("max_cell_mm"),
    )
    result = hourly.select(
        "site",
        "ts",
        (F.col("wet_sum") / F.col("n_cells")).alias("rain_mm"),
        "max_cell_mm",
    )
    out = _curated(settings, "basin_rain_hourly")
    (
        result.repartition("site")
        .write.format("delta")
        .mode("overwrite")
        .partitionBy("site")
        .save(out)
    )
    df = spark.read.format("delta").load(out)
    log.info("basin_rain_hourly: %d rows -> %s", df.count(), out)
    return df


def build_training(spark: SparkSession, settings: Settings) -> DataFrame:
    gauge = spark.read.format("delta").load(_curated(settings, "gauge_15min"))
    rain = spark.read.format("delta").load(_curated(settings, "basin_rain_hourly"))

    # --- densify: basin_rain_hourly only has WET hours. Windows over the sparse series
    # were right, but the join below then found no row for a dry hour and zero-filled
    # every window — so rain_3h..rain_30d read 0 the moment rain stopped, exactly when
    # rivers rise. A dense hourly calendar (dry hour = explicit 0) fixes both. ---
    span = rain.agg(F.min("ts").alias("t0"), F.max("ts").alias("t1"))
    calendar = span.select(F.explode(F.sequence("t0", "t1", F.expr("INTERVAL 1 HOUR"))).alias("ts"))
    sites = rain.select("site").distinct()
    rain = (
        sites.crossJoin(calendar)
        .join(rain, ["site", "ts"], "left")
        .fillna(0.0, subset=["rain_mm", "max_cell_mm"])
    )

    # --- rolling rain features on the dense hourly series ---
    sec = F.unix_timestamp("ts")
    w_site = Window.partitionBy("site").orderBy(sec)
    rain_feat = rain
    for h in RAIN_WINDOWS_H:
        rain_feat = rain_feat.withColumn(
            f"rain_{h}h_mm", F.sum("rain_mm").over(w_site.rangeBetween(-(h * HOUR) + 1, 0))
        )
    for d in ANTECEDENT_D:
        rain_feat = rain_feat.withColumn(
            f"rain_{d}d_mm", F.sum("rain_mm").over(w_site.rangeBetween(-(d * 24 * HOUR) + 1, 0))
        )
    rain_feat = rain_feat.withColumnRenamed("rain_mm", "rain_1h_mm").withColumn(
        "hour_ts", F.col("ts")
    )

    # --- join rain to the 15-min grid: a row at time t sees the last hourly obs <= t ---
    g = gauge.withColumn("hour_ts", F.date_trunc("hour", "ts"))
    feat = g.join(rain_feat.drop("ts"), ["site", "hour_ts"], "left")
    rain_cols = (
        ["rain_1h_mm", "max_cell_mm"]
        + [f"rain_{h}h_mm" for h in RAIN_WINDOWS_H]
        + [f"rain_{d}d_mm" for d in ANTECEDENT_D]
    )
    feat = feat.fillna(0.0, subset=rain_cols)  # only outside the radar archive span

    # --- stage history features and multi-horizon targets ---
    # The grid has holes (outages are dropped, not filled), so lag/lead by k rows is
    # only k*15 min when the timestamps say so — otherwise a target could be a stage
    # read days after an outage. Off-grid offsets become null.
    w_rows = Window.partitionBy("site").orderBy("ts")
    t = F.unix_timestamp("ts")

    def _shifted(k: int) -> Column:
        other = F.lag("ts", k) if k > 0 else F.lead("ts", -k)
        value = F.lag("stage_ft", k) if k > 0 else F.lead("stage_ft", -k)
        on_grid = F.abs(t - F.unix_timestamp(other.over(w_rows))) == abs(k) * 900
        return F.when(on_grid, value.over(w_rows))

    for k in STAGE_LAG_STEPS:
        feat = feat.withColumn(f"stage_lag{k * 15}m", _shifted(k))
    feat = feat.withColumn(
        "stage_rise_1h_ft", F.col("stage_ft") - F.col("stage_lag60m")
    ).withColumn("sin_doy", F.sin(F.dayofyear("ts") * (2 * 3.141592653589793 / 365.25)))
    for k in TARGET_STEPS:
        feat = feat.withColumn(f"target_stage_{k * 15}m", _shifted(-k))

    # rows must have a current stage and at least the 3h-lag history, and must not
    # predate the radar archive — zero-filled rain there would mean "no data", not "dry"
    feat = feat.where(F.col("stage_ft").isNotNull() & F.col("stage_lag180m").isNotNull())
    feat = feat.where(F.col("ts") >= F.lit("2014-11-01"))

    out = _curated(settings, "training")
    (
        feat.drop("hour_ts")
        .withColumn("year", F.year("ts"))
        .repartition("site")
        .write.format("delta")
        .mode("overwrite")
        .partitionBy("site", "year")
        .save(out)
    )
    df = spark.read.format("delta").load(out)
    log.info("training: %d rows -> %s", df.count(), out)
    return df


STEPS = {
    "gauge": build_gauge_15min,
    "rain": build_basin_rain_hourly,
    "training": build_training,
}


def run(settings: Settings, aoi: AoiConfig, steps: Iterator[str] | list[str]) -> None:
    from floodalley.spark_jobs.session import get_spark

    spark = get_spark(settings, app_name="floodalley-features")
    try:
        for step in steps:
            STEPS[step](spark, settings)
    finally:
        spark.stop()
