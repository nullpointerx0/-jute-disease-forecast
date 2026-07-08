"""
prediction_dashboard — forecast + alerts + grower feedback UI
(docs/01_ARCHITECTURE.md). Reads forecasts/alerts/predictions.json; writes
feedback (via the Confirm / Not Found / Not Checked buttons below).
"""

import json
import os
import sys
from datetime import datetime

import altair as alt
import pandas as pd
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common.db import connection, init_db  # noqa: E402

st.set_page_config(page_title="Jute Disease Risk & Forecast", layout="wide")

PREDICTIONS_JSON = os.environ.get("PREDICTIONS_JSON_PATH", "/data/predictions.json")


@st.cache_data(ttl=60)
def load_forecasts():
    init_db()
    with connection() as conn:
        df = pd.read_sql_query("SELECT * FROM forecasts ORDER BY forecast_for ASC", conn)
    if not df.empty:
        df["forecast_for"] = pd.to_datetime(df["forecast_for"])
    return df


@st.cache_data(ttl=30)
def load_alerts():
    init_db()
    with connection() as conn:
        df = pd.read_sql_query(
            "SELECT * FROM alerts WHERE ml_mode != 'historical_proxy_bootstrap' "
            "ORDER BY created_at DESC LIMIT 200",
            conn,
        )
    return df


def insert_feedback(alert_id: int, action: str, outcome: str = ""):
    with connection() as conn:
        conn.execute(
            "INSERT INTO feedback (alert_id, farmer_action, observed_outcome, is_proxy_label) "
            "VALUES (?, ?, ?, 0)",
            (alert_id, action, outcome),
        )


st.title("Jute Disease Risk — Forecast & Alerts")
st.caption("Model 1 (LSTM microclimate forecaster) -> Model 2 (hybrid rules+ML disease risk engine). "
           "Rule thresholds are cited in services/risk_engine/crop_profiles.py.")

mode_note = ""
if os.path.exists(PREDICTIONS_JSON):
    try:
        with open(PREDICTIONS_JSON) as f:
            meta = json.load(f)
        mode_note = f"Forecast mode: **{meta.get('mode', 'unknown')}** (generated {meta.get('generated_at', '?')})"
    except (OSError, json.JSONDecodeError):
        pass
if mode_note:
    st.info(mode_note)

forecasts = load_forecasts()
if forecasts.empty:
    st.info("No forecasts yet — waiting on the forecaster (needs sensor_readings history first).")
else:
    st.subheader("48h microclimate forecast")
    has_band = forecasts["confidence_low"].notna().any()
    if has_band:
        base = alt.Chart(forecasts).encode(x="forecast_for:T")
        band = base.mark_area(opacity=0.2).encode(y="confidence_low:Q", y2="confidence_high:Q")
        line = base.mark_line(color="firebrick").encode(y=alt.Y("temp_forecast:Q", title="Temperature (degC)"))
        st.altair_chart((band + line).properties(height=300), use_container_width=True)
        st.caption("Shaded band = real MC-Dropout 95% interval (~50 stochastic passes). "
                   "No band is ever shown as a cosmetic +/-10% multiplier — see docs/06_FORECASTING_AND_ML.md.")
    else:
        st.line_chart(forecasts.set_index("forecast_for")[["temp_forecast"]])
        st.caption("No confidence band shown: forecaster is on a persistence fallback "
                   "(not enough history to train the LSTM yet) — omitted honestly rather than faked.")

    st.line_chart(forecasts.set_index("forecast_for")[["humidity_forecast", "pressure_forecast"]])
    st.line_chart(forecasts.set_index("forecast_for")[["soil_temp_forecast"]])

st.divider()
st.subheader("Alerts")

alerts = load_alerts()
if alerts.empty:
    st.success("No active disease-risk alerts.")
else:
    for _, row in alerts.iterrows():
        icon = "🟥" if row["risk_score"] and row["risk_score"] > 70 else "🟧"
        with st.container(border=True):
            st.markdown(f"{icon} **{row['alert_type'].replace('_', ' ').title()}** — "
                        f"risk score **{row['risk_score']:.0f}/100** "
                        f"(rule score {row['rule_score']:.0f}, mode: `{row['ml_mode']}`)")
            st.write(row["recommendation"])
            st.caption(f"Peak window: {row['peak_window_start']} -> {row['peak_window_end']} | "
                       f"alert #{row['id']} created {row['created_at']} | "
                       f"acknowledged: {'yes' if row['acknowledged'] else 'no'}")
            c1, c2, c3 = st.columns(3)
            if c1.button("Confirmed", key=f"confirm_{row['id']}"):
                insert_feedback(row["id"], "confirmed", "grower confirmed via dashboard")
                st.success("Feedback recorded: confirmed")
                st.cache_data.clear()
            if c2.button("Not found", key=f"notfound_{row['id']}"):
                insert_feedback(row["id"], "not_found", "grower checked, not found")
                st.success("Feedback recorded: not found")
                st.cache_data.clear()
            if c3.button("Not checked", key=f"notchecked_{row['id']}"):
                insert_feedback(row["id"], "not_checked", "")
                st.info("Feedback recorded: not checked (ignored by ML training)")
                st.cache_data.clear()

st.caption(
    "Feedback loop: confirmed/not_found responses retrain the GBM correction layer every "
    f"{os.environ.get('RETRAIN_INTERVAL_HOURS', 24)}h once >= "
    f"{os.environ.get('MIN_FEEDBACK_FOR_ML', 30)} labelled examples exist; below that the engine "
    "stays rules-only. For this demo, historical/proxy-derived labels (clearly flagged, excluded "
    "from the alert list above) bootstrap the mechanism — see docs/06_FORECASTING_AND_ML.md."
)
