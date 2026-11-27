"""Postgres access: schema, watermarks, and online tables fed by ingestion.

Plain psycopg + SQL by design — the online path is a handful of small tables, and
seeing the actual SQL is part of the learning goal. Revisit if this grows past ~10
tables.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import psycopg

from floodalley.common.config import Settings

_SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS ingest_watermarks (
        source      text NOT NULL,
        key         text NOT NULL,
        watermark   timestamptz NOT NULL,
        updated_at  timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (source, key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS gauge_latest (
        site            text NOT NULL,
        parameter_code  text NOT NULL,
        ts              timestamptz NOT NULL,
        value           double precision,
        unit            text,
        fetched_at      timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (site, parameter_code)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS nws_alerts (
        id          text PRIMARY KEY,
        event       text,
        severity    text,
        onset       timestamptz,
        ends        timestamptz,
        headline    text,
        area_desc   text,
        raw         jsonb NOT NULL,
        active      boolean NOT NULL DEFAULT true,
        fetched_at  timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS nwps_gauges (
        lid             text PRIMARY KEY,
        usgs_id         text,
        name            text,
        latitude        double precision,
        longitude       double precision,
        reach_id        text,
        upstream_lid    text,
        downstream_lid  text,
        action_ft       double precision,
        minor_ft        double precision,
        moderate_ft     double precision,
        major_ft        double precision,
        raw             jsonb NOT NULL,
        updated_at      timestamptz NOT NULL DEFAULT now()
    )
    """,
]


def connect(settings: Settings) -> psycopg.Connection[Any]:
    return psycopg.connect(settings.database_url, autocommit=True)


def ensure_schema(conn: psycopg.Connection[Any]) -> None:
    for stmt in _SCHEMA_STATEMENTS:
        conn.execute(stmt)


def get_watermark(conn: psycopg.Connection[Any], source: str, key: str) -> datetime | None:
    row = conn.execute(
        "SELECT watermark FROM ingest_watermarks WHERE source = %s AND key = %s", (source, key)
    ).fetchone()
    return row[0] if row else None


def set_watermark(conn: psycopg.Connection[Any], source: str, key: str, ts: datetime) -> None:
    conn.execute(
        """
        INSERT INTO ingest_watermarks (source, key, watermark, updated_at)
        VALUES (%s, %s, %s, now())
        ON CONFLICT (source, key)
        DO UPDATE SET watermark = EXCLUDED.watermark, updated_at = now()
        """,
        (source, key, ts),
    )


def upsert_gauge_latest(
    conn: psycopg.Connection[Any],
    rows: list[tuple[str, str, datetime, float | None, str | None]],
) -> None:
    """rows: (site, parameter_code, ts, value, unit)."""
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO gauge_latest (site, parameter_code, ts, value, unit, fetched_at)
            VALUES (%s, %s, %s, %s, %s, now())
            ON CONFLICT (site, parameter_code)
            DO UPDATE SET ts = EXCLUDED.ts, value = EXCLUDED.value,
                          unit = EXCLUDED.unit, fetched_at = now()
            WHERE EXCLUDED.ts >= gauge_latest.ts
            """,
            rows,
        )


def upsert_alert(conn: psycopg.Connection[Any], alert: dict[str, Any]) -> None:
    p = alert.get("properties", {})
    conn.execute(
        """
        INSERT INTO nws_alerts (id, event, severity, onset, ends, headline, area_desc,
                                raw, active, fetched_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, true, now())
        ON CONFLICT (id) DO UPDATE
            SET event = EXCLUDED.event, severity = EXCLUDED.severity,
                onset = EXCLUDED.onset, ends = EXCLUDED.ends,
                headline = EXCLUDED.headline, area_desc = EXCLUDED.area_desc,
                raw = EXCLUDED.raw, active = true, fetched_at = now()
        """,
        (
            alert.get("id"),
            p.get("event"),
            p.get("severity"),
            p.get("onset"),
            p.get("ends"),
            p.get("headline"),
            p.get("areaDesc"),
            json.dumps(alert),
        ),
    )


def deactivate_missing_alerts(conn: psycopg.Connection[Any], current_ids: list[str]) -> int:
    cur = conn.execute(
        "UPDATE nws_alerts SET active = false WHERE active AND NOT (id = ANY(%s))",
        (current_ids,),
    )
    return cur.rowcount or 0


def upsert_nwps_gauge(conn: psycopg.Connection[Any], g: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO nwps_gauges (lid, usgs_id, name, latitude, longitude, reach_id,
                                 upstream_lid, downstream_lid,
                                 action_ft, minor_ft, moderate_ft, major_ft, raw, updated_at)
        VALUES (%(lid)s, %(usgs_id)s, %(name)s, %(latitude)s, %(longitude)s, %(reach_id)s,
                %(upstream_lid)s, %(downstream_lid)s,
                %(action_ft)s, %(minor_ft)s, %(moderate_ft)s, %(major_ft)s, %(raw)s, now())
        ON CONFLICT (lid) DO UPDATE
            SET usgs_id = EXCLUDED.usgs_id, name = EXCLUDED.name,
                latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude,
                reach_id = EXCLUDED.reach_id, upstream_lid = EXCLUDED.upstream_lid,
                downstream_lid = EXCLUDED.downstream_lid, action_ft = EXCLUDED.action_ft,
                minor_ft = EXCLUDED.minor_ft, moderate_ft = EXCLUDED.moderate_ft,
                major_ft = EXCLUDED.major_ft, raw = EXCLUDED.raw, updated_at = now()
        """,
        g,
    )
