"""Delay-risk baseline: will a departure from a hub be 6+ minutes late?

Design choices, each one there to keep the evaluation honest:

* **Only information known before departure.** Features are hub, train
  category, local hour and weekday. Observed times, update timestamps and
  upstream delays are never used. ``FORBIDDEN_FEATURES`` is checked in tests.
* **Time-ordered split.** The model trains on earlier service days and is
  scored on later ones, never on a random shuffle of the same days.
* **Baselines first.** Every model is compared with the overall base rate and
  with a smoothed historical rate per hub × category × hour. A model that does
  not beat the historical rate adds nothing.
* **Probabilities, not just labels.** Log loss and Brier score are reported
  next to ROC AUC, plus a calibration table for the best model.
* **Weather is reported separately.** The weather variant uses reanalysis
  weather for the scheduled hour. A live system would only have a forecast,
  so that variant is an upper bound, labelled as such.

Target population: observed departures. Cancelled and unknown events are
excluded from the target and reported in the summary so the denominator is
visible.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder

from railintel.analysis import PUNCTUAL_MINUTES, is_synthetic, prepare

CATEGORICAL = ["hub", "category", "local_hour", "iso_weekday"]
WEATHER = ["precipitation", "wind_gusts_10m", "snowfall", "temperature_2m"]
FORBIDDEN_FEATURES = {"reported_at", "updated_at", "delay_minutes", "status", "is_cancelled", "time_real"}


def load_frame(db, with_weather: bool) -> pd.DataFrame:
    """Observed departures at hubs with the target and pre-departure features."""
    weather_cols = ", ".join(f"w.{c}" for c in WEATHER) if with_weather else ""
    join = "LEFT JOIN weather_hourly w ON w.hub = e.hub AND w.hour_utc = e.scheduled_hour_utc" if with_weather else ""
    frame = db.execute(
        f"""SELECT e.service_date, e.hub, e.category, e.local_hour, e.iso_weekday,
                   (e.delay_minutes >= {PUNCTUAL_MINUTES})::INTEGER AS late
                   {"," if with_weather else ""} {weather_cols}
            FROM hub_events e {join}
            WHERE e.event_type = 'departure' AND e.status = 'observed'
            ORDER BY e.scheduled_at"""
    ).df()
    for col in ("local_hour", "iso_weekday"):
        frame[col] = frame[col].astype(str)
    return frame


def time_split(frame: pd.DataFrame, test_share: float = 0.25) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split on whole service days: the last ``test_share`` of days is the test set."""
    if not 0 < test_share < 1:
        raise ValueError("test_share must be between 0 and 1")
    days = np.sort(frame["service_date"].unique())
    if len(days) < 4:
        raise ValueError("Need at least 4 service days for a time-based split")
    cutoff = days[int(len(days) * (1 - test_share))]
    return frame[frame["service_date"] < cutoff], frame[frame["service_date"] >= cutoff]


def _historical_rate(train: pd.DataFrame, test: pd.DataFrame, prior_weight: float = 20.0) -> np.ndarray:
    keys = ["hub", "category", "local_hour"]
    base = train["late"].mean()
    grouped = train.groupby(keys)["late"].agg(["sum", "count"]).reset_index()
    grouped["rate"] = (grouped["sum"] + prior_weight * base) / (grouped["count"] + prior_weight)
    merged = test[keys].merge(grouped[keys + ["rate"]], on=keys, how="left")
    return merged["rate"].fillna(base).to_numpy()


def _day(value) -> str:
    return pd.Timestamp(value).date().isoformat()


def _scores(y: np.ndarray, p: np.ndarray) -> dict:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return {
        "log_loss": float(log_loss(y, p, labels=[0, 1])),
        "brier": float(brier_score_loss(y, p)),
        "roc_auc": float(roc_auc_score(y, p)) if len(np.unique(y)) > 1 else None,
        "pr_auc": float(average_precision_score(y, p)) if len(np.unique(y)) > 1 else None,
    }


def _calibration(y: np.ndarray, p: np.ndarray, bins: int = 10) -> list[dict]:
    frame = pd.DataFrame({"y": y, "p": p})
    frame["bin"] = pd.qcut(frame["p"], q=bins, duplicates="drop")
    out = frame.groupby("bin", observed=True).agg(predicted=("p", "mean"), observed=("y", "mean"), n=("y", "size"))
    return [
        {"predicted": round(float(r.predicted), 4), "observed": round(float(r.observed), 4), "n": int(r.n)}
        for r in out.itertuples()
    ]


