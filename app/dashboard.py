"""RailIntel punctuality dashboard.

Run with:  streamlit run app/dashboard.py
Reads the DuckDB warehouse read-only. Set RAILINTEL_DB to use another file.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st

from railintel import analysis

DB_PATH = Path(os.environ.get("RAILINTEL_DB", "data/warehouse/railintel.duckdb"))
REPORT_PATH = Path(os.environ.get("RAILINTEL_REPORT", "reports/model_report.json"))
ACCENT = "#1f4e79"
HUB_COLORS = ["#1f4e79", "#2f8f83", "#d1913c", "#8c5aa8", "#c0504d"]

st.set_page_config(page_title="RailIntel Germany", layout="wide")


@st.cache_resource
def connect(path: str):
    db = duckdb.connect(path, read_only=True)
    analysis.prepare(db)
    return db


def pct(x) -> str:
    return "–" if x is None or pd.isna(x) else f"{x:.1%}"


def style(fig, height=320):
    fig.update_layout(
        height=height,
        margin=dict(l=10, r=10, t=40, b=10),
        legend_title_text="",
        font=dict(size=13),
        plot_bgcolor="white",
    )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="#e8ecf1")
    return fig


if not DB_PATH.exists():
    st.title("RailIntel Germany")
    st.error(
        f"No warehouse found at `{DB_PATH}`. Run `make demo` for synthetic data, "
        "or load real archive files as described in the README."
    )
    st.stop()

db = connect(str(DB_PATH))
st.title("RailIntel Germany")
st.caption("Railway punctuality at five NRW hubs: Dortmund, Essen, Duisburg, Düsseldorf and Köln")

if analysis.is_synthetic(db):
    st.warning(
        "**Synthetic demo data.** The figures below come from generated data that only "
        "tests the pipeline. They are not real Deutsche Bahn results.",
        icon="⚠️",
    )

bounds = db.execute("SELECT min(service_date), max(service_date) FROM hub_events").fetchone()
hubs = [r[0] for r in db.execute("SELECT DISTINCT hub FROM hub_events ORDER BY 1").fetchall()]
categories = [r[0] for r in db.execute("SELECT DISTINCT category FROM hub_events ORDER BY 1").fetchall()]

with st.sidebar:
    st.header("Filters")
    date_range = st.date_input("Service days", value=bounds, min_value=bounds[0], max_value=bounds[1])
    sel_hubs = st.multiselect("Hubs", hubs, default=hubs)
    sel_cats = st.multiselect("Train categories", categories, default=categories)
    event_type = st.radio("Event", ["departure", "arrival"], horizontal=True)
    st.caption(
        "Punctual = less than 6 minutes late; early counts as punctual. "
        "Unknown events are never counted as punctual. See docs/metrics.md."
    )

start, end = date_range if isinstance(date_range, (list, tuple)) and len(date_range) == 2 else (bounds[0], bounds[1])
filters = {"start": start, "end": end, "hub": sel_hubs, "category": sel_cats, "event_type": event_type}
if not sel_hubs or not sel_cats:
    st.info("Select at least one hub and one category.")
    st.stop()

tab_overview, tab_patterns, tab_weather, tab_model = st.tabs(
    ["Overview", "When delays happen", "Weather", "Delay-risk model"]
)

with tab_overview:
    total = analysis.kpis(db, filters=filters).iloc[0]
    c = st.columns(5)
    c[0].metric("Punctuality", pct(total.punctuality))
    c[1].metric("Mean delay", f"{total.mean_delay_minutes:.1f} min")
    c[2].metric("90th percentile delay", f"{total.p90_delay_minutes:.0f} min")
    c[3].metric("Cancelled", pct(total.cancellation_share))
    c[4].metric("Coverage", pct(total.coverage), help="Observed or cancelled ÷ scheduled")
    st.caption(
        f"{int(total.scheduled_events):,} scheduled {event_type}s, {int(total.unknown_events):,} with no observation."
    )

    left, right = st.columns([3, 2])
    daily = analysis.kpis(db, by=["service_date", "hub"], filters=filters)
    daily = daily[daily.observed_events >= 20].sort_values("service_date")  # drop near-empty edge days
    daily["punctual"] = daily.punctuality * daily.observed_events
    grouped = daily.groupby("hub")
    roll = lambda col: grouped[col].transform(lambda x: x.rolling(7, min_periods=4).sum())  # noqa: E731
    rolled = daily.assign(rolling=roll("punctual") / roll("observed_events"))
    fig = px.line(
        rolled.dropna(subset=["rolling"]),
        x="service_date",
        y="rolling",
        color="hub",
        color_discrete_sequence=HUB_COLORS,
        title="Punctuality by hub, 7-day rolling",
    )
    fig.update_yaxes(tickformat=".0%", title=None)
    fig.update_xaxes(title=None)
    left.plotly_chart(style(fig), use_container_width=True)

    by_hub = analysis.kpis(db, by=["hub"], filters=filters).sort_values("punctuality")
    fig = px.bar(
        by_hub,
        x="punctuality",
        y="hub",
        orientation="h",
        text=by_hub.punctuality.map(pct),
        title="Punctuality by hub",
        color_discrete_sequence=[ACCENT],
    )
    fig.update_xaxes(tickformat=".0%", title=None, range=[0, 1])
    fig.update_yaxes(title=None)
    right.plotly_chart(style(fig), use_container_width=True)

    dist = analysis.delay_distribution(db, filters=filters)
    dist["band"] = pd.cut(
        dist.delay_minute, [-99, 5, 15, 30, 999], labels=["< 6 min (punctual)", "6–15 min", "16–30 min", "> 30 min"]
    )
    fig = px.bar(
        dist,
        x="delay_minute",
        y="share",
        color="band",
        color_discrete_sequence=["#2f8f83", "#d1913c", "#c0504d", "#7a1f1d"],
        title="Delay distribution (observed events, last bar = 60+ min)",
    )
    fig.update_yaxes(tickformat=".0%", title=None)
    fig.update_xaxes(title="Minutes late")
    st.plotly_chart(style(fig, 300), use_container_width=True)

with tab_patterns:
    left, right = st.columns(2)
    hourly = analysis.kpis(db, by=["local_hour"], filters=filters)
    fig = px.line(
        hourly,
        x="local_hour",
        y="punctuality",
        markers=True,
        title="Punctuality by hour of day (local time)",
        color_discrete_sequence=[ACCENT],
    )
    fig.update_yaxes(tickformat=".0%", title=None)
    fig.update_xaxes(title="Hour", dtick=2)
    left.plotly_chart(style(fig), use_container_width=True)

    weekday = analysis.kpis(db, by=["iso_weekday"], filters=filters)
    weekday["day"] = weekday.iso_weekday.map(dict(enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], 1)))
    fig = px.bar(
        weekday,
        x="day",
        y="punctuality",
        title="Punctuality by weekday",
        color_discrete_sequence=[ACCENT],
        text=weekday.punctuality.map(pct),
    )
    fig.update_yaxes(tickformat=".0%", title=None, range=[0, 1])
    fig.update_xaxes(title=None)
    right.plotly_chart(style(fig), use_container_width=True)

    cat = analysis.kpis(db, by=["category"], filters=filters).sort_values("punctuality")
    fig = px.bar(
        cat,
        x="category",
        y=["punctuality"],
        title="Punctuality by train category",
        color_discrete_sequence=[ACCENT],
        text=cat.punctuality.map(pct),
    )
    fig.update_yaxes(tickformat=".0%", title=None, range=[0, 1])
    fig.update_xaxes(title=None)
    fig.update_layout(showlegend=False)
    st.plotly_chart(style(fig, 300), use_container_width=True)

with tab_weather:
    has_weather = db.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = 'weather_hourly'"
    ).fetchone()[0]
    if not has_weather:
        st.info("No weather loaded. Run `python -m railintel.weather --load ...` first.")
    else:
        st.caption(
            "Hourly reanalysis weather at each hub, matched to the scheduled hour. This shows association, not cause."
        )
        impact = analysis.weather_impact(db, filters=filters)
        impact["label"] = impact.band.str[2:].str.replace(" (", "<br>(", regex=False)
        left, right = st.columns(2)
        for col, factor, title in (
            (left, "rain", "Punctuality by rainfall"),
            (right, "gusts", "Punctuality by wind gusts"),
        ):
            part = impact[impact.factor == factor]
            fig = px.bar(
                part,
                x="label",
                y="punctuality",
                title=title,
                color_discrete_sequence=[ACCENT],
                text=part.punctuality.map(pct),
                hover_data=["observed_events", "cancellation_share"],
            )
            fig.update_yaxes(tickformat=".0%", title=None, range=[0, 1])
            fig.update_xaxes(title=None)
            col.plotly_chart(style(fig), use_container_width=True)

with tab_model:
    if not REPORT_PATH.exists():
        st.info("No model report yet. Run `python -m railintel.model`.")
    else:
        report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
        if report.get("synthetic_data"):
            st.warning("Model trained on synthetic demo data.", icon="⚠️")
        st.markdown(
            f"**Target:** {report['target']}. Trained on earlier days, scored on later days. "
            "Lower log loss and Brier score are better."
        )
        for name, v in report["variants"].items():
            st.subheader(name.replace("_", " ").capitalize())
            st.caption(
                f"Train {v['train_days'][0]} → {v['train_days'][1]} ({v['train_rows']:,}) · "
                f"Test {v['test_days'][0]} → {v['test_days'][1]} ({v['test_rows']:,}) · "
                f"Late share in test {v['late_rate_test']:.1%}"
            )
            table = pd.DataFrame(v["metrics"]).T.rename_axis("model").reset_index()
            st.dataframe(table.style.format(precision=4), hide_index=True, use_container_width=True)
            cal = pd.DataFrame(v["calibration"])
            fig = px.scatter(
                cal,
                x="predicted",
                y="observed",
                size="n",
                title=f"Calibration: {v['best_model'].replace('_', ' ')}",
                color_discrete_sequence=[ACCENT],
            )
            fig.add_shape(type="line", x0=0, y0=0, x1=1, y1=1, line=dict(dash="dot", color="#9aa3ad"))
            fig.update_xaxes(tickformat=".0%", range=[0, max(cal.predicted.max(), cal.observed.max()) + 0.05])
            fig.update_yaxes(tickformat=".0%", range=[0, max(cal.predicted.max(), cal.observed.max()) + 0.05])
            st.plotly_chart(style(fig, 320), use_container_width=True)
        if "calendar_plus_weather_upper_bound" in report["variants"]:
            st.caption(
                "The weather variant uses weather a live system would not know in advance, "
                "so it is an upper bound on what forecasts could add."
            )
