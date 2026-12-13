"""Generate SYNTHETIC demo data in the same shape as the real sources.

The real Bahn-Vorhersage archive needs a Mobilithek account, so this module
lets anyone run the full pipeline, tests and dashboard without it. Every file
it writes is named ``synthetic_*`` and the dashboard shows a warning banner
whenever synthetic data is loaded. None of these numbers describe real trains.

The generator is deterministic for a given seed. Delays depend on train
category, hour of day, weekday and weather, so the analysis and the model
have real structure to find.
"""

from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from railintel.stations import read_stations

SYNTHETIC_PREFIX = "synthetic_"
CATEGORIES = {
    # category: (trains per hour per direction at a big hub, base delay log-odds)
    "ICE": (2, -0.6),
    "IC": (1, -0.9),
    "RE": (4, -1.3),
    "RB": (3, -1.7),
    "S": (4, -2.0),
}
PEAK_HOURS = {6: 0.25, 7: 0.55, 8: 0.5, 9: 0.2, 15: 0.2, 16: 0.45, 17: 0.6, 18: 0.4}
HUB_EFFECT = {"Köln Hbf": 0.35, "Duisburg Hbf": 0.15, "Dortmund Hbf": 0.1, "Essen Hbf": 0.0, "Düsseldorf Hbf": -0.05}


