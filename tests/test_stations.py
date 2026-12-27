"""Stop -> hub crosswalk: radius boundary, nearest hub, statuses and local time."""

import duckdb
import pytest

from railintel.archive import SQL
from railintel.stations import install_hubs

KM_PER_DEGREE_LAT = 111.195  # on the 6371 km sphere the crosswalk uses


@pytest.fixture
def db():
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    con.execute(SQL)
    return con


@pytest.fixture
def stations(tmp_path):
    """Two hubs 1 km apart, so a wide radius covers both."""
    path = tmp_path / "stations.csv"
    path.write_text(f"station_name,latitude,longitude\nSouth,51.0,7.0\nNorth,{51.0 + 1 / KM_PER_DEGREE_LAT},7.0\n")
    return path


def add_stop(db, stop_id, km_north, reported="2025-07-01 22:40:00+00", cancelled=False):
    db.execute(
        """INSERT INTO archive_events VALUES (?, 't', ?, 1, false, '2025-07-01 22:30:00+00',
        ?, '2025-07-01 23:00:00+00', ?, 'RE', ?, 7.0, 'test')""",
        [stop_id, stop_id, reported, cancelled, 51.0 + km_north / KM_PER_DEGREE_LAT],
    )


def test_radius_boundary(db, stations):
    add_stop(db, "inside", -0.59)
    add_stop(db, "outside", -0.61)
    install_hubs(db, stations, radius_km=0.6)
    assert db.execute("SELECT stop_id, hub FROM stop_hub").fetchall() == [("inside", "South")]


def test_overlapping_hubs_assign_each_stop_once_to_the_nearest(db, stations):
    add_stop(db, "near_south", 0.4)
    add_stop(db, "near_north", 0.6)
    install_hubs(db, stations, radius_km=2)
    rows = db.execute("SELECT stop_id, hub FROM stop_hub ORDER BY stop_id").fetchall()
    assert rows == [("near_north", "North"), ("near_south", "South")]


@pytest.mark.parametrize("radius", [0, -1])
def test_radius_must_be_positive(db, stations, radius):
    with pytest.raises(ValueError, match="positive"):
        install_hubs(db, stations, radius_km=radius)


def test_status_delay_and_berlin_service_day(db, stations):
    add_stop(db, "a_observed", 0)
    add_stop(db, "b_unknown", 0, reported=None)
    add_stop(db, "c_cancelled", 0, cancelled=True)
    install_hubs(db, stations)
    rows = db.execute("SELECT status, delay_minutes FROM hub_events ORDER BY stop_id").fetchall()
    assert rows == [("observed", 10.0), ("unknown", None), ("cancelled", None)]
    # 22:30 UTC in July is 00:30 the next day in Berlin.
    day, hour = db.execute("SELECT DISTINCT service_date::VARCHAR, local_hour FROM hub_events").fetchone()
    assert (day, hour) == ("2025-07-02", 0)
