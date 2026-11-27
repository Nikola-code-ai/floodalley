# Data sources — Phase 0 verification

All sample requests below were executed live on **2026-11-27** from this machine (except
where noted). Values shown are real responses from that day.

Conventions used by our ingestion code (M2):

- Every HTTP request sends `User-Agent: floodalley-student-project (nikolamarkovic.idea@gmail.com)`.
- Unit tests never call these APIs live; they use recorded responses (fixtures).
- NOAA/NWS data must not be presented as NOAA-endorsed, and anything we modify
  (regrid, aggregate, reformat) must not be labeled "original NOAA data". The UI and
  README carry attribution lines per source (see each section).

---

## 1. USGS Water Data APIs (OGC API v1) — VERIFIED ✅

| | |
|---|---|
| Endpoint | `https://api.waterdata.usgs.gov/ogcapi/v1/` |
| Use | Gauge stage/discharge (real-time + historical), site metadata, period of record |
| Auth | None required. Free API key available (sign-up on api.waterdata.usgs.gov) raises rate limits — get one before the M2 backfill. |
| Rate limits | Unauthenticated limits are enforced but not prominently documented; the API returns `429` with `Retry-After` when exceeded. Ingestion must honor it (backoff + jitter). Confirm current numbers in the API docs when writing the client. |
| Update frequency | Most Phase A gauges report every 5–15 min; API latency typically minutes behind sensor time |
| Historical depth | Varies per site and per collection — see caveat below |
| License | Public domain (USGS), attribution appreciated: "Data from the U.S. Geological Survey" |

Collections confirmed live: `latest-continuous`, `continuous`, `daily`, `latest-daily`,
`monitoring-locations`, `time-series-metadata`, `peaks`, `parameter-codes`,
`hydrologic-unit-codes`, `field-measurements`, plus reference-code collections.

Sample request (executed 2026-11-27, Blanco River at Wimberley):

```
GET https://api.waterdata.usgs.gov/ogcapi/v1/collections/latest-continuous/items?f=json&monitoring_location_id=USGS-08171000
```

Returned 3 features: discharge (`00060`) = 6.49 ft³/s and gage height (`00065`) = 3.57 ft
at `2026-11-27T06:45:00+00:00` (two stage sensors at the site). Key property names:
`parameter_code`, `time`, `value`, `unit_of_measure`, `monitoring_location_id`.

Other verified query patterns:

- Site discovery: `collections/monitoring-locations/items?bbox=<w,s,e,n>&site_type_code=ST&limit=500`
  — properties include `monitoring_location_number`, `monitoring_location_name`,
  `hydrologic_unit_code` (12-digit), `drainage_area`, `county_name`.
- Period of record: `collections/time-series-metadata/items?bbox=...&parameter_code=00065`
  — properties include `begin`, `end`, `parameter_code`, `monitoring_location_id`, and
  (usefully) `thresholds`.

⚠️ **Caveat found during verification:** `time-series-metadata.begin` can reflect the whole
station record (e.g. 1869 for sites with historic peak data), not the depth of 15-minute
*instantaneous* data, which for most Texas sites starts in the 1980s–2000s. The M2 backfill
script must probe the `continuous` collection per site to establish true IV depth, and fall
back to `daily` + `peaks` for older context.

⚠️ **Legacy warning confirmed:** we will not touch `waterservices.usgs.gov`
(decommission announced for Feb 22, 2027).

---

## 2. USGS Real-Time Flood Impact (RT-FI) API — EXISTS, NOT YET VERIFIED ⚠️

| | |
|---|---|
| Endpoint | `https://api.waterdata.usgs.gov/rtfi-api/` (docs at `/rtfi-api/docs`, spec at `/rtfi-api/openapi.json`) |
| Use | Flood Impact Locations (roads, bridges, buildings) tied to gauge heights — candidate for the low-water-crossing stretch feature |
| Status | The API is real and documented (USGS blog "api-flood-impact", waterdata.usgs.gov). Requests from this sandboxed environment were blocked by CloudFront with `403 Request blocked`, so I could not make a sample call. I did not attempt to disguise the client to get around the block. |

**Action for Nikola:** open `https://api.waterdata.usgs.gov/rtfi-api/docs` in a normal
browser and check (a) it loads, (b) whether Hays / Comal / Caldwell counties have any
reference points. The API groups data by reference points, counties, and states. This is a
stretch-feature dependency only — MVP does not block on it.

---

## 3. NOAA MRMS (radar precipitation) — VERIFIED ✅

