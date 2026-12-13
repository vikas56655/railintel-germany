PY ?= python
DB ?= data/warehouse/railintel.duckdb
REPORTS ?= reports
DEMO_DB ?= data/warehouse/demo.duckdb
DEMO_REPORTS ?= reports/demo

.PHONY: install test lint demo dashboard demo-dashboard real clean-demo

install:
	$(PY) -m pip install -e '.[dev,ml,app]'

test:
	$(PY) -m pytest -q

lint:
	ruff check . && ruff format --check .

## Full pipeline on SYNTHETIC data (no account needed)
demo: clean-demo
	$(PY) -m railintel.sample --out data/raw/sample --days 60
	$(PY) -m railintel.archive data/raw/sample/rail/*.parquet --db $(DEMO_DB) > /dev/null
	$(PY) -m railintel.weather --load data/raw/sample/weather/*/*.csv --db $(DEMO_DB)
	$(PY) -m railintel.analysis --db $(DEMO_DB)
	$(PY) -m railintel.model --db $(DEMO_DB) --out $(DEMO_REPORTS) > /dev/null
	@echo "Demo ready. Run: make demo-dashboard"

demo-dashboard:
	RAILINTEL_DB=$(DEMO_DB) RAILINTEL_REPORT=$(DEMO_REPORTS)/model_report.json streamlit run app/dashboard.py

## Real data: put Bahn-Vorhersage Parquet files in data/raw/rail/ and weather CSVs in data/raw/weather/
real:
	$(PY) -m railintel.archive data/raw/rail/*.parquet --db $(DB)
	$(PY) -m railintel.weather --load data/raw/weather/*/*/hourly.csv --db $(DB)
	$(PY) -m railintel.analysis --db $(DB)
	$(PY) -m railintel.model --db $(DB) --out $(REPORTS)

dashboard:
	RAILINTEL_DB=$(DB) RAILINTEL_REPORT=$(REPORTS)/model_report.json streamlit run app/dashboard.py

clean-demo:
	rm -rf data/raw/sample $(DEMO_DB) $(DEMO_REPORTS)
