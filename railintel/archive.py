"""Import Bahn-Vorhersage daily Parquet files into a separate historical mart."""

import argparse
from pathlib import Path

import duckdb

SQL = """
CREATE TABLE IF NOT EXISTS archive_events (
 event_id VARCHAR PRIMARY KEY, trip_id VARCHAR, stop_id VARCHAR,
 stop_sequence INTEGER, is_arrival BOOLEAN, scheduled_at TIMESTAMPTZ,
 reported_at TIMESTAMPTZ, updated_at TIMESTAMPTZ, is_cancelled BOOLEAN,
 category VARCHAR, latitude DOUBLE, longitude DOUBLE, source_file VARCHAR
);
CREATE OR REPLACE VIEW archive_daily_kpis AS
SELECT stop_id, category, is_arrival,
 CAST(scheduled_at AT TIME ZONE 'Europe/Berlin' AS DATE) AS local_date,
 count(*) AS archived_events,
 count(*) FILTER (WHERE is_cancelled) AS cancelled_events,
 count(*) FILTER (WHERE NOT is_cancelled AND reported_at IS NOT NULL) AS timed_events,
 avg(epoch(reported_at-scheduled_at)/60.0)
 FILTER (WHERE NOT is_cancelled) AS mean_delay_minutes,
 count(*) FILTER (WHERE NOT is_cancelled AND reported_at < scheduled_at + INTERVAL '6 minutes')::DOUBLE
 / nullif(count(*) FILTER (WHERE NOT is_cancelled AND reported_at IS NOT NULL),0) AS punctuality
FROM archive_events GROUP BY 1,2,3,4;
"""


def load(db, path: Path, bounds=(5.8, 50.2, 9.5, 52.6)):
    """Bounding box is a coarse NRW pilot, not an administrative boundary."""
    db.execute("SET TimeZone='UTC'")
    db.execute(SQL)
    db.execute(
        """CREATE OR REPLACE TEMP TABLE incoming AS
        SELECT sha256(concat_ws('|',trip_id::VARCHAR,stop_id::VARCHAR,
                 stop_sequence::VARCHAR,is_arrival::VARCHAR,time_schedule::VARCHAR)) AS event_id,
          trip_id::VARCHAR AS trip_id, stop_id::VARCHAR AS stop_id,
          stop_sequence, is_arrival, time_schedule::TIMESTAMPTZ AS scheduled_at,
          time_real::TIMESTAMPTZ AS reported_at, update_timestamp::TIMESTAMPTZ AS updated_at,
          is_cancelled, category, lat AS latitude, lon AS longitude, ? AS source_file
        FROM read_parquet(?)
        WHERE is_final IS TRUE AND lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?
          AND trip_id IS NOT NULL AND stop_id IS NOT NULL AND stop_sequence IS NOT NULL
          AND is_arrival IS NOT NULL AND time_schedule IS NOT NULL AND update_timestamp IS NOT NULL
          AND is_cancelled IS NOT NULL
        QUALIFY row_number() OVER (PARTITION BY event_id ORDER BY updated_at DESC,
            reported_at DESC NULLS LAST, is_cancelled DESC, category DESC NULLS LAST) = 1
        """,
        [path.name, str(path), bounds[0], bounds[2], bounds[1], bounds[3]],
    )
    db.execute("BEGIN")
    try:
        db.execute("""DELETE FROM archive_events a USING incoming i
            WHERE a.event_id=i.event_id AND i.updated_at>=a.updated_at""")
        db.execute("""INSERT INTO archive_events SELECT i.* FROM incoming i
            WHERE NOT EXISTS (SELECT 1 FROM archive_events a WHERE a.event_id=i.event_id)""")
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    return db.execute("SELECT count(*) FROM incoming").fetchone()[0]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--db", type=Path, default=Path("data/warehouse/railintel.duckdb"))
    args = p.parse_args()
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(args.db)) as db:
        for path in args.files:
            print(path, load(db, path), "eligible unique final events")


if __name__ == "__main__":
    main()
