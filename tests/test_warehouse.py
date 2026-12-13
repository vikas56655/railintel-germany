from pathlib import Path

import duckdb


def test_unknown_not_counted_as_punctual():
    db = duckdb.connect()
    db.execute(Path("warehouse/schema.sql").read_text())
    db.execute("INSERT INTO dim_station VALUES ('1','Demo',NULL,NULL)")
    db.execute("""INSERT INTO fact_train_event VALUES
    ('a','1','x','arrival','2026-01-01 10:00:00+01','2026-01-01 10:05:00+01','observed',now()),
    ('b','1','y','arrival','2026-01-01 10:00:00+01',NULL,'unknown',now()),
    ('c','1','z','arrival','2026-01-01 10:00:00+01',NULL,'cancelled',now()),
    ('d','1','w','arrival','2026-01-01 10:00:00+01','2026-01-01 10:06:00+01','observed',now())""")
    assert db.execute(
        "SELECT scheduled_events, observed_events, unknown_events, observed_punctuality_rate FROM station_daily_kpis"
    ).fetchone() == (4, 2, 1, 0.5)