### 3a. Real-time: `noaa-mrms-pds` S3 bucket

| | |
|---|---|
| Endpoint | `s3://noaa-mrms-pds` (us-east-1, public, no account; HTTPS listing works too) |
| Use | Near-real-time precipitation rate + QPE for the live map and nowcast features |
| Auth | None (`--no-sign-request`) |
| Update frequency | PrecipRate every 2 min; MultiSensor QPE hourly (Pass1 ~1 h latency, Pass2 ~2 h with gauge correction) |
| Historical depth | Bucket retains a rolling window (weeks–months, product-dependent) — NOT a historical archive. Use dynamical.org Zarr (3b) for history. |
| Format | GRIB2, gzipped |
| License | Public domain US-government work; NODD attribution: "NOAA Open Data Dissemination"; do not imply NOAA endorsement |

Sample (2026-11-27): listing `CONUS/PrecipRate_00.00/20261127/` returned
`MRMS_PrecipRate_00.00_20261127-000000.grib2.gz`, `...-000200.grib2.gz` — 2-minute cadence
confirmed current to today.

Products confirmed present and relevant to us: `PrecipRate_00.00`,
`MultiSensor_QPE_01H_Pass1/Pass2`, and the FLASH suite (`FLASH_QPE_ARI*`,
`FLASH_QPE_FFG*` — QPE-to-flash-flood-guidance ratios, a nice engineered feature later).

### 3b. Historical: dynamical.org MRMS Icechunk Zarr

| | |
|---|---|
| Endpoint | `s3://dynamical-noaa-mrms` (us-west-2, public). Key prefix confirmed: `noaa-mrms-conus-analysis-hourly/`. Catalog: https://dynamical.org/catalog/noaa-mrms-conus-analysis-hourly/ |
| Use | Training backfill: hourly CONUS precipitation analysis, 0.01° grid, **since 2014** |
| Auth | None |
| Format | Icechunk/Zarr (cloud-optimized — reads AOI subsets without downloading CONUS) |
| License | **CC BY 4.0** — requires attribution to dynamical.org + NOAA in README and model card |

Verified the bucket lists publicly. Covers Memorial Day 2015 and the Oct 2015 events
(dataset starts 2014-11); for sub-hourly radar during replay events we pull the specific
days' GRIB2 from `noaa-mrms-pds` where retained, else NEXRAD Level II (4).