def _weather(rng: np.random.Generator, hubs: list[str], start: date, days: int) -> pd.DataFrame:
    hours = pd.date_range(datetime.combine(start, datetime.min.time()), periods=days * 24, freq="h")
    # Shared regional signal plus small per-hub noise, with persistence over hours.
    n = len(hours)

    def ar(scale, phi=0.93):
        x = np.zeros(n)
        eps = rng.normal(0, scale, n)
        for i in range(1, n):
            x[i] = phi * x[i - 1] + eps[i]
        return x

    regional_rain = np.clip(ar(0.35) - 0.4, 0, None)
    regional_wind = 14 + ar(2.2)
    doy = hours.day_of_year.to_numpy()
    hod = hours.hour.to_numpy()
    base_temp = 6 + 9 * np.sin((doy - 110) / 365 * 2 * np.pi) + 4 * np.sin((hod - 9) / 24 * 2 * np.pi)
    frames = []
    for hub in hubs:
        rain = np.clip(regional_rain + rng.normal(0, 0.08, n), 0, None).round(1)
        temp = (base_temp + ar(0.4) + rng.normal(0, 0.5, n)).round(1)
        wind = np.clip(regional_wind + rng.normal(0, 1.5, n), 0, None).round(1)
        gusts = (wind * rng.uniform(1.5, 2.2, n)).round(1)
        snow = np.where(temp < 0.5, (rain * 0.7).round(2), 0.0)
        frames.append(
            pd.DataFrame(
                {
                    "station_name": hub,
                    "hour_utc": hours,
                    "temperature_2m": temp,
                    "precipitation": rain,
                    "snowfall": snow,
                    "wind_speed_10m": wind,
                    "wind_gusts_10m": gusts,
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def _events(
    rng: np.random.Generator, stations: list[dict], weather: pd.DataFrame, start: date, days: int
) -> pd.DataFrame:
    w = weather.set_index(["station_name", "hour_utc"])
    rows = []
    trip = 0
    for station_idx, station in enumerate(stations):
        hub = station["station_name"]
        stop_id = 900000 + station_idx  # deliberately not an EVA number, like the real archive
        for day in range(days):
            d = start + timedelta(days=day)
            weekend = d.weekday() >= 5
            for hour in range(5, 23):
                for category, (per_hour, base) in CATEGORIES.items():
                    count = rng.poisson(per_hour * (0.7 if weekend else 1.0))
                    for _ in range(count):
                        trip += 1
                        minute = int(rng.integers(0, 60))
                        # Scheduled times are stored in UTC; Germany is UTC+1 in winter.
                        sched = datetime.combine(d, datetime.min.time()) + timedelta(hours=hour - 1, minutes=minute)
                        wx = w.loc[(hub, pd.Timestamp(sched).floor("h"))]
                        logit = (
                            base
                            + PEAK_HOURS.get(hour, 0) * (0.4 if weekend else 1.0)
                            + HUB_EFFECT.get(hub, 0)
                            + 0.45 * min(wx.precipitation, 3)
                            + 0.03 * max(wx.wind_gusts_10m - 40, 0)
                            + 0.8 * min(wx.snowfall, 2)
                            + rng.normal(0, 0.35)
                        )
                        p_late = 1 / (1 + np.exp(-logit))
                        p_cancel = 0.008 + 0.002 * max(wx.wind_gusts_10m - 50, 0) + 0.01 * min(wx.snowfall, 2)
                        cancelled = rng.random() < p_cancel
                        if rng.random() < p_late:
                            arr_delay = 6 + rng.exponential(6 + (6 if category in ("ICE", "IC") else 0))
                        else:
                            arr_delay = float(np.clip(rng.normal(1.2, 1.8), -2, 5.9))
                        dep_delay = max(arr_delay + rng.normal(0.3, 0.6), -1)
                        lat = station["latitude"] + rng.normal(0, 0.0008)
                        lon = station["longitude"] + rng.normal(0, 0.0008)
                        for is_arrival, delay, offset in ((True, arr_delay, 0), (False, dep_delay, 2)):
                            s = sched + timedelta(minutes=offset)
                            missing = rng.random() < 0.02
                            real = None if (cancelled or missing) else s + timedelta(minutes=float(round(delay, 1)))
                            upd = s + timedelta(minutes=max(delay, 0) + 3)
                            base_row = dict(
                                trip_id=trip,
                                stop_id=stop_id,
                                stop_sequence=int(rng.integers(2, 12)),
                                is_arrival=is_arrival,
                                time_schedule=s,
                                time_real=real,
                                update_timestamp=upd,
                                is_cancelled=bool(cancelled),
                                category=category,
                                lat=lat,
                                lon=lon,
                                is_final=True,
                            )
                            rows.append(base_row)
                            if rng.random() < 0.15:  # a provisional update that must be ignored
                                rows.append(
                                    {
                                        **base_row,
                                        "is_final": False,
                                        "time_real": s,
                                        "update_timestamp": s - timedelta(minutes=20),
                                    }
                                )
    # A few stops outside every hub radius, which the crosswalk must drop.
    for i in range(200):
        d = start + timedelta(days=int(rng.integers(0, days)))
        s = datetime.combine(d, datetime.min.time()) + timedelta(hours=int(rng.integers(5, 22)))
        rows.append(
            dict(
                trip_id=10_000_000 + i,
                stop_id=950000 + i % 7,
                stop_sequence=3,
                is_arrival=True,
                time_schedule=s,
                time_real=s + timedelta(minutes=2),
                update_timestamp=s + timedelta(minutes=5),
                is_cancelled=False,
                category="RB",
                lat=51.0 + (i % 7) * 0.2,
                lon=7.8,
                is_final=True,
            )
        )
    return pd.DataFrame(rows)


def generate(out: Path, days: int = 60, start: date = date(2025, 1, 6), seed: int = 7) -> dict:
    """Write synthetic daily Parquet files and hourly weather CSVs under ``out``."""
    if days < 1:
        raise ValueError("days must be at least 1")
    rng = np.random.default_rng(seed)
    stations = read_stations()
    hubs = [s["station_name"] for s in stations]
    weather = _weather(rng, hubs, start - timedelta(days=1), days + 2)
    events = _events(rng, stations, weather, start, days)
    rail_dir = Path(out) / "rail"
    rail_dir.mkdir(parents=True, exist_ok=True)
    events["day"] = pd.to_datetime(events["time_schedule"]).dt.date
    rail_files = []
    with duckdb.connect() as db:
        for day, frame in events.groupby("day"):
            path = rail_dir / f"{SYNTHETIC_PREFIX}{day.isoformat()}.parquet"
            db.register("frame", frame.drop(columns="day"))
            db.execute(f"COPY frame TO '{path.as_posix()}' (FORMAT PARQUET)")
            db.unregister("frame")
            rail_files.append(path)
    weather_files = []
    for hub, frame in weather.groupby("station_name"):
        folder = Path(out) / "weather" / hub.replace(" ", "_")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{SYNTHETIC_PREFIX}hourly.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(frame.columns)
            for row in frame.itertuples(index=False):
                writer.writerow([row[0], row[1].strftime("%Y-%m-%dT%H:%M") + "Z", *row[2:]])
        weather_files.append(path)
    return {"rail_files": rail_files, "weather_files": weather_files, "events": len(events)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, default=Path("data/raw/sample"))
    p.add_argument("--days", type=int, default=60)
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args()
    result = generate(args.out, args.days, seed=args.seed)
    print(
        f"Wrote {len(result['rail_files'])} synthetic rail files ({result['events']} rows) "
        f"and {len(result['weather_files'])} weather files to {args.out}"
    )


if __name__ == "__main__":
    main()
