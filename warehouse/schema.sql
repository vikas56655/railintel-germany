CREATE TABLE IF NOT EXISTS dim_station (
    station_eva VARCHAR PRIMARY KEY, station_name VARCHAR NOT NULL,
    latitude DOUBLE, longitude DOUBLE
);
CREATE TABLE IF NOT EXISTS fact_train_event (
    event_id VARCHAR PRIMARY KEY,
    station_eva VARCHAR NOT NULL REFERENCES dim_station(station_eva),
    service_id VARCHAR NOT NULL,
    event_type VARCHAR NOT NULL CHECK (event_type IN ('arrival','departure')),
    scheduled_at TIMESTAMPTZ NOT NULL,
    observed_at TIMESTAMPTZ,
    status VARCHAR NOT NULL CHECK (status IN ('observed','cancelled','unknown')),
    collected_at TIMESTAMPTZ NOT NULL,
    CHECK (status <> 'observed' OR observed_at IS NOT NULL)
);
CREATE OR REPLACE VIEW station_daily_kpis AS
SELECT station_eva, CAST(scheduled_at AT TIME ZONE 'Europe/Berlin' AS DATE) AS service_date,
 event_type, COUNT(*) AS scheduled_events,
 COUNT(*) FILTER (WHERE status='observed') AS observed_events,
 COUNT(*) FILTER (WHERE status='cancelled') AS cancelled_events,
 COUNT(*) FILTER (WHERE status='unknown') AS unknown_events,
 AVG(EXTRACT(EPOCH FROM (observed_at-scheduled_at))/60.0)
   FILTER (WHERE status='observed') AS mean_delay_minutes,
 COUNT(*) FILTER (WHERE status='observed' AND observed_at < scheduled_at + INTERVAL '6 minutes')::DOUBLE
 / NULLIF(COUNT(*) FILTER (WHERE status='observed'),0) AS observed_punctuality_rate,
 COUNT(*) FILTER (WHERE status='cancelled')::DOUBLE / NULLIF(COUNT(*),0) AS known_cancellation_share
FROM fact_train_event GROUP BY 1,2,3;
