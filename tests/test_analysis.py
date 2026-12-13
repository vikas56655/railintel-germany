from datetime import datetime, timedelta

import duckdb
import pandas as pd
import pytest

from railintel import analysis
from railintel.archive import load

DORTMUND = (51.5178, 7.4593)


def _parquet(tmp_path, rows, name="day.parquet"):
    """Write archive-shaped rows to Parquet and return the path."""
    frame = pd.DataFrame(rows)
    path = tmp_path / name
    with duckdb.connect() as db:
        db.register("frame", frame)
        db.execute(f"COPY frame TO '{path.as_posix()}' (FORMAT PARQUET)")
    return path


def _row(
    trip,
    delay,
    *,
    lat=DORTMUND[0],
    lon=DORTMUND[1],
    cancelled=False,
    real=True,
    arrival=False,
    sched=datetime(2025, 1, 7, 8, 0),
):
    return dict(
        trip_id=trip,
        stop_id=1,
        stop_sequence=3,
        is_arrival=arrival,
        time_schedule=sched,
        time_real=(sched + timedelta(minutes=delay)) if real and not cancelled else None,
        update_timestamp=sched + timedelta(minutes=30),
        is_cancelled=cancelled,
        category="RE",
        lat=lat,
        lon=lon,
        is_final=True,
    )


@pytest.fixture
def db(tmp_path):
    rows = [
        _row(1, 2),
        _row(2, 5.9),
        _row(3, 6),
        _row(4, -1),  # 3 of 4 observed punctual
        _row(5, 0, cancelled=True),  # cancelled: not in punctuality denominator
        _row(6, 0, real=False),  # unknown: never punctual
        _row(7, 20, arrival=True),  # arrival kept apart
    ]
    far = _row(8, 0, lat=52.5, lon=13.4)  # Berlin: outside every hub
    far["stop_id"] = 2
    rows.append(far)
    con = duckdb.connect()
    load(con, _parquet(tmp_path, rows), bounds=(0, 0, 20, 60))
    analysis.prepare(con)
    return con


def test_stops_are_matched_to_hubs_by_distance(db):
    assert db.execute("SELECT stop_id, hub FROM stop_hub").fetchall() == [("1", "Dortmund Hbf")]


def test_departure_kpis_follow_metric_definitions(db):
    row = analysis.kpis(db, by=["hub"], filters={"event_type": "departure"}).iloc[0]
    assert row.scheduled_events == 6
    assert row.observed_events == 4
    assert row.cancelled_events == 1
    assert row.unknown_events == 1
    assert row.punctuality == pytest.approx(0.75)  # 6.0 min late is not punctual
    assert row.coverage == pytest.approx(5 / 6)


def test_arrivals_and_departures_are_separate(db):
    frame = analysis.kpis(db, by=["event_type"])
    assert dict(zip(frame.event_type, frame.scheduled_events, strict=True)) == {"arrival": 1, "departure": 6}


def test_filters_and_grouping_are_validated(db):
    with pytest.raises(ValueError):
        analysis.kpis(db, by=["stop_id; DROP TABLE archive_events"])
    with pytest.raises(ValueError):
        analysis.kpis(db, filters={"colour": "red"})


def test_delay_distribution_sums_to_one(db):
    dist = analysis.delay_distribution(db)
    assert dist.share.sum() == pytest.approx(1.0)
    assert dist.events.sum() == 5


def test_synthetic_flag(db, tmp_path):
    assert not analysis.is_synthetic(db)
    load(db, _parquet(tmp_path, [_row(9, 1)], name="synthetic_2025-01-08.parquet"), bounds=(0, 0, 20, 60))
    assert analysis.is_synthetic(db)