**M2 implementation notes (verified live):** access resolves through the dynamical.org
STAC catalog (`stac.dynamical.org/catalog.json` → collection → `icechunk-https` asset →
`icechunk.Repository.open(icechunk.http_storage(href))`). Variable is
`precipitation_surface` in **kg m-2 s-1** (mm/s averaged over the hour — multiply by
3600 for mm); longitudes are -180..180 (unlike the GRIB2 products' 0–360). One AOI
month reads in ~10 s. Attribution used: "NOAA MRMS from dynamical.org" (CC BY 4.0).

---

## 4. NEXRAD Level II (optional) — VERIFIED ✅

| | |
|---|---|
| Endpoint | `s3://unidata-nexrad-level2` (confirmed: the new bucket name; old `noaa-nexrad-level2` deprecated) |
| Use | Raw radar fallback; sub-hourly rainfall for replay of pre-MRMS-archive events |
| Sample | Listed `2026/11/26/KEWX/` → `KEWX20261126_000504_V06`, … (KEWX = Austin/San Antonio radar covering the whole AOI) |
| License | Public domain; same NOAA attribution rules |

Historical depth: 1991→present. We only reach for this if MRMS products prove insufficient.

---

## 5. NOAA National Water Model (stretch) — VERIFIED ✅

| | |
|---|---|
| Endpoint | `s3://noaa-nwm-pds` (public; also retrospective + kerchunk/Zarr reference datasets on AWS Open Data) |
| Use | Stretch: NWM short-range streamflow forecast as a model input / benchmark |
| Sample | Bucket listing confirmed (daily `nwm.YYYYMMDD/` prefixes; the operational bucket retains a rolling window of recent days) |
| Note | NWPS gauge detail responses include `reachId` — the join key from NWS gauges to NWM reaches, which will make this integration easy later. |

---

## 6. NOAA National Water Prediction Service (NWPS) API — VERIFIED ✅

| | |
|---|---|
| Endpoint | `https://api.water.noaa.gov/nwps/v1/` |
| Use | Official flood categories (action/minor/moderate/major stage) per gauge; official forecasts as benchmark; gauge↔USGS-id↔NWM-reach crosswalk |
| Auth | None |
| Rate limits | Not published; be polite (we paced detail calls at ~6/s without issues) |

Sample (2026-11-27): `GET /gauges?bbox.xmin=-98.65&bbox.ymin=29.6&bbox.xmax=-97.5&bbox.ymax=30.4&srid=EPSG_4326`
returned 58 gauges. Detail `GET /gauges/{lid}` returns `usgsId`, `reachId`,
`flood.categories` (stage per category), `datums`, `upstreamLid`/`downstreamLid`
(free river-topology hints!), `status.observed` (current stage + flood category), and
`impactsLowWaters` (per-stage impact statements — useful assistant corpus material).

⚠️ Note: the gauge *list* response is a summary without `usgsId`; you must hit the detail
endpoint per LID. Also `-9999` sentinel = category not defined; forecast block is only
populated where WGRFC issues forecasts (e.g. WMBT2 observed was present, forecast
`fcst_not_current` on a dry day — forecasts for many flashy gauges are event-driven).

---

## 7. NWS API (alerts) — VERIFIED ✅

| | |
|---|---|
| Endpoint | `https://api.weather.gov/alerts/active` |
| Use | Active flash flood warnings/watches for the map banner |
| Auth | None, but **User-Agent header with contact info is required** (confirmed working with ours) |
| Sample | `?area=TX` on 2026-11-27 → 3 active alerts (Freeze Warning, High Wind Watch — quiet flood day) |
| Better filter for prod | `?zone=` or point/polygon filters scoped to AOI counties (Hays, Comal, Caldwell, Guadalupe, Blanco) rather than all of TX |
| Update | Near-real-time; poll every 1–2 min |

---

## 8. USGS WBD / NHDPlus HR (basin geometry) — VERIFIED ✅

| | |
|---|---|
| Endpoint | `https://hydro.nationalmap.gov/arcgis/rest/services/wbd/MapServer` (layers: 1=HUC2 … 4=HUC8, 5=HUC10, 6=HUC12) |
| Use | Basin boundaries for the AOI config, catchment rainfall aggregation, river topology |
| Auth | None |
| Verified | Point query at San Marcos → `{huc8: 12100203, name: "San Marcos"}`; Wimberley → same (Blanco River is inside the San Marcos subbasin); Kerrville → `{huc8: 12100201, name: "Upper Guadalupe"}` |
| Bulk option | For NHDPlus HR flowlines/catchments, download staged HU4 GeoPackages from USGS TNM (`prd-tnm.s3.amazonaws.com`) once in M3 rather than hammering the MapServer |

AOI HUC8 mapping (confirmed):
- **Phase A** = HUC8 `12100203` (San Marcos — includes the Blanco)
- **Phase B** = HUC8 `12100201` (Upper Guadalupe) + `12100202` (Middle Guadalupe: Sattler, New Braunfels, Comal)
- **Phase C** adds `12090206` (Pedernales), `12090204` (Llano) and neighbors

---

## 9. Low-water crossings — RESEARCH ONGOING (stretch) ⚠️

- **ATXfloods** (City of Austin Flood Early Warning System, atxfloods.com): crossing
  closures across 15 jurisdictions **including Hays County**, updated every 5 min. A
  public closure feed has existed historically; current API access/licensing needs
  confirmation — do this when the stretch feature is scheduled, not before.
- **Hays County** completed a "Low Water Crossing Urgency Rating" study (inventory of all
  county crossings) — a candidate static dataset; check county GIS/open-records.
- **TxDOT**: DriveTexas conditions feed covers state-maintained roads; most low-water
  crossings are county/city roads, so coverage is partial.
- **USGS RT-FI** (source 2) may cover some AOI structures — pending manual check.

Decision: MVP ships without crossings; we keep collecting options. Licensing documented
before any dataset is ingested.

---

## Summary of changes vs. the master prompt (written 2026-11-27)

1. Everything in §3 of the master prompt checked out except **RT-FI, which blocks
   non-browser clients from this environment** (CloudFront 403) — needs a manual browser
   check, stretch-only dependency.
2. NWPS turned out richer than expected: it also provides the USGS↔NWM crosswalk
   (`reachId`), upstream/downstream gauge links, and per-stage impact text we can cite in
   the assistant.
3. `time-series-metadata` period-of-record begins can overstate 15-minute data depth —
   backfill must verify per site (noted in the risk register).
