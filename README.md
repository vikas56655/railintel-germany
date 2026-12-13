# RailIntel Germany

**Railway punctuality analytics for North Rhine-Westphalia: a tested DuckDB warehouse, a punctuality dashboard and a delay-risk model.**

[![Tests](https://github.com/vikas56655/railintel-germany/actions/workflows/ci.yml/badge.svg)](https://github.com/vikas56655/railintel-germany/actions/workflows/ci.yml)
![Python 3.11–3.13](https://img.shields.io/badge/python-3.11%E2%80%933.13-000000?style=flat-square&logo=python&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-000000?style=flat-square&logo=duckdb&logoColor=white)
![License: MIT](https://img.shields.io/badge/license-MIT-000000?style=flat-square)

RailIntel measures how punctual trains are at five major NRW stations: Dortmund, Essen, Duisburg, Düsseldorf and Köln. It covers delay distributions, cancellations, data coverage, how weather lines up with disruption, and whether delay risk can be predicted before departure. Every number can be traced back to a raw source file.

> **Status.** The full pipeline is built and tested end to end: ingestion, warehouse, analysis, dashboard and model. It currently runs on **synthetic demo data**, because the real Bahn-Vorhersage archive requires a Mobilithek account. **No real punctuality figures are published here yet.** Everything synthetic is labelled as such, in file names, in the dashboard and in the model report.

![Dashboard overview, running on synthetic demo data](docs/img/dashboard-overview.png)

## Try it in two minutes

```sh
git clone https://github.com/vikas56655/railintel-germany.git
cd railintel-germany
python -m venv .venv && source .venv/bin/activate
make install        # package + dev, ML and dashboard extras
make demo           # synthetic data → warehouse → weather → KPIs → model
make demo-dashboard # opens the Streamlit dashboard
```

`make test` runs the test suite and `make lint` runs Ruff.

## What it answers

| Question | Where |
|---|---|
| How punctual are arrivals and departures at each hub, by day, hour, weekday and train category? | `railintel/analysis.py`, dashboard tabs *Overview* and *When delays happen* |
| What share of scheduled stops is cancelled, and how much of the schedule is actually observed? | Coverage and cancellation KPIs |
| Do rain and wind gusts line up with worse punctuality? | `analysis.weather_impact`, dashboard tab *Weather* |
| Can delay risk be predicted from information available **before** departure? | `railintel/model.py`, dashboard tab *Delay-risk model* |

## Architecture

```mermaid
flowchart LR
  A[Bahn-Vorhersage<br/>daily Parquet] --> I[archive.py<br/>final-only, deduplicated]
  S[sample.py<br/>synthetic demo data] -.same schema.-> I
  B[DB Timetables API<br/>fchg XML] --> R[Raw snapshots<br/>+ SHA-256 manifests]
  C[Open-Meteo<br/>hourly archive] --> W[weather.py]
  I --> D[(DuckDB warehouse)]
  W --> D
  D --> H[stations.py<br/>stop → hub crosswalk]
  H --> K[analysis.py<br/>KPIs, distributions, weather]
  H --> M[model.py<br/>delay-risk models]
  K --> UI[Streamlit dashboard]
  M --> UI
```

| Component | File | What it does |
|---|---|---|
| Historical importer | [`railintel/archive.py`](railintel/archive.py) | Loads daily Bahn-Vorhersage Parquet into DuckDB. Keeps final updates only, deduplicates by event, safe to re-run |
| Stop → hub crosswalk | [`railintel/stations.py`](railintel/stations.py) | Archive stop IDs are not EVA numbers, so stops are matched to hubs by great-circle distance (600 m default) |
| Weather | [`railintel/weather.py`](railintel/weather.py) | Fetches hourly Open-Meteo reanalysis with provenance, and loads it idempotently into `weather_hourly` |
| Analysis | [`railintel/analysis.py`](railintel/analysis.py) | Punctuality, cancellation, coverage and delay percentiles by any combination of hub, category, day, hour and weekday |
| Delay-risk model | [`railintel/model.py`](railintel/model.py) | Baselines, logistic regression and gradient boosting on a time-ordered split; log loss, Brier, ROC/PR AUC and calibration |
| Dashboard | [`app/dashboard.py`](app/dashboard.py) | Filters by date, hub, category and event type; read-only access to the warehouse |
| Demo data | [`railintel/sample.py`](railintel/sample.py) | Deterministic synthetic data in the real archive's schema, so the pipeline runs without an account |
| Live snapshots | [`railintel/ingest.py`](railintel/ingest.py) | DB Timetables change feed (`fchg`) per station, raw XML plus SHA-256 manifest |
| Tests and CI | [`tests/`](tests) · [Actions](.github/workflows/ci.yml) | Unit and end-to-end tests on Python 3.11–3.13, Ruff, and a full `make demo` run on every push |

## How the numbers are kept honest

Rail data is easy to get subtly wrong, so these rules are built into the code and checked by tests:

- **Unknown is not on time.** An event with no observation counts as `unknown`, never as punctual or cancelled, and is reported as coverage.
- **6.0 minutes late is not punctual.** Punctual means strictly under 6 minutes; early counts as punctual.
- **Arrivals and departures are kept apart.** The grain is one scheduled arrival *or* departure per service at a station.
- **Final reports only.** Provisional updates are dropped; when a stop appears more than once, the latest update wins.
- **Idempotent loads.** Loading the same file twice changes nothing, and each load runs in a transaction that rolls back on failure. The same holds for weather.
- **Time zones.** Timestamps are stored in UTC and assigned to service days and hours in `Europe/Berlin`.
- **Provenance.** API responses are saved with retrieval time, parameters and a SHA-256 hash.
- **No leakage in the model.** Features are limited to what is known before departure (hub, category, hour, weekday); a test fails if a post-departure field is used. Train and test are split by service day, never shuffled.
- **Weather is an upper bound.** The weather model variant uses reanalysis for the scheduled hour, which a live system would not know in advance. It is reported separately and labelled as an upper bound.
- **Synthetic data cannot pass as real.** Demo files are named `synthetic_*`, and the dashboard and model report show a warning whenever they are loaded.

## Delay-risk model

Target: an observed departure from a pilot hub that is 6+ minutes late. Each model is compared with the overall base rate and a smoothed historical rate per hub × category × hour; a model that does not beat the historical rate adds nothing.

![Model tab, running on synthetic demo data](docs/img/dashboard-model.png)

`python -m railintel.model` writes `reports/model_report.json` and `reports/model_report.md`. On the synthetic data the models recover the structure that was built into the generator, which shows the pipeline works. It says nothing about real trains.

## KPI definitions

| KPI | Definition |
|---|---|
| Punctuality | Observed events less than 6 minutes late ÷ observed events (early counts as punctual) |
| Cancellation share | Confirmed cancellations ÷ scheduled events |
| Coverage | (Observed + cancelled) ÷ scheduled events; unknown events reported separately |
| Mean / median / 90th percentile delay | Observed minus scheduled time in minutes, observed events only |

The 6-minute threshold follows common German practice. This is a project metric, not a reproduction of Deutsche Bahn's official statistics. More in [`docs/metrics.md`](docs/metrics.md).

## Running on real data

1. Request the daily Parquet files from [Bahn-Vorhersage open data](https://bahnvorhersage.de/open-data/parsed-train-delays/) (Mobilithek account required) and put them in `data/raw/rail/`.
2. Fetch weather for the same period: `python -m railintel.weather 2025-01-01 2025-03-31`.
3. Run `make real`, then `make dashboard`.

Details and licensing notes are in [`docs/data_sources.md`](docs/data_sources.md). Source data is never committed to this repository.

## Project structure

```
railintel/   ingestion, crosswalk, analysis, model, synthetic data
app/         Streamlit dashboard
warehouse/   star schema for live timetable snapshots
config/      pilot station coordinates
docs/        KPI definitions, data sources, screenshots
tests/       unit and end-to-end tests (GitHub Actions)
```

## Roadmap

- [x] Warehouse schema with integrity constraints and daily KPI view
- [x] Historical Parquet importer (final-only, deduplicated, idempotent)
- [x] Live timetable-change snapshots with provenance manifests
- [x] Hourly weather acquisition and idempotent warehouse load
- [x] Distance-based stop → hub crosswalk
- [x] Analysis layer: KPIs by hub, category, day, hour, weekday; delay distribution; weather bands
- [x] Delay-risk models with time-based validation, baselines and calibration
- [x] Streamlit dashboard
- [x] Synthetic demo data and end-to-end CI
- [ ] Import the first months of real archive data and publish baseline KPIs
- [ ] Exact NRW boundary and EVA station mapping
- [ ] Forecast-based (not reanalysis) weather features
- [ ] Delay-propagation analysis along routes and a technical report

## Data sources

- [Bahn-Vorhersage open data](https://bahnvorhersage.de/open-data/parsed-train-delays/) (ODbL). Credit: Bahn-Vorhersage, Deutsche Bahn, Trainline, DELFI
- [DB API Marketplace](https://developers.deutschebahn.com/): Timetables API
- [Open-Meteo historical weather](https://open-meteo.com/en/docs/historical-weather-api)

Check each source's terms before collecting or redistributing data.

---

Independent portfolio project by [Vikas Singh](https://vikas56655.github.io). Not affiliated with Deutsche Bahn. Licensed under [MIT](LICENSE).
