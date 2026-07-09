"""
recorder_dashboard — history/metrics UI (docs/01_ARCHITECTURE.md).
Reads sensor_readings only; writes nothing (per the architecture table).

Season Setup: also renders a "Season Setup" sidebar form that writes to
season_config. This is the only write performed by this dashboard, and is
used by the yield engine (daily_stress_runner) and the prediction dashboard's
Yield Forecast & Season Health section.
"""

import os
import sys
from datetime import date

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


# --------------------------------------------------------------------------- #
# Season Setup helpers
# --------------------------------------------------------------------------- #

def load_active_season() -> dict | None:
    """
    Load the currently active season_config row from the database.

    Returns:
        Dict with season config fields, or None if no active season is configured.
    """
    try:
        with connection() as conn:
            row = conn.execute(
                "SELECT * FROM season_config WHERE is_active = 1 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row:
                return dict(row)
    except Exception:
        pass
    return None


def save_season_config(
    sowing_date: str,
    seed_variety: str,
    field_area_hectares: float,
    irrigation_type: str,
) -> None:
    """
    Deactivate all existing season_config rows, then insert a new active row.

    Args:
        sowing_date: ISO format date string, e.g. "2024-04-15".
        seed_variety: Variety name string, e.g. "JRO-204".
        field_area_hectares: Float field area in hectares.
        irrigation_type: One of "rainfed", "canal", "drip".

    Returns:
        None. Raises on DB error (caller handles).
    """
    with connection() as conn:
        conn.execute("UPDATE season_config SET is_active = 0")
        conn.execute(
            """
            INSERT INTO season_config
                (sowing_date, seed_variety, field_area_hectares, irrigation_type, is_active)
            VALUES (?, ?, ?, ?, 1)
            """,
            (sowing_date, seed_variety, field_area_hectares, irrigation_type),
        )


# --------------------------------------------------------------------------- #
# Season Setup sidebar — rendered before main content so it is always visible
# --------------------------------------------------------------------------- #

VARIETIES = ["JRO-204", "JRO-8432", "JRC-212"]
IRRIGATION_TYPES = ["rainfed", "canal", "drip"]

with st.sidebar.expander("🌱 Season Setup", expanded=False):
    st.markdown("**Configure the active growing season.**")
    st.caption(
        "Saves sowing date and variety so the yield engine can track "
        "growth stage and accumulate stress events."
    )

    active = load_active_season()

    with st.form("season_setup_form"):
        default_date = date.today()
        if active:
            try:
                default_date = date.fromisoformat(active["sowing_date"])
            except (ValueError, KeyError):
                pass

        sowing_input = st.date_input(
            "Sowing Date",
            value=default_date,
            help="Date seeds were sown in the field",
        )
        variety_input = st.selectbox(
            "Seed Variety",
            VARIETIES,
            index=VARIETIES.index(active["seed_variety"]) if active and active.get("seed_variety") in VARIETIES else 0,
        )
        area_input = st.number_input(
            "Field Area (hectares)",
            min_value=0.1,
            max_value=500.0,
            value=float(active["field_area_hectares"]) if active else 1.0,
            step=0.1,
        )
        irr_input = st.selectbox(
            "Irrigation Type",
            IRRIGATION_TYPES,
            index=IRRIGATION_TYPES.index(active["irrigation_type"])
            if active and active.get("irrigation_type") in IRRIGATION_TYPES
            else 0,
        )

        submitted = st.form_submit_button("💾 Save Season Config")

    if submitted:
        try:
            save_season_config(
                str(sowing_input),
                variety_input,
                area_input,
                irr_input,
            )
            st.success("✅ Season config saved successfully!")
            st.cache_data.clear()
            active = load_active_season()
        except Exception as exc:
            st.error(f"Failed to save season config: {exc}")

    st.divider()
    if active:
        st.markdown("**Current active season:**")
        st.markdown(f"- **Variety:** {active.get('seed_variety', '—')}")
        st.markdown(f"- **Sowing date:** {active.get('sowing_date', '—')}")
        st.markdown(f"- **Area:** {active.get('field_area_hectares', '—')} ha")
        st.markdown(f"- **Irrigation:** {active.get('irrigation_type', '—')}")
        st.markdown(f"- **Saved at:** {active.get('created_at', '—')}")
    else:
        st.info("No season configured yet. Fill in the form above and click Save.")


# --------------------------------------------------------------------------- #
# Main dashboard content
# --------------------------------------------------------------------------- #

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
