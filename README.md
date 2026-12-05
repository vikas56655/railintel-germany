# RailIntel Germany

**Railway punctuality analytics for North Rhine-Westphalia, built on a tested DuckDB warehouse.**

[![Warehouse tests](https://github.com/vikas56655/railintel-germany/actions/workflows/ci.yml/badge.svg)](https://github.com/vikas56655/railintel-germany/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-000000?style=flat-square&logo=python&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-000000?style=flat-square&logo=duckdb&logoColor=white)
![License: MIT](https://img.shields.io/badge/license-MIT-000000?style=flat-square)

RailIntel measures how punctual trains are at major NRW stations. It covers delay distributions, cancellations, and how weather relates to disruption. It is designed so that every number can be traced back to a raw source file.

> **Status: work in progress.** The ingestion layer, warehouse schema and KPI definitions are implemented and tested. Real archive data has not been imported yet, so **this repository does not report any punctuality figures yet.**

---

## Questions it answers

- How punctual are arrivals and departures at Dortmund, Essen, Duisburg, Düsseldorf and Köln, by day and train category?
- What share of scheduled stops is cancelled, and how much of the schedule is actually covered by observations?
- Do wind, rain, snow or temperature line up with worse punctuality?
- Later: can delay risk be predicted from information available *before* departure?

## What's built

| Component | File | What it does |
|---|---|---|
| Historical importer | [`railintel/archive.py`](railintel/archive.py) | Loads daily Bahn-Vorhersage Parquet files into DuckDB. Keeps only final updates inside the pilot region, deduplicates by event, and can be re-run safely |
| Live snapshot client | [`railintel/ingest.py`](railintel/ingest.py) | Fetches DB Timetables change feeds (`fchg`) per station. Saves the raw XML plus a SHA-256 provenance manifest |
| Weather fetcher | [`railintel/weather.py`](railintel/weather.py) | Hourly temperature, precipitation, snowfall, wind and gusts per station from the Open-Meteo archive, with a raw response and a manifest |
| Warehouse schema | [`warehouse/schema.sql`](warehouse/schema.sql) | Star schema (`dim_station`, `fact_train_event`) with integrity checks and a `station_daily_kpis` view |
| KPI definitions | [`docs/metrics.md`](docs/metrics.md) | Exact definitions of punctuality, cancellation share, delay and coverage |
| Tests and CI | [`tests/`](tests) · [Actions](.github/workflows/ci.yml) | Pytest suite that runs on every push |

## Architecture

```mermaid
flowchart LR
  A[Bahn-Vorhersage<br/>daily Parquet] --> D
  B[DB Timetables API<br/>fchg XML] --> R[Raw snapshots<br/>+ SHA-256 manifests]
  C[Open-Meteo<br/>hourly archive] --> R
  R --> D[(DuckDB warehouse)]
  D --> K[KPI views<br/>station × day × event type]
  K -.planned.-> E[Dashboard & Power BI]
  K -.planned.-> M[Delay-risk models]
```

Raw data is never edited in place. Every transformation from the raw snapshots to the KPI views is SQL that you can read and test.

## How the numbers are kept honest

Rail data is easy to get subtly wrong, so these rules are built into the code and checked by the tests:

- **Unknown is not on time.** An event with no observation is counted as `unknown`. It is never treated as punctual or cancelled, and it is reported separately as coverage.
- **Arrivals and departures are kept apart.** The grain is one scheduled arrival *or* departure per service at a station.
- **Final reports only.** Provisional updates are dropped. When the same stop appears more than once, the latest update wins.
- **Idempotent loads.** Event IDs are a hash of trip, stop, sequence, direction and scheduled time. Loading the same file twice changes nothing, and each load runs in a transaction that rolls back if it fails.
- **Time zones.** Timestamps are stored in UTC and assigned to service days in `Europe/Berlin`.
- **Provenance.** Each API response is saved with its retrieval time, request parameters and a SHA-256 hash.
- **No secrets, no bundled data.** API credentials come from environment variables, HTTPS is enforced, and source data stays out of the repository.

## KPI definitions

| KPI | Definition |
|---|---|
| Observed punctuality | Observed events less than 6 minutes late ÷ observed events (early counts as punctual) |
| Known cancellation share | Confirmed cancellations ÷ scheduled events |
| Mean signed delay | Observed minus scheduled time in minutes, observed events only |
| Coverage | (Observed + cancelled) ÷ scheduled events; unknown events reported separately |

The 6-minute threshold follows common German practice. This is a project metric, not a reproduction of Deutsche Bahn's official statistics. More detail is in [`docs/metrics.md`](docs/metrics.md).

## Pilot scope

Five hubs, listed in [`config/pilot_stations.csv`](config/pilot_stations.csv): **Dortmund Hbf, Essen Hbf, Duisburg Hbf, Düsseldorf Hbf and Köln Hbf.**

The historical importer currently uses a coarse bounding box around the region. Exact station matching is on the roadmap.

## Quick start

```sh
git clone https://github.com/vikas56655/railintel-germany.git
cd railintel-germany
python -m venv .venv && source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest -q
```

Load data (see [`docs/data_sources.md`](docs/data_sources.md) for access and licensing):

```sh
# Historical rail archive → DuckDB (data/warehouse/railintel.duckdb)
python -m railintel.archive data/raw/rail/*.parquet

# Hourly weather for the pilot stations
python -m railintel.weather 2025-01-01 2025-01-07

# Live timetable changes for one station (requires DB API credentials)
export DB_TIMETABLES_BASE_URL=... DB_CLIENT_ID=... DB_API_KEY=...
python -m railintel.ingest 8000080   # Dortmund Hbf EVA number
```

## Project structure

```
railintel/       ingestion: archive importer, live snapshots, weather
warehouse/       DuckDB schema and KPI views
config/          pilot station coordinates
docs/            KPI definitions, data-source setup and licensing notes
tests/           pytest suite (run in GitHub Actions)
```

## Roadmap

- [x] Warehouse schema with integrity constraints and daily KPI view
- [x] Historical Parquet importer (final-only, deduplicated, idempotent)
- [x] Live timetable-change snapshots with provenance manifests
- [x] Hourly weather acquisition for pilot stations
- [x] CI test suite
- [ ] Import the first months of archive data and publish baseline KPIs
- [ ] Map archive stop IDs to EVA station IDs; exact NRW boundary
- [ ] Join weather to station-hours
- [ ] Dashboard (web + Power BI measures) and geospatial views
- [ ] Delay-risk models with time-based validation and uncertainty
- [ ] Delay-propagation analysis and technical report

## Data sources

- [Bahn-Vorhersage open data](https://bahnvorhersage.de/open-data/parsed-train-delays/) (ODbL). Credit: Bahn-Vorhersage, Deutsche Bahn, Trainline, DELFI
- [DB API Marketplace](https://developers.deutschebahn.com/): Timetables API
- [Open-Meteo historical weather](https://open-meteo.com/en/docs/historical-weather-api)
- [GTFS Germany](https://gtfs.de/) and [DWD Open Data](https://opendata.dwd.de/) are planned for schedules and weather validation

Check each source's terms before collecting or redistributing data.

---

Independent portfolio project by [Vikas Singh](https://vikas56655.github.io). Not affiliated with Deutsche Bahn. Licensed under [MIT](LICENSE).
