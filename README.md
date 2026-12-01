# RailIntel Germany

Railway performance intelligence and decision support for German public transport.

**Status:** historical ingestion and weather adapters implemented; real archive import and CI validation pending. No live data or validated model results yet.

## Objectives
- Measure station-level punctuality, cancellations and delay distributions.
- Build a reproducible dimensional warehouse and SQL KPI layer.
- Explore delay propagation, weather associations and predictive risk with temporal validation.
- Deliver an interactive BI dashboard and documented Power BI measures.

## Initial scope
NRW stations: Dortmund, Essen, Duisburg, Düsseldorf and Köln. Station event is the analytical grain; arrivals and departures are distinct. Missing observations must never be treated as on-time or cancelled.

## Architecture
Source adapters → immutable raw snapshots → validated events → DuckDB analytical marts → BI dashboard. Python, SQL, Parquet and GitHub Actions form the local-first foundation. PostgreSQL, dbt, maps and predictive models are planned extensions.

## Sources
- [DB API Marketplace](https://developers.deutschebahn.com/)
- [GTFS Germany](https://gtfs.de/)
- [DWD Open Data](https://opendata.dwd.de/)

Live access, retention and redistribution terms must be verified before collection. No secrets or proprietary data belong in this repository.

## Local setup

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest -q
```

Phase 2 provides a historical Parquet importer, a regional analytical mart, hourly weather acquisition and provenance manifests. See [data source setup](docs/data_sources.md) for access, licensing and commands. The historical mart is separate from the live EVA-based schema until station identifiers are reconciled.

## Roadmap
- [ ] Ingestion and provenance
- [ ] Dimensional warehouse and KPI tests
- [ ] Executive dashboard and geospatial views
- [ ] Temporal prediction benchmarks and uncertainty
- [ ] Network simulation and technical report

Independent portfolio project; not affiliated with Deutsche Bahn.
