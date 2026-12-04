"""Online feature path: live USGS + MRMS -> the same columns as the curated training
table -> model inputs in Postgres (`online_features`), refreshed by a CronJob.

    floodalley online refresh   (CronJob, every 10 min)
      1. recent gauge readings (last 30 h, USGS continuous)  -> gauge_obs
      2. new hourly MRMS QPE files in the raw zone           -> basin_rain_online
      3. rebuild per-site frames with the SHARED feature code
         (features.gauge_grid + models.features)             -> online_features

The API then only reads one small row per gauge and runs ONNX — inference stays in
the API pod (what the HPA scales), feature assembly stays in a batch job.

Rain coverage: the hourly realtime ingest writes a file only for hours with wet cells,
so a missing hour reads as dry. Windows reaching back before realtime ingestion began
fall back to the hourly archive (mrms/qpe01h_hist); `rain_hours_covered` records how
much of the 30-day window was actually observed, and the API flags short coverage.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import s3fs

from floodalley.common import db
from floodalley.common.config import AoiConfig, Settings
from floodalley.features.basins import MEMBERSHIP_PATH
from floodalley.features.gauge_grid import resample_site, stage_lags
from floodalley.ingest import rawzone
from floodalley.ingest.usgs import PARAMS, UsgsClient, keep_reference
from floodalley.models import features as F

log = logging.getLogger(__name__)

OBS_LOOKBACK = timedelta(hours=30)  # 24 h panel chart + 6 h of lags
OBS_RETENTION = timedelta(days=8)
RAIN_LOOKBACK_H = 30 * 24 + 6  # 30-day antecedent window (+ slack)
LAG_STEPS = (1, 2, 4, 8, 12, 24)
RAIN_WINDOWS_H = {"rain_3h_mm": 3, "rain_6h_mm": 6, "rain_24h_mm": 24, "rain_3d_mm": 72,
                  "rain_7d_mm": 168, "rain_30d_mm": 720}  # fmt: skip

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS gauge_obs (
        site            text NOT NULL,
        parameter_code  text NOT NULL,
        ts              timestamptz NOT NULL,
        value           double precision,
        PRIMARY KEY (site, parameter_code, ts)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS basin_rain_online (
        site         text NOT NULL,
        ts           timestamptz NOT NULL,   -- QPE hour end (covers ts-1h .. ts)
        rain_mm      double precision NOT NULL,
        max_cell_mm  double precision NOT NULL,
        source       text NOT NULL,          -- realtime | archive
        PRIMARY KEY (site, ts)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS online_features (
        site                text PRIMARY KEY,
        ts                  timestamptz NOT NULL,  -- data time of the newest grid row
        stage_ft            double precision,
        rise_1h_ft          double precision,
        inputs              jsonb NOT NULL,        -- {"ctx": [...], "seq": [[...]]}
        rain                jsonb NOT NULL,        -- the rain windows, mm (for explanations)
        rain_hours_covered  integer NOT NULL,
        computed_at         timestamptz NOT NULL DEFAULT now()
    )
    """,
]


def ensure_schema(conn: Any) -> None:
    for stmt in SCHEMA:
        conn.execute(stmt)


# ------------------------------------------------------------------ 1. observations


