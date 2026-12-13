import duckdb

from railintel.archive import load


def test_final_filter_and_idempotence(tmp_path):
    db = duckdb.connect()
    path = tmp_path / "day.parquet"
    db.execute("""CREATE TABLE sample AS SELECT 1::BIGINT trip_id, 10::BIGINT stop_id,
      1 stop_sequence, true is_arrival, TIMESTAMP '2025-01-01 10:00:00' time_schedule,
      TIMESTAMP '2025-01-01 10:05:00' time_real,
      TIMESTAMP '2025-01-01 10:06:00' update_timestamp, false is_cancelled,
      'RE' category, 51.5 lat, 7.4 lon, true is_final""")
    db.execute("INSERT INTO sample SELECT * REPLACE (false AS is_final, 2 AS trip_id) FROM sample")
    db.execute("COPY sample TO ? (FORMAT PARQUET)", [str(path)])
    assert load(db, path) == 1
    assert load(db, path) == 1
    assert db.execute("SELECT count(*) FROM archive_events").fetchone()[0] == 1
    assert db.execute("SELECT punctuality FROM archive_daily_kpis").fetchone()[0] == 1.0
