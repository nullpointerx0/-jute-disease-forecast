"""
recorder_dashboard — history/metrics UI (docs/01_ARCHITECTURE.md).
Reads sensor_readings only; writes nothing (per the architecture table).
"""

import os
import sys

import pandas as pd
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common.db import connection, init_db  # noqa: E402

st.set_page_config(page_title="Jute Field Recorder", layout="wide")


@st.cache_data(ttl=60)
def load_readings():
    init_db()
    with connection() as conn:
        df = pd.read_sql_query("SELECT * FROM sensor_readings ORDER BY timestamp ASC", conn)
    if not df.empty:
        df["dt"] = pd.to_datetime(df["timestamp"], unit="s")
    return df


st.title("Jute Field Recorder — Sensor History")
st.caption("Barrackpore, West Bengal (22.76N, 88.37E) — ESP-NOW sensor node(s) via ESP32 gateway, "
           "plus real historical Open-Meteo seed data (node_id = SEED_BARRACKPORE).")

df = load_readings()

if df.empty:
    st.info("No sensor_readings yet. Waiting on seed_weather / collector / live sensor node(s).")
    st.stop()

nodes = sorted(df["node_id"].dropna().unique().tolist())
selected_nodes = st.sidebar.multiselect("Nodes", nodes, default=nodes)
df = df[df["node_id"].isin(selected_nodes)] if selected_nodes else df

latest = df.iloc[-1]
cols = st.columns(6)
cols[0].metric("Air temp (degC)", f"{latest['temperature']:.1f}" if pd.notna(latest["temperature"]) else "—")
cols[1].metric("Humidity (%)", f"{latest['humidity']:.1f}" if pd.notna(latest["humidity"]) else "—")
cols[2].metric("Soil temp (degC)", f"{latest['soil_temp']:.1f}" if pd.notna(latest["soil_temp"]) else "—")
cols[3].metric("Soil moisture (%)", f"{latest['soil_moisture_pct']:.1f}" if pd.notna(latest["soil_moisture_pct"]) else "—")
cols[4].metric("UV index", f"{latest['uv_index']:.1f}" if "uv_index" in latest and pd.notna(latest["uv_index"]) else "—")
cols[5].metric("Leaf-wetness hrs (12h)", f"{latest['leaf_wetness_hours']:.1f}" if pd.notna(latest["leaf_wetness_hours"]) else "—")

st.subheader("Air temperature & humidity")
st.line_chart(df.set_index("dt")[["temperature", "humidity"]])

st.subheader("Soil temperature (DS18B20) & calibrated soil moisture — stem-rot drivers")
st.line_chart(df.set_index("dt")[["soil_temp", "soil_moisture_pct"]])
st.caption("Stem rot (Macrophomina phaseolina) risk rises with HOT soil + LOW moisture — "
           "the opposite of a typical foliar-fungus rule. See docs/05_DISEASE_MODELS.md.")

st.subheader("Leaf-wetness hours (rolling 12h) — anthracnose driver")
st.line_chart(df.set_index("dt")[["leaf_wetness_hours"]])

st.subheader("UV index (GUVA-S12SD, calibrated) & battery")
st.caption("Logged for visibility only — no disease model in this build uses UV; "
           "see docs/05_DISEASE_MODELS.md and CONTRIBUTING.md.")
if "uv_index" in df.columns:
    st.line_chart(df.set_index("dt")[["uv_index"]])
if "battery" in df.columns:
    st.line_chart(df.set_index("dt")[["battery"]])

with st.expander("Solar-tracking telemetry (pan/tilt servos + LDR quadrant) — demo feature, not disease-relevant"):
    tracker_cols = [c for c in ["pan", "tilt"] if c in df.columns]
    if tracker_cols:
        st.line_chart(df.set_index("dt")[tracker_cols])
    ldr_cols = [c for c in ["ldr_tl", "ldr_tr", "ldr_bl", "ldr_br"] if c in df.columns]
    if ldr_cols:
        st.caption("Raw LDR ADC readings — only refreshed periodically; see firmware/sensor/sensor.ino "
                   "(the ESP32's ADC2 pins are unreadable while the WiFi/ESP-NOW radio is running, so "
                   "these are read in brief bursts, not continuously).")
        st.line_chart(df.set_index("dt")[ldr_cols])

with st.expander("Raw readings (most recent 500)"):
    st.dataframe(df.tail(500).sort_values("dt", ascending=False), use_container_width=True)

st.caption(f"{len(df)} readings across {df['dt'].min()} to {df['dt'].max()} for nodes: {', '.join(nodes)}")
