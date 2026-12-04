"""USGS Water Data OGC API client: latest readings sync + historical IV backfill.

Only the modern API (api.waterdata.usgs.gov/ogcapi/v1) — never legacy waterservices
(decommissioned Feb 2027). Politeness: contact User-Agent, optional API key, 429/5xx
backoff honoring Retry-After, and a small pause between backfill pages.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pandas as pd

from floodalley.common import db
from floodalley.common.config import AoiConfig, Settings
from floodalley.ingest import rawzone

log = logging.getLogger(__name__)

BASE = "https://api.waterdata.usgs.gov/ogcapi/v1"
PARAMS = ("00065", "00060")  # gage height (ft), discharge (cfs)
PAGE_LIMIT = 10_000
EARLIEST_IV_YEAR = 1985  # probe floor: IV telemetry predating this is vanishingly rare


class UsgsClient:
    def __init__(self, settings: Settings) -> None:
        headers = {"User-Agent": settings.user_agent, "Accept": "application/geo+json"}
        if settings.usgs_api_key:
            headers["X-Api-Key"] = settings.usgs_api_key
        self._http = httpx.Client(headers=headers, timeout=60.0, follow_redirects=True)
        self._series: dict[tuple[str, str], str | None] = {}

    def _get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(6):
            try:
                resp = self._http.get(url, params=params)
            except httpx.TransportError as e:  # timeouts, resets — transient, retry
                wait = float(2 ** (attempt + 1))
                log.warning("USGS %s -> %s, backing off %.0fs", url, type(e).__name__, wait)
                time.sleep(wait)
                continue
            if resp.status_code in (429, 502, 503, 504):
                # cap: a server is free to send Retry-After 3600; honoring it verbatim
                # parked one backfill for 90+ minutes per attempt
                wait = min(float(resp.headers.get("Retry-After", 2 ** (attempt + 1))), 900.0)
                log.warning("USGS %s -> %s, backing off %.0fs", url, resp.status_code, wait)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp.json()  # type: ignore[no-any-return]
        raise RuntimeError(f"USGS request kept failing after retries: {url}")

    def latest(self, site: str) -> list[dict[str, Any]]:
        """Most recent continuous readings for one site (all sensors, all parameters)."""
        data = self._get(
            f"{BASE}/collections/latest-continuous/items",
            {"f": "json", "monitoring_location_id": f"USGS-{site}"},
        )
        return [f["properties"] for f in data.get("features", [])]

    def iter_continuous(
        self, site: str, parameter_code: str, start: datetime, end: datetime
    ) -> Iterator[list[dict[str, Any]]]:
        """Page through IV records for one site/parameter/time window."""
        url: str | None = f"{BASE}/collections/continuous/items"
        params: dict[str, Any] | None = {
            "f": "json",
            "monitoring_location_id": f"USGS-{site}",
            "parameter_code": parameter_code,
            "datetime": f"{start.isoformat()}/{end.isoformat()}",
            "limit": PAGE_LIMIT,
        }
        while url:
            data = self._get(url, params)
            feats = data.get("features", [])
            if feats:
                yield [f["properties"] for f in feats]
            url = next(
                (link["href"] for link in data.get("links", []) if link.get("rel") == "next"),
                None,
            )
            params = None  # the next-link carries its own query string
            time.sleep(0.3)

    def reference_series(self, site: str, parameter_code: str) -> str | None:
        """The ONE instantaneous time series to follow for a site/parameter.

        Some gauges publish two stage series on different datums at once (verified:
        08170950 Fischer gained a second series in Dec 2023 reading ~18.3 ft higher, and
        the readings interleave). Blending them made the 15-min grid flip 3 ft <-> 21 ft.
        Rule: the earliest-started instantaneous series — continuous with the historical
        record, and the datum the NWS thresholds were set on. Cached per client.
        """
        key = (site, parameter_code)
        if key not in self._series:
            data = self._get(
                f"{BASE}/collections/time-series-metadata/items",
                {"f": "json", "monitoring_location_id": f"USGS-{site}",
                 "parameter_code": parameter_code},
            )  # fmt: skip
            inst = [
                f["properties"]
                for f in data.get("features", [])
                if f["properties"].get("computation_identifier") == "Instantaneous"
            ]
            inst.sort(key=lambda p: p.get("begin") or "9999")
            self._series[key] = str(inst[0]["id"]) if inst else None
        return self._series[key]

    def close(self) -> None:
        self._http.close()


def keep_reference(client: UsgsClient, props: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop readings from non-reference series (see UsgsClient.reference_series)."""
    out = []
    for p in props:
        site = str(p.get("monitoring_location_id", "")).replace("USGS-", "")
        ref = client.reference_series(site, str(p.get("parameter_code")))
        if ref is None or p.get("time_series_id") in (None, ref):
            out.append(p)
    return out


