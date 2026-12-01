# Phase 2 — historical data acquisition

## Railway archive
Request daily Parquet data from https://bahnvorhersage.de/open-data/parsed-train-delays/ (Mobilithek account required). Extract daily files locally into data/raw/rail/. Source license: ODbL; credit Bahn-Vorhersage, Deutsche Bahn, Trainline and DELFI. Do not publish extracted databases without checking redistribution obligations.

Run from repository root:
```sh
python -m railintel.archive data/raw/rail/*.parquet
python -m railintel.weather 2025-01-01 2025-01-07
```

Archive timestamps are UTC. Only final updates are imported; these are the provider's final reported times, not independently verified actual arrivals. Archive stop IDs are not assumed to be EVA IDs. The bounding box is a coarse pilot region including areas outside NRW; station crosswalk and exact boundary filtering remain future work. Source gaps mean archived-event shares are not network-wide rates. No source data is bundled.

Weather: https://open-meteo.com/en/docs/historical-weather-api (check current non-commercial terms and attribution). Pilot coordinates are approximate reference points. Raw response and provenance manifest are saved; CSV timestamps are UTC. Reanalysis is for retrospective analysis, not a feature known at prediction time. Weather-to-stop mapping and warehouse join remain pending.