def evaluate(frame: pd.DataFrame, features: list[str], test_share: float = 0.25, seed: int = 0) -> dict:
    """Fit baselines and models on a time-ordered split and return metrics."""
    leaked = FORBIDDEN_FEATURES & set(features)
    if leaked:
        raise ValueError(f"Features known only after departure: {sorted(leaked)}")
    train, test = time_split(frame, test_share)
    y_train, y_test = train["late"].to_numpy(), test["late"].to_numpy()
    numeric = [f for f in features if f not in CATEGORICAL]
    categorical = [f for f in features if f in CATEGORICAL]

    encoder = ColumnTransformer(
        [("cat", OneHotEncoder(handle_unknown="ignore"), categorical)]
        + ([("num", "passthrough", numeric)] if numeric else [])
    )
    models = {
        "logistic_regression": make_pipeline(encoder, LogisticRegression(max_iter=2000)),
        "gradient_boosting": HistGradientBoostingClassifier(
            max_iter=300,
            learning_rate=0.05,
            max_leaf_nodes=31,
            l2_regularization=1.0,
            categorical_features="from_dtype",
            random_state=seed,
        ),
    }
    results = {
        "base_rate": _scores(y_test, np.full(len(y_test), y_train.mean())),
        "historical_rate": _scores(y_test, _historical_rate(train, test)),
    }
    predictions = {}
    for name, model in models.items():
        if name == "gradient_boosting":
            cats = {c: pd.CategoricalDtype(sorted(frame[c].unique())) for c in categorical}
            Xtr, Xte = train[features].astype(cats), test[features].astype(cats)
            model.fit(Xtr, y_train)
            p = model.predict_proba(Xte)[:, 1]
        else:
            model.fit(train[features], y_train)
            p = model.predict_proba(test[features])[:, 1]
        predictions[name] = p
        results[name] = _scores(y_test, p)
    best = min(predictions, key=lambda k: results[k]["log_loss"])
    return {
        "features": features,
        "train_days": [_day(train["service_date"].min()), _day(train["service_date"].max())],
        "test_days": [_day(test["service_date"].min()), _day(test["service_date"].max())],
        "train_rows": int(len(train)),
        "test_rows": int(len(test)),
        "late_rate_train": float(y_train.mean()),
        "late_rate_test": float(y_test.mean()),
        "metrics": results,
        "best_model": best,
        "calibration": _calibration(y_test, predictions[best]),
    }


def run(db, test_share: float = 0.25) -> dict:
    prepare(db)
    has_weather = (
        db.execute("SELECT count(*) FROM information_schema.tables WHERE table_name = 'weather_hourly'").fetchone()[0]
        > 0
    )
    counts = db.execute("SELECT status, count(*) FROM hub_events WHERE event_type = 'departure' GROUP BY 1").fetchall()
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "synthetic_data": is_synthetic(db),
        "target": f"observed departure at a pilot hub {PUNCTUAL_MINUTES}+ minutes late",
        "departures_by_status": {k: int(v) for k, v in counts},
        "variants": {"calendar": evaluate(load_frame(db, False), CATEGORICAL, test_share)},
    }
    if has_weather:
        frame = load_frame(db, True).dropna(subset=WEATHER)
        report["variants"]["calendar_plus_weather_upper_bound"] = evaluate(frame, CATEGORICAL + WEATHER, test_share)
    return report


def to_markdown(report: dict) -> str:
    lines = ["# Delay-risk model report", ""]
    if report["synthetic_data"]:
        lines += [
            "> **Synthetic demo data.** These numbers test the pipeline. They are not real Deutsche Bahn results.",
            "",
        ]
    lines += [f"Target: {report['target']}. Generated {report['generated_at']}.", ""]
    for name, v in report["variants"].items():
        lines += [
            f"## {name.replace('_', ' ').capitalize()}",
            "",
            f"Train {v['train_days'][0]} to {v['train_days'][1]} ({v['train_rows']:,} departures), "
            f"test {v['test_days'][0]} to {v['test_days'][1]} ({v['test_rows']:,}). "
            f"Late share in test: {v['late_rate_test']:.1%}.",
            "",
            "| Model | Log loss | Brier | ROC AUC | PR AUC |",
            "|---|---|---|---|---|",
        ]
        for model, m in v["metrics"].items():
            mark = " (best)" if model == v["best_model"] else ""
            auc = "–" if m["roc_auc"] is None else f"{m['roc_auc']:.3f}"
            pr = "–" if m["pr_auc"] is None else f"{m['pr_auc']:.3f}"
            lines.append(f"| {model}{mark} | {m['log_loss']:.4f} | {m['brier']:.4f} | {auc} | {pr} |")
        lines.append("")
    if "calendar_plus_weather_upper_bound" in report["variants"]:
        lines += [
            "The weather variant uses reanalysis weather for the scheduled hour, which a live system "
            "would not know in advance. Treat it as an upper bound on what forecasts could add.",
            "",
        ]
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description="Train and evaluate the delay-risk baseline")
    p.add_argument("--db", type=Path, default=Path("data/warehouse/railintel.duckdb"))
    p.add_argument("--out", type=Path, default=Path("reports"))
    p.add_argument("--test-share", type=float, default=0.25)
    args = p.parse_args()
    with duckdb.connect(str(args.db)) as db:
        report = run(db, args.test_share)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "model_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (args.out / "model_report.md").write_text(to_markdown(report), encoding="utf-8")
    print(to_markdown(report))


if __name__ == "__main__":
    main()