def refresh_observations(settings: Settings, aoi: AoiConfig, conn: Any) -> int:
    client = UsgsClient(settings)
    end = datetime.now(tz=UTC)
    n = 0
    try:
        for g in aoi.gauges:
            for code in PARAMS:
                for raw_page in client.iter_continuous(g.site, code, end - OBS_LOOKBACK, end):
                    page = keep_reference(client, raw_page)
                    rows = [
                        (g.site, code, datetime.fromisoformat(p["time"]), p.get("value"))
                        for p in page
                    ]
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO gauge_obs (site, parameter_code, ts, value)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (site, parameter_code, ts)
                            DO UPDATE SET value = EXCLUDED.value
                            """,
                            [(s, c, t, float(v) if v is not None else None) for s, c, t, v in rows],
                        )
                    n += len(rows)
        conn.execute("DELETE FROM gauge_obs WHERE ts < %s", (end - OBS_RETENTION,))
    finally:
        client.close()
    return n


# ------------------------------------------------------------------ 2. basin rain


def _membership(settings: Settings) -> pd.DataFrame:
    return pd.read_parquet(
        f"s3://{settings.curated_bucket}/{MEMBERSHIP_PATH}",
        storage_options=rawzone.storage_options(settings),
    )


def basin_means(cells: pd.DataFrame, membership: pd.DataFrame) -> pd.DataFrame:
    """Wet cells (ts, latitude, longitude, value mm) -> per site/hour basin mean + max.
    Dry cells are implied, so mean = sum(wet) / all cells in the basin (as in Spark)."""
    c = cells.assign(
        lat_key=(cells.latitude * 1000).round().astype(int),
        lon_key=(cells.longitude * 1000).round().astype(int),
    )
    j = c.merge(membership, on=["lat_key", "lon_key"])
    agg = j.groupby(["site", "ts", "n_cells"]).agg(wet=("value", "sum"), mx=("value", "max"))
    agg = agg.reset_index()
    return pd.DataFrame(
        {
            "site": agg.site,
            "ts": agg.ts,
            "rain_mm": agg.wet / agg.n_cells,
            "max_cell_mm": agg.mx,
        }
    )


def refresh_basin_rain(settings: Settings, aoi: AoiConfig, conn: Any) -> int:
    """Process every hour in the lookback window not yet in basin_rain_online. Each
    processed hour gets a row for EVERY site (zeros included) so 'processed and dry'
    is distinguishable from 'never processed'."""
    now = datetime.now(tz=UTC).replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(hours=RAIN_LOOKBACK_H)
    have = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT ts FROM basin_rain_online WHERE ts >= %s", (start,)
        ).fetchall()
    }
    membership = _membership(settings)
    sites = sorted(membership.site.unique())
    fs = s3fs.S3FileSystem(**rawzone.storage_options(settings))
    realtime: dict[datetime, str] = {}
    for day in pd.date_range(start.date(), now.date(), freq="D"):
        for path in fs.glob(f"{settings.raw_bucket}/mrms/qpe01h/date={day:%Y%m%d}/*.parquet"):
            hour = int(path.rsplit("/", 1)[-1].removesuffix(".parquet"))
            realtime[datetime(day.year, day.month, day.day, hour, tzinfo=UTC)] = path

    # Realtime coverage start: hours before it come from the archive; hours after it
    # without a file were dry (the ingest writes files only for wet hours). The start is
    # persisted on first run — "no file" only means "dry" once we know ingestion was on.
    marker = db.get_watermark(conn, "online", "rain_realtime_start")
    if marker is None:
        marker = min([*realtime, now])
        db.set_watermark(conn, "online", "rain_realtime_start", marker)
    rt_start = min([*realtime, marker])
    todo = [t.to_pydatetime() for t in pd.date_range(start, now, freq="h")]
    todo = [t for t in todo if t not in have]
    archive_months = sorted({(t.year, t.month) for t in todo if t < rt_start})
    archive: list[pd.DataFrame] = []
    loaded: set[tuple[int, int]] = set()  # archive months we hold: a missing hour = dry
    for y, m in archive_months:
        try:
            df = rawzone.read_parquet(f"mrms/qpe01h_hist/year={y}/month={m:02d}.parquet", settings)
        except FileNotFoundError:
            continue
        archive.append(df)
        loaded.add((y, m))
    arch = pd.concat(archive) if archive else pd.DataFrame(columns=["ts"])
    arch["ts"] = pd.to_datetime(arch.ts, utc=True)

    rows: list[tuple[str, datetime, float, float, str]] = []
    for t in todo:
        if t in realtime:
            opts = rawzone.storage_options(settings)
            cells, source = pd.read_parquet(f"s3://{realtime[t]}", storage_options=opts), "realtime"
        elif t >= rt_start:
            cells, source = (
                pd.DataFrame(columns=["ts", "latitude", "longitude", "value"]),
                "realtime",
            )
        elif (t.year, t.month) in loaded:  # archive stores wet cells only, like realtime
            cells = arch[arch.ts == pd.Timestamp(t)]
            source = "archive"
        else:
            continue  # neither source covers this hour: leave it unprocessed
        cells = cells.assign(ts=t)
        means = basin_means(cells, membership).set_index("site") if not cells.empty else None
        for s in sites:
            if means is not None and s in means.index:
                rows.append(
                    (
                        s,
                        t,
                        float(means.loc[s, "rain_mm"]),
                        float(means.loc[s, "max_cell_mm"]),
                        source,
                    )
                )
            else:
                rows.append((s, t, 0.0, 0.0, source))
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO basin_rain_online (site, ts, rain_mm, max_cell_mm, source)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (site, ts) DO UPDATE SET rain_mm = EXCLUDED.rain_mm,
                max_cell_mm = EXCLUDED.max_cell_mm, source = EXCLUDED.source
            """,
            rows,
        )
    conn.execute("DELETE FROM basin_rain_online WHERE ts < %s", (start - timedelta(days=2),))
    return len(rows)


# ------------------------------------------------------------------ 3. features


