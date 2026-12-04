"""Historical replay bundles (the demo centerpiece).

`floodalley replay build` writes one compact JSON per event into web/public/replay/:
observed stage for every gauge on a 15-min clock, the ONNX model's forecast issued at
EVERY step (exactly what the live map would have shown then), and hourly radar frames.
The forecasts come from the served artifact (OnnxNowcaster), and both replay events sit
in the held-out test year 2015 — the model never trained on them.

Bundles are static files, committed to the repo, so a fresh clone can replay the
Memorial Day 2015 flood with only `make web` — no data backfill, no cluster.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from floodalley import DISCLAIMER
from floodalley.common.config import AoiConfig, Settings
from floodalley.ingest import rawzone
from floodalley.models import dataset
from floodalley.models import features as F
from floodalley.models.runtime import OnnxNowcaster, forecast_rows

log = logging.getLogger(__name__)

OUT_DIR = Path("web/public/replay")
RAIN_CELL_DEG = 0.04  # radar frames aggregated to ~4 km cells to keep bundles ~1 MB
RAIN_MIN_MM = 0.5

EVENTS: list[dict[str, str]] = [
    {
        "id": "memorial-day-2015",
        "title": "Memorial Day flood",
        "subtitle": "Blanco River, May 23-25, 2015",
        "start": "2015-05-23T12:00:00Z",
        "end": "2015-05-25T12:00:00Z",
        "focus_site": "08171000",
        "blurb": "Overnight storms over the upper Blanco basin sent the river at Wimberley "
        "from about 5 ft to a 40.2 ft crest within hours (USGS 15-min record).",
    },
    {
        "id": "halloween-2015",
        "title": "Halloween flood",
        "subtitle": "Blanco & San Marcos, Oct 30-31, 2015",
        "start": "2015-10-30T00:00:00Z",
        "end": "2015-10-31T18:00:00Z",
        "focus_site": "08171000",
        "blurb": "Five months after Memorial Day, heavy rain over the basins pushed the Blanco "
        "at Wimberley to a 26.5 ft crest (USGS 15-min record).",
    },
]


def _r(x: np.ndarray | pd.Series, nd: int = 2) -> list[float | None]:
    arr = np.asarray(x, dtype=float)
    return [None if np.isnan(v) else round(float(v), nd) for v in arr]


def _rain_frames(settings: Settings, start: pd.Timestamp, end: pd.Timestamp) -> dict[str, Any]:
    months = sorted({(t.year, t.month) for t in pd.date_range(start, end, freq="D")})
    parts = []
    for y, m in months:
        try:
            parts.append(
                rawzone.read_parquet(f"mrms/qpe01h_hist/year={y}/month={m:02d}.parquet", settings)
            )
        except FileNotFoundError:
            continue
    times = pd.date_range(start.ceil("h"), end, freq="h")
    frames: list[list[list[float]]] = [[] for _ in times]
    if parts:
        df = pd.concat(parts)
        df["ts"] = pd.to_datetime(df.ts, utc=True)
        df = df[(df.ts >= times[0]) & (df.ts <= times[-1])]
        df["lon"] = (df.longitude / RAIN_CELL_DEG).round() * RAIN_CELL_DEG
        df["lat"] = (df.latitude / RAIN_CELL_DEG).round() * RAIN_CELL_DEG
        agg = df.groupby(["ts", "lon", "lat"], as_index=False)["value"].mean()
        agg = agg[agg.value >= RAIN_MIN_MM]
        index = {t: i for i, t in enumerate(times)}
        for row in agg.itertuples():
            i = index.get(row.ts)
            if i is not None:
                frames[i].append([round(row.lon, 3), round(row.lat, 3), round(row.value, 1)])
    return {
        "times": [t.isoformat() for t in times],
        "cell_deg": RAIN_CELL_DEG,
        "units": "mm/h",
        "frames": frames,
    }


def build_event(
    settings: Settings, aoi: AoiConfig, model: OnnxNowcaster, ev: dict[str, str]
) -> dict[str, Any]:
    start, end = pd.Timestamp(ev["start"]), pd.Timestamp(ev["end"])
    clock = pd.date_range(start, end, freq="15min")
    years = sorted({start.year, end.year})
    per_site: dict[str, list[pd.DataFrame]] = {}
    for y in years:
        for site, f in dataset.load_year_frames(settings, y).items():
            per_site.setdefault(site, []).append(f)
    frames = F.engineer(
        {s: pd.concat(v, ignore_index=True) for s, v in per_site.items()}, model.stats, aoi
    )
    gauges = []
    for g in aoi.gauges:
        frame = frames.get(g.site)
        st = model.stats.get(g.site)
        if frame is None or st is None:
            continue
        rows = np.flatnonzero(((frame.ts >= start) & (frame.ts <= end)).to_numpy())
        if rows.size == 0:
            continue
        fc = forecast_rows(model, frame, rows, st)
        sub = frame.iloc[rows].set_index("ts")
        pos = sub.index.get_indexer(clock)  # -1 where the gauge has no reading
        have = pos >= 0

        def on_clock(values: np.ndarray, have: np.ndarray = have, pos: np.ndarray = pos) -> Any:
            out = np.full(len(clock), np.nan)
            out[have] = values[pos[have]]
            return out

        entry: dict[str, Any] = {
            "site": g.site,
            "name": g.name,
            "river": g.river,
            "lat": g.lat,
            "lon": g.lon,
            "threshold_ft": round(st.threshold_ft, 2),
            "threshold_label": "action stage" if g.action is not None else "high-water mark",
            "threshold_official": g.action is not None,
            "flood_ft": g.flood,
            "stage": _r(on_clock(sub["stage_ft"].to_numpy())),
            "rain_1h_mm": _r(on_clock(sub["rain_1h_mm"].to_numpy()), 1),
            "p10": [_r(on_clock(fc.stage_q[:, h, 0])) for h in range(len(F.HORIZON_STEPS))],
            "p50": [_r(on_clock(fc.stage_q[:, h, 1])) for h in range(len(F.HORIZON_STEPS))],
            "p90": [_r(on_clock(fc.stage_q[:, h, 2])) for h in range(len(F.HORIZON_STEPS))],
            "p_action": [_r(on_clock(fc.p_action[:, h]), 3) for h in range(len(F.HORIZON_STEPS))],
        }
        gauges.append(entry)
    return {
        **ev,
        "model_version": model.version,
        "disclaimer": DISCLAIMER,
        "step_minutes": 15,
        "horizons_min": [k * 15 for k in F.HORIZON_STEPS],
        "times": [t.isoformat() for t in clock],
        "gauges": gauges,
        "rain": _rain_frames(settings, start, end),
        "sources": "Stage: USGS 15-min record. Rain: NOAA MRMS hourly QPE via dynamical.org "
        "(CC BY 4.0). Forecasts: floodalley model replayed on held-out data.",
    }


def build_all(settings: Settings, aoi: AoiConfig, out_dir: Path = OUT_DIR) -> list[Path]:
    model = OnnxNowcaster(settings.model_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    index = []
    for ev in EVENTS:
        bundle = build_event(settings, aoi, model, ev)
        path = out_dir / f"{ev['id']}.json"
        path.write_text(json.dumps(bundle, separators=(",", ":")))
        written.append(path)
        index.append({k: ev[k] for k in ("id", "title", "subtitle", "start", "end", "blurb")})
        log.info("replay %s: %d gauges, %.0f KB", ev["id"], len(bundle["gauges"]),
                 path.stat().st_size / 1024)  # fmt: skip
    (out_dir / "index.json").write_text(json.dumps({"events": index}, indent=1))
    return written
