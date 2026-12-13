"""Pilot hub reference data and the stop-to-hub crosswalk.

Bahn-Vorhersage stop IDs are not EVA numbers, so archive stops are matched
to the pilot hubs by distance. A stop counts as part of a hub when it lies
within ``radius_km`` of the hub's reference point.
"""

from __future__ import annotations

import csv
from pathlib import Path

import duckdb

DEFAULT_STATIONS = Path(__file__).resolve().parent.parent / "config" / "pilot_stations.csv"
DEFAULT_RADIUS_KM = 0.6


def read_stations(path: Path = DEFAULT_STATIONS) -> list[dict]:
    """Return the pilot stations as dicts with float coordinates."""
    with Path(path).open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row["latitude"] = float(row["latitude"])
        row["longitude"] = float(row["longitude"])
    return rows


def install_hubs(
    db: duckdb.DuckDBPyConnection,
    stations_path: Path = DEFAULT_STATIONS,
    radius_km: float = DEFAULT_RADIUS_KM,
) -> None:
    """Create ``dim_hub`` and the ``hub_events`` view over ``archive_events``.

    ``hub_events`` keeps only archive events whose stop lies within
    ``radius_km`` of a pilot hub (great-circle distance). If two hubs were
    ever that close, the nearer hub wins.
    """
    if radius_km <= 0:
        raise ValueError("radius_km must be positive")
    db.execute("CREATE OR REPLACE TEMP TABLE dim_hub (hub VARCHAR PRIMARY KEY, latitude DOUBLE, longitude DOUBLE)")
    db.executemany(
        "INSERT INTO dim_hub VALUES (?, ?, ?)",
        [(s["station_name"], s["latitude"], s["longitude"]) for s in read_stations(stations_path)],
    )
    db.execute(
        f"""
        CREATE OR REPLACE TEMP VIEW stop_hub AS
        WITH stops AS (
            SELECT stop_id, avg(latitude) AS latitude, avg(longitude) AS longitude
            FROM archive_events
            WHERE latitude IS NOT NULL AND longitude IS NOT NULL
            GROUP BY stop_id
        ), dist AS (
            SELECT s.stop_id, h.hub,
                   2 * 6371.0 * asin(sqrt(
                       pow(sin(radians(h.latitude - s.latitude) / 2), 2)
                       + cos(radians(s.latitude)) * cos(radians(h.latitude))
                       * pow(sin(radians(h.longitude - s.longitude) / 2), 2)
                   )) AS distance_km
            FROM stops s CROSS JOIN dim_hub h
        )
        SELECT stop_id, hub, distance_km FROM dist
        WHERE distance_km <= {float(radius_km)}
        QUALIFY row_number() OVER (PARTITION BY stop_id ORDER BY distance_km) = 1;

        CREATE OR REPLACE TEMP VIEW hub_events AS
        SELECT e.*, sh.hub,
               CASE WHEN e.is_arrival THEN 'arrival' ELSE 'departure' END AS event_type,
               CASE
                   WHEN e.is_cancelled THEN 'cancelled'
                   WHEN e.reported_at IS NULL THEN 'unknown'
                   ELSE 'observed'
               END AS status,
               CASE WHEN NOT e.is_cancelled AND e.reported_at IS NOT NULL
                    THEN epoch(e.reported_at - e.scheduled_at) / 60.0 END AS delay_minutes,
               CAST(e.scheduled_at AT TIME ZONE 'Europe/Berlin' AS DATE) AS service_date,
               hour(e.scheduled_at AT TIME ZONE 'Europe/Berlin') AS local_hour,
               isodow(e.scheduled_at AT TIME ZONE 'Europe/Berlin') AS iso_weekday,
               date_trunc('hour', e.scheduled_at) AS scheduled_hour_utc
        FROM archive_events e
        JOIN stop_hub sh USING (stop_id);
        """
    )
