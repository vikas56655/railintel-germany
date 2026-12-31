"""Fetch hourly historical weather for the configured pilot points."""

import argparse
import csv
import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path

import requests

FIELDS = ("temperature_2m", "precipitation", "snowfall", "wind_speed_10m", "wind_gusts_10m")


def fetch(station, start, end, root):
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError("Start must not be after end")
    params = dict(
        latitude=station["latitude"],
        longitude=station["longitude"],
        start_date=start,
        end_date=end,
        hourly=",".join(FIELDS),
        timezone="UTC",
    )
    response = requests.get("https://archive-api.open-meteo.com/v1/archive", params=params, timeout=60)
    response.raise_for_status()
    payload = response.json()
    hourly = payload["hourly"]
    times = hourly["time"]
    if not times or any(len(hourly[k]) != len(times) for k in FIELDS):
        raise ValueError("Incomplete hourly arrays")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    folder = root / stamp / station["station_name"].replace(" ", "_")
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "response.json").write_bytes(response.content)
    (folder / "manifest.json").write_text(
        json.dumps(
            {
                "source": "Open-Meteo historical reanalysis",
                "params": params,
                "retrieved_at": stamp,
                "sha256": hashlib.sha256(response.content).hexdigest(),
                "units": payload.get("hourly_units", {}),
            },
            indent=2,
        )
    )
    with (folder / "hourly.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["station_name", "hour_utc", *FIELDS])
        for i, t in enumerate(times):
            writer.writerow([station["station_name"], t + "Z", *[hourly[k][i] for k in FIELDS]])
    return folder


WEATHER_SQL = """
CREATE TABLE IF NOT EXISTS weather_hourly (
    hub VARCHAR NOT NULL, hour_utc TIMESTAMPTZ NOT NULL,
    temperature_2m DOUBLE, precipitation DOUBLE, snowfall DOUBLE,
    wind_speed_10m DOUBLE, wind_gusts_10m DOUBLE, source_file VARCHAR,
    PRIMARY KEY (hub, hour_utc)
);
"""


def load_csv(db, paths) -> int:
    """Load ``hourly.csv`` files written by :func:`fetch` into ``weather_hourly``.

    Re-loading the same hours replaces them, so the load is idempotent.
    Returns the number of rows read.
    """
    db.execute("SET TimeZone='UTC'")
    db.execute(WEATHER_SQL)
    total = 0
    for path in paths:
        path = Path(path)
        db.execute(
            f"""CREATE OR REPLACE TEMP TABLE incoming_weather AS
            SELECT station_name AS hub, CAST(strptime(rtrim(hour_utc, 'Z'), '%Y-%m-%dT%H:%M') AS TIMESTAMPTZ) AS hour_utc,
                   {", ".join(f"CAST({c} AS DOUBLE) AS {c}" for c in FIELDS)}, ? AS source_file
            FROM read_csv(?, header=true, all_varchar=true)""",
            [str(path), str(path)],
        )
        db.execute("BEGIN")
        try:
            db.execute(
                """DELETE FROM weather_hourly w USING incoming_weather i
                WHERE w.hub = i.hub AND w.hour_utc = i.hour_utc"""
            )
            db.execute("INSERT INTO weather_hourly SELECT * FROM incoming_weather")
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise
        total += db.execute("SELECT count(*) FROM incoming_weather").fetchone()[0]
    return total


def main():
    p = argparse.ArgumentParser(description="Fetch hourly weather, or load fetched CSVs with --load")
    p.add_argument("start", nargs="?")
    p.add_argument("end", nargs="?")
    p.add_argument("--root", type=Path, default=Path("data/raw/weather"))
    p.add_argument("--load", nargs="+", type=Path, help="hourly.csv files to load into the warehouse")
    p.add_argument("--db", type=Path, default=Path("data/warehouse/railintel.duckdb"))
    args = p.parse_args()
    if args.load:
        import duckdb

        args.db.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(args.db)) as db:
            print(load_csv(db, args.load), "weather rows loaded")
        return
    if not (args.start and args.end):
        p.error("start and end dates are required unless --load is given")
    with Path("config/pilot_stations.csv").open() as f:
        for station in csv.DictReader(f):
            print(fetch(station, args.start, args.end, args.root))


if __name__ == "__main__":
    main()
