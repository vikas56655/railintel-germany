"""End-to-end: synthetic data -> warehouse -> weather -> analysis -> model."""

import duckdb
import pytest

from railintel import analysis, model, sample
from railintel.archive import load
from railintel.weather import load_csv


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory):
    out = tmp_path_factory.mktemp("sample")
    files = sample.generate(out, days=12, seed=3)
    db = duckdb.connect()
    for path in files["rail_files"]:
        load(db, path)
    load_csv(db, files["weather_files"])
    analysis.prepare(db)
    return db, files


def test_generator_is_deterministic(tmp_path):
    a = sample.generate(tmp_path / "a", days=2, seed=11)
    b = sample.generate(tmp_path / "b", days=2, seed=11)
    assert a["events"] == b["events"]
    assert all(p.read_bytes() == q.read_bytes() for p, q in zip(a["rail_files"], b["rail_files"], strict=True))


def test_synthetic_files_are_labelled(warehouse):
    db, files = warehouse
    assert all(p.name.startswith(sample.SYNTHETIC_PREFIX) for p in files["rail_files"])
    assert analysis.is_synthetic(db)


def test_provisional_and_out_of_area_rows_are_dropped(warehouse):
    db, _ = warehouse
    assert db.execute("SELECT count(DISTINCT hub) FROM hub_events").fetchone()[0] == 5
    # Off-hub stops are loaded into the archive but never reach the hub view.
    assert (
        db.execute(
            "SELECT count(*) FROM archive_events WHERE stop_id NOT IN (SELECT stop_id FROM stop_hub)"
        ).fetchone()[0]
        > 0
    )


def test_weather_load_is_idempotent(warehouse):
    db, files = warehouse
    before = db.execute("SELECT count(*) FROM weather_hourly").fetchone()[0]
    load_csv(db, files["weather_files"])
    assert db.execute("SELECT count(*) FROM weather_hourly").fetchone()[0] == before


def test_weather_joins_every_hub_event(warehouse):
    db, _ = warehouse
    unmatched = db.execute("""SELECT count(*) FROM hub_events e LEFT JOIN weather_hourly w
        ON w.hub = e.hub AND w.hour_utc = e.scheduled_hour_utc WHERE w.hub IS NULL""").fetchone()[0]
    assert unmatched == 0
    impact = analysis.weather_impact(db)
    assert set(impact.factor) == {"rain", "gusts"}


def test_time_split_never_overlaps(warehouse):
    db, _ = warehouse
    frame = model.load_frame(db, with_weather=False)
    train, test = model.time_split(frame, 0.25)
    assert train.service_date.max() < test.service_date.min()
    assert len(train) + len(test) == len(frame)


def test_model_refuses_post_departure_features(warehouse):
    db, _ = warehouse
    frame = model.load_frame(db, with_weather=False)
    with pytest.raises(ValueError, match="after departure"):
        model.evaluate(frame, model.CATEGORICAL + ["delay_minutes"])


def test_model_report_beats_base_rate_and_is_marked_synthetic(warehouse):
    db, _ = warehouse
    report = model.run(db)
    assert report["synthetic_data"] is True
    calendar = report["variants"]["calendar"]
    best = calendar["metrics"][calendar["best_model"]]
    assert best["log_loss"] < calendar["metrics"]["base_rate"]["log_loss"]
    assert "Synthetic demo data" in model.to_markdown(report)
