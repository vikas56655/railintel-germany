"""Weather acquisition and load: guards, provenance and UTC handling, without touching the network."""

import hashlib
import json

import duckdb
import pytest

from railintel import weather

STATION = {"station_name": "Dortmund Hbf", "latitude": "51.5178", "longitude": "7.4593"}


def _payload(**overrides):
    hourly = {"time": ["2025-01-01T00:00", "2025-01-01T01:00"]}
    hourly |= {field: [1.5, None] for field in weather.FIELDS}
    hourly |= overrides
    return {"hourly": hourly, "hourly_units": {"precipitation": "mm"}}


class FakeResponse:
    def __init__(self, payload):
        self.content = json.dumps(payload).encode()

    def raise_for_status(self):
        pass

    def json(self):
        return json.loads(self.content)


@pytest.fixture
def api(monkeypatch):
    """Serve ``state["payload"]`` and record the parameters of every request."""
    state = {"payload": _payload(), "calls": []}

    def fake_get(url, params, **kwargs):
        state["calls"].append(params)
        return FakeResponse(state["payload"])

    monkeypatch.setattr(weather.requests, "get", fake_get)
    return state


def test_reversed_dates_are_rejected_before_any_request(api, tmp_path):
    with pytest.raises(ValueError, match="must not be after end"):
        weather.fetch(STATION, "2025-01-02", "2025-01-01", tmp_path)
    assert api["calls"] == []


def test_single_day_range_is_allowed(api, tmp_path):
    weather.fetch(STATION, "2025-01-01", "2025-01-01", tmp_path)
    assert api["calls"][0]["start_date"] == api["calls"][0]["end_date"] == "2025-01-01"
    assert api["calls"][0]["timezone"] == "UTC"


@pytest.mark.parametrize("broken", [{"time": []}, {"precipitation": [0.0]}])
def test_incomplete_response_writes_nothing(api, tmp_path, broken):
    api["payload"] = _payload(**broken)
    with pytest.raises(ValueError, match="Incomplete"):
        weather.fetch(STATION, "2025-01-01", "2025-01-01", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_manifest_hash_matches_raw_response(api, tmp_path):
    folder = weather.fetch(STATION, "2025-01-01", "2025-01-01", tmp_path)
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["sha256"] == hashlib.sha256((folder / "response.json").read_bytes()).hexdigest()
    assert manifest["units"] == {"precipitation": "mm"}


def test_fetched_csv_loads_as_utc_and_keeps_missing_values_null(api, tmp_path):
    folder = weather.fetch(STATION, "2025-01-01", "2025-01-01", tmp_path)
    with duckdb.connect() as db:
        # A non-UTC session must not shift the stored hours.
        db.execute("SET TimeZone='Europe/Berlin'")
        assert weather.load_csv(db, [folder / "hourly.csv"]) == 2
        rows = db.execute(
            "SELECT hub, epoch(hour_utc)::BIGINT, precipitation FROM weather_hourly ORDER BY hour_utc"
        ).fetchall()
    assert rows == [("Dortmund Hbf", 1735689600, 1.5), ("Dortmund Hbf", 1735693200, None)]


def test_reload_replaces_revised_values(api, tmp_path):
    first = weather.fetch(STATION, "2025-01-01", "2025-01-01", tmp_path)
    api["payload"] = _payload(precipitation=[4.0, 0.0])
    second = weather.fetch(STATION, "2025-01-01", "2025-01-01", tmp_path)
    with duckdb.connect() as db:
        weather.load_csv(db, [first / "hourly.csv", second / "hourly.csv"])
        rows = db.execute("SELECT precipitation FROM weather_hourly ORDER BY hour_utc").fetchall()
    assert rows == [(4.0,), (0.0,)]