def rain_windows(hourly: pd.DataFrame, end: datetime) -> pd.DataFrame:
    """Sparse hourly (ts, rain_mm, max_cell_mm) -> DENSE hourly with trailing windows.
    Window of h hours at hour H = sum over the h stamps (H-h, H] — same as Spark."""
    idx = pd.date_range(end - timedelta(hours=RAIN_LOOKBACK_H), end, freq="h", tz=UTC)
    h = hourly.set_index("ts").reindex(idx)
    covered = h["rain_mm"].notna()
    h = h.fillna(0.0)
    out = pd.DataFrame(index=idx)
    out["rain_1h_mm"] = h["rain_mm"]
    out["max_cell_mm"] = h["max_cell_mm"]
    for col, n in RAIN_WINDOWS_H.items():
        out[col] = h["rain_mm"].rolling(n, min_periods=1).sum()
    out["covered_hours_30d"] = covered.rolling(720, min_periods=1).sum()
    out.index.name = "hour_ts"
    return out.reset_index()


def site_frame(obs: pd.DataFrame, rain_hourly: pd.DataFrame, now: datetime) -> pd.DataFrame:
    """Live equivalent of one site's rows in the curated training table."""
    grid = resample_site(obs)
    grid = stage_lags(grid, LAG_STEPS)
    windows = rain_windows(rain_hourly, now.replace(minute=0, second=0, microsecond=0))
    grid["hour_ts"] = grid["ts"].dt.floor("h")
    f = grid.merge(windows, on="hour_ts", how="left")
    rain_cols = [*F.RAIN_COLS, "covered_hours_30d"]
    f[rain_cols] = f[rain_cols].fillna(0.0)
    return f.drop(columns=["hour_ts"])


def load_model_stats(settings: Settings) -> dict[str, F.SiteStats]:
    meta = json.loads((settings.model_dir / "model_meta.json").read_text())
    return {s: F.SiteStats(**d) for s, d in meta["site_stats"].items()}


def build_features(settings: Settings, aoi: AoiConfig, conn: Any) -> int:
    now = datetime.now(tz=UTC)
    stats = load_model_stats(settings)
    obs = pd.DataFrame(
        conn.execute(
            "SELECT site, parameter_code, ts, value FROM gauge_obs WHERE ts >= %s "
            "AND value IS NOT NULL",
            (now - OBS_LOOKBACK,),
        ).fetchall(),
        columns=["site", "parameter_code", "ts", "value"],
    )
    rain = pd.DataFrame(
        conn.execute(
            "SELECT site, ts, rain_mm, max_cell_mm FROM basin_rain_online WHERE ts >= %s",
            (now - timedelta(hours=RAIN_LOOKBACK_H + 1),),
        ).fetchall(),
        columns=["site", "ts", "rain_mm", "max_cell_mm"],
    )
    if obs.empty:
        log.warning("no recent gauge observations — nothing to build")
        return 0
    obs["ts"] = pd.to_datetime(obs.ts, utc=True)
    rain["ts"] = pd.to_datetime(rain.ts, utc=True)
    frames: dict[str, pd.DataFrame] = {}
    for site, o in obs.groupby("site"):
        r = rain[rain.site == site][["ts", "rain_mm", "max_cell_mm"]]
        f = site_frame(o, r, now)
        if f["stage_ft"].notna().any():
            frames[str(site)] = f[f["stage_ft"].notna()].reset_index(drop=True)
    engineered = F.engineer(frames, stats, aoi)
    n = 0
    for site, f in engineered.items():
        last = np.array([len(f) - 1])
        st = stats[site]
        seq = F.seq_tensor(f, last, st)[0]
        ctx = F.ctx_matrix(f.iloc[last])[0]
        row = f.iloc[-1]
        rain_now = {c: round(float(row[c]), 2) for c in F.RAIN_COLS}
        rise = row["stage_ft"] - row["stage_lag60m"] if pd.notna(row["stage_lag60m"]) else None
        conn.execute(
            """
            INSERT INTO online_features (site, ts, stage_ft, rise_1h_ft, inputs, rain,
                                         rain_hours_covered, computed_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (site) DO UPDATE SET ts = EXCLUDED.ts, stage_ft = EXCLUDED.stage_ft,
                rise_1h_ft = EXCLUDED.rise_1h_ft, inputs = EXCLUDED.inputs,
                rain = EXCLUDED.rain, rain_hours_covered = EXCLUDED.rain_hours_covered,
                computed_at = now()
            """,
            (
                site,
                row["ts"].to_pydatetime(),
                float(row["stage_ft"]),
                float(rise) if rise is not None else None,
                json.dumps({"ctx": ctx.round(5).tolist(), "seq": seq.round(5).tolist()}),
                json.dumps(rain_now),
                int(row["covered_hours_30d"]),
            ),
        )
        n += 1
    return n


def refresh(settings: Settings, aoi: AoiConfig) -> dict[str, int]:
    with db.connect(settings) as conn:
        db.ensure_schema(conn)
        ensure_schema(conn)
        obs = refresh_observations(settings, aoi, conn)
        rain = refresh_basin_rain(settings, aoi, conn)
        feats = build_features(settings, aoi, conn)
        db.set_watermark(conn, "online", "features", datetime.now(tz=UTC))
    return {"obs_rows": obs, "rain_rows": rain, "sites": feats}