def _to_rows(
    props: list[dict[str, Any]],
) -> list[tuple[str, str, datetime, float | None, str | None]]:
    rows: list[tuple[str, str, datetime, float | None, str | None]] = []
    for p in props:
        value = p.get("value")
        rows.append(
            (
                str(p.get("monitoring_location_id", "")).replace("USGS-", ""),
                str(p.get("parameter_code")),
                datetime.fromisoformat(p["time"]),
                float(value) if value is not None else None,
                p.get("unit_of_measure"),
            )
        )
    return rows


def sync_latest(settings: Settings, aoi: AoiConfig) -> int:
    """Pull the newest reading per gauge into Postgres (the online path)."""
    client = UsgsClient(settings)
    n = 0
    try:
        with db.connect(settings) as conn:
            db.ensure_schema(conn)
            for gauge in aoi.gauges:
                props = [p for p in client.latest(gauge.site) if p.get("parameter_code") in PARAMS]
                props = keep_reference(client, props)
                rows = _to_rows(props)
                # two stage sensors at some sites -> keep the newest per parameter
                newest: dict[str, tuple[str, str, datetime, float | None, str | None]] = {}
                for r in rows:
                    if r[1] not in newest or r[2] > newest[r[1]][2]:
                        newest[r[1]] = r
                if newest:
                    db.upsert_gauge_latest(conn, list(newest.values()))
                    n += len(newest)
            db.set_watermark(conn, "usgs", "latest", datetime.now(tz=UTC))
    finally:
        client.close()
    log.info("usgs latest: upserted %d readings", n)
    return n


def backfill_site_year(client: UsgsClient, settings: Settings, site: str, year: int) -> int:
    """Fetch one site-year of IV data (both parameters) into the raw zone. Idempotent."""
    start = datetime(year, 1, 1, tzinfo=UTC)
    end = datetime(year + 1, 1, 1, tzinfo=UTC)
    frames: list[pd.DataFrame] = []
    for pc in PARAMS:
        for raw_page in client.iter_continuous(site, pc, start, end):
            page = keep_reference(client, raw_page)
            frames.append(
                pd.DataFrame(
                    [
                        {
                            "site": site,
                            "parameter_code": pc,
                            "ts": p["time"],
                            "value": p.get("value"),
                            "unit": p.get("unit_of_measure"),
                            "qualifiers": ",".join(p.get("qualifier") or []),
                            "time_series_id": p.get("time_series_id"),
                        }
                        for page_props in [page]
                        for p in page_props
                    ]
                )
            )
    if not frames:
        return 0
    df = pd.concat(frames, ignore_index=True)
    df["ts"] = pd.to_datetime(df["ts"], utc=True, format="ISO8601")
    # astype: to_numeric downcasts an all-integer year (pre-2007 whole-cfs telemetry)
    # to int64, and one int64 file breaks Spark's schema inference over the whole zone
    df["value"] = pd.to_numeric(df["value"], errors="coerce").astype("float64")
    df = df.sort_values("ts").drop_duplicates(["site", "parameter_code", "ts"])
    rawzone.write_parquet(df, f"usgs/iv/site={site}/year={year}/data.parquet", settings)
    return len(df)


def backfill(
    settings: Settings,
    aoi: AoiConfig,
    sites: list[str] | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
) -> dict[str, int]:
    """Resumable full-depth IV backfill. Watermark = last fully completed year per site."""
    this_year = datetime.now(tz=UTC).year
    end_year = end_year or this_year
    targets = sites or [g.site for g in aoi.gauges]
    client = UsgsClient(settings)
    totals: dict[str, int] = {}
    try:
        with db.connect(settings) as conn:
            db.ensure_schema(conn)
            for site in targets:
                wm = db.get_watermark(conn, "usgs-backfill", site)
                first = start_year or (wm.year + 1 if wm else EARLIEST_IV_YEAR)
                site_total = 0
                for year in range(first, end_year + 1):
                    n = backfill_site_year(client, settings, site, year)
                    site_total += n
                    log.info("backfill %s %d: %d rows", site, year, n)
                    # the current year is incomplete: never advance the watermark past it
                    if year < this_year:
                        db.set_watermark(
                            conn, "usgs-backfill", site, datetime(year, 12, 31, tzinfo=UTC)
                        )
                totals[site] = site_total
    finally:
        client.close()
    return totals
