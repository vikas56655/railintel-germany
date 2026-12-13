"""Punctuality analysis over the hub-level event view.

All functions take an open DuckDB connection on which ``archive_events``
exists, and return pandas DataFrames. KPI definitions follow
``docs/metrics.md``: punctual means less than 6 minutes late, early counts as
punctual, unknown events are never counted as punctual, and arrivals and
departures are kept apart unless a function says otherwise.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import duckdb
import pandas as pd

from railintel.stations import DEFAULT_RADIUS_KM, install_hubs

PUNCTUAL_MINUTES = 6

_KPI_COLUMNS = f"""
    count(*) AS scheduled_events,
    count(*) FILTER (WHERE status = 'observed') AS observed_events,
    count(*) FILTER (WHERE status = 'cancelled') AS cancelled_events,
    count(*) FILTER (WHERE status = 'unknown') AS unknown_events,
    count(*) FILTER (WHERE status = 'observed' AND delay_minutes < {PUNCTUAL_MINUTES})::DOUBLE
        / nullif(count(*) FILTER (WHERE status = 'observed'), 0) AS punctuality,
    count(*) FILTER (WHERE status = 'cancelled')::DOUBLE / nullif(count(*), 0) AS cancellation_share,
    count(*) FILTER (WHERE status <> 'unknown')::DOUBLE / nullif(count(*), 0) AS coverage,
    avg(delay_minutes) AS mean_delay_minutes,
    quantile_cont(delay_minutes, 0.5) AS median_delay_minutes,
    quantile_cont(delay_minutes, 0.9) AS p90_delay_minutes
"""


def prepare(db: duckdb.DuckDBPyConnection, radius_km: float = DEFAULT_RADIUS_KM) -> None:
    """Set the session time zone and (re)create the hub views."""
    db.execute("SET TimeZone='UTC'")
    install_hubs(db, radius_km=radius_km)


def _where(filters: dict | None) -> tuple[str, list]:
    clauses, params = [], []
    for key, value in (filters or {}).items():
        if value is None:
            continue
        if key == "start":
            clauses.append("service_date >= ?")
            params.append(value)
        elif key == "end":
            clauses.append("service_date <= ?")
            params.append(value)
        elif key in ("hub", "category", "event_type"):
            values = [value] if isinstance(value, str) else list(value)
            if not values:
                continue
            clauses.append(f"{key} IN ({', '.join('?' for _ in values)})")
            params.extend(values)
        else:
            raise ValueError(f"Unknown filter: {key}")
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def kpis(db, by: list[str] | tuple[str, ...] = (), filters: dict | None = None) -> pd.DataFrame:
    """KPIs grouped by any of: hub, category, event_type, service_date, local_hour, iso_weekday."""
    allowed = {"hub", "category", "event_type", "service_date", "local_hour", "iso_weekday"}
    unknown = set(by) - allowed
    if unknown:
        raise ValueError(f"Cannot group by {sorted(unknown)}")
    where, params = _where(filters)
    group = ", ".join(by)
    select = f"{group}, " if group else ""
    tail = f"GROUP BY {group} ORDER BY {group}" if group else ""
    return db.execute(f"SELECT {select}{_KPI_COLUMNS} FROM hub_events {where} {tail}", params).df()


def delay_distribution(db, filters: dict | None = None, cap: int = 60) -> pd.DataFrame:
    """Share of observed events per whole-minute delay bucket, tail capped at ``cap``."""
    where, params = _where(filters)
    where = (where + " AND " if where else "WHERE ") + "status = 'observed'"
    return db.execute(
        f"""SELECT least(greatest(floor(delay_minutes), -5), {int(cap)})::INTEGER AS delay_minute,
                   count(*) AS events,
                   count(*)::DOUBLE / sum(count(*)) OVER () AS share
            FROM hub_events {where} GROUP BY 1 ORDER BY 1""",
        params,
    ).df()


def weather_impact(db, filters: dict | None = None) -> pd.DataFrame:
    """Punctuality by precipitation and gust bands in the scheduled hour.

    Uses reanalysis weather for the hub and hour, so it describes association,
    not cause. Requires ``weather_hourly`` (see ``railintel.weather.load_csv``).
    """
    where, params = _where(filters)
    return db.execute(
        f"""
        WITH joined AS (
            SELECT e.status, e.delay_minutes,
                CASE WHEN w.precipitation IS NULL THEN NULL
                     WHEN w.precipitation = 0 THEN '1 dry'
                     WHEN w.precipitation < 0.5 THEN '2 light (<0.5 mm/h)'
                     WHEN w.precipitation < 2 THEN '3 moderate (0.5–2 mm/h)'
                     ELSE '4 heavy (≥2 mm/h)' END AS rain_band,
                CASE WHEN w.wind_gusts_10m IS NULL THEN NULL
                     WHEN w.wind_gusts_10m < 30 THEN '1 calm (<30 km/h)'
                     WHEN w.wind_gusts_10m < 50 THEN '2 breezy (30–50 km/h)'
                     ELSE '3 stormy (≥50 km/h)' END AS gust_band
            FROM (SELECT * FROM hub_events {where}) e
            JOIN weather_hourly w ON w.hub = e.hub AND w.hour_utc = e.scheduled_hour_utc
        )
        SELECT 'rain' AS factor, rain_band AS band,
               count(*) FILTER (WHERE status = 'observed') AS observed_events,
               count(*) FILTER (WHERE status = 'observed' AND delay_minutes < {PUNCTUAL_MINUTES})::DOUBLE
                   / nullif(count(*) FILTER (WHERE status = 'observed'), 0) AS punctuality,
               count(*) FILTER (WHERE status = 'cancelled')::DOUBLE / nullif(count(*), 0) AS cancellation_share
        FROM joined WHERE rain_band IS NOT NULL GROUP BY 1, 2
        UNION ALL
        SELECT 'gusts', gust_band,
               count(*) FILTER (WHERE status = 'observed'),
               count(*) FILTER (WHERE status = 'observed' AND delay_minutes < {PUNCTUAL_MINUTES})::DOUBLE
                   / nullif(count(*) FILTER (WHERE status = 'observed'), 0),
               count(*) FILTER (WHERE status = 'cancelled')::DOUBLE / nullif(count(*), 0)
        FROM joined WHERE gust_band IS NOT NULL GROUP BY 1, 2
        ORDER BY 1, 2
        """,
        params,
    ).df()


def is_synthetic(db) -> bool:
    """True if any loaded rail file is synthetic demo data."""
    row = db.execute(
        "SELECT count(*) FROM archive_events WHERE source_file LIKE 'synthetic\\_%' ESCAPE '\\'"
    ).fetchone()
    return bool(row[0])


def main() -> None:
    p = argparse.ArgumentParser(description="Print headline punctuality KPIs per hub")
    p.add_argument("--db", type=Path, default=Path("data/warehouse/railintel.duckdb"))
    p.add_argument("--by", nargs="*", default=["hub", "event_type"])
    args = p.parse_args()
    with duckdb.connect(str(args.db)) as db:
        prepare(db)
        if is_synthetic(db):
            print("WARNING: synthetic demo data is loaded. These are not real Deutsche Bahn figures.\n")
        frame = kpis(db, by=args.by)
        with pd.option_context("display.width", 160, "display.float_format", "{:.3f}".format):
            print(frame.to_string(index=False))


if __name__ == "__main__":
    main()
