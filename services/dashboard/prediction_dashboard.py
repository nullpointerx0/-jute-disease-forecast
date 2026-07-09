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

    st.line_chart(forecasts.set_index("forecast_for")[["humidity_forecast"]])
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

# =========================================================================== #
# Yield Forecast & Season Health                                                #
# =========================================================================== #

st.divider()
st.header("🌾 Yield Forecast & Season Health")

# --------------------------------------------------------------------------- #
# Stage emoji map
# --------------------------------------------------------------------------- #
STAGE_EMOJIS = {
    "germination": "🌱",
    "seedling":    "🌿",
    "vegetative":  "🌾",
    "fiber":       "🌾✨",
    "maturation":  "🟡",
    "harvest":     "🟤",
    "unknown":     "❓",
}


@st.cache_data(ttl=120)
def load_season_config() -> dict | None:
    """
    Load the active season_config row from the database.

    Returns:
        Dict of season config fields, or None if no season is configured.
    """
    try:
        init_db()
        with connection() as conn:
            row = conn.execute(
                "SELECT * FROM season_config WHERE is_active = 1 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None
    except Exception:
        return None


@st.cache_data(ttl=120)
def load_stress_ledger(days: int = 14) -> "pd.DataFrame":
    """
    Load the most recent stress ledger rows from yield_stress_ledger.

    Args:
        days: Number of days of history to return (default 14).

    Returns:
        pandas DataFrame with stress ledger columns, possibly empty.
    """
    try:
        init_db()
        with connection() as conn:
            df = pd.read_sql_query(
                f"""
                SELECT date, stress_type, severity, growth_stage,
                       days_after_sowing, estimated_yield_impact_percent, notes
                FROM yield_stress_ledger
                WHERE stress_type != 'none'
                ORDER BY date DESC
                LIMIT {days * 6}
                """,
                conn,
            )
        return df
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=120)
def load_all_stress_records() -> list[dict]:
    """
    Load all yield_stress_ledger rows (used for cumulative yield estimate).

    Returns:
        List of dicts with stress ledger rows (only real events, not 'none' sentinels).
    """
    try:
        init_db()
        with connection() as conn:
            rows = conn.execute(
                "SELECT estimated_yield_impact_percent FROM yield_stress_ledger "
                "WHERE stress_type != 'none'"
            ).fetchall()
            return [dict(r) for r in rows]
    except Exception:
        return []


# --------------------------------------------------------------------------- #
# Render season + yield section
# --------------------------------------------------------------------------- #

season = load_season_config()

if season is None:
    st.info(
        "📋 Please set up your season details in the **Recorder dashboard** first "
        "(port 8501 → sidebar → 🌱 Season Setup)."
    )
else:
    # ---------------------------------------------------------------------- #
    # Import yield_engine for stage/DAS calculations (lazy, no crash if absent)
    # ---------------------------------------------------------------------- #
    try:
        import sys as _sys
        _sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
        from yield_engine.yield_engine import (  # noqa: E402
            VARIETY_PROFILES,
            get_days_after_sowing,
            get_growth_stage,
            estimate_current_yield,
        )
        _yield_engine_ok = True
    except ImportError:
        _yield_engine_ok = False

    variety = season.get("seed_variety", "JRO-204")
    sowing_date = season.get("sowing_date", "")

    if _yield_engine_ok and sowing_date:
        das = get_days_after_sowing(sowing_date)
        growth_stage = get_growth_stage(das, variety)
    else:
        das = 0
        growth_stage = "unknown"

    stage_emoji = STAGE_EMOJIS.get(growth_stage, "❓")

    # ------------------------------------------------------------------ #
    # 1. SEASON STATUS BOX
    # ------------------------------------------------------------------ #
    with st.container(border=True):
        st.subheader("📅 Season Status")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Variety", variety)
        c2.metric("Sowing Date", sowing_date)
        c3.metric("Days After Sowing", das)
        c4.metric("Current Stage", f"{stage_emoji} {growth_stage.capitalize()}")

        st.caption(
            f"Field area: **{season.get('field_area_hectares', '?')} ha** | "
            f"Irrigation: **{season.get('irrigation_type', '?')}**"
        )

        # Fiber stage critical warning
        if growth_stage == "fiber":
            st.error(
                "⚠️ **CRITICAL PERIOD — Fiber Formation Stage**\n\n"
                "Disease and stress impact is **1.5× more severe** now. "
                "Any heat, drought, waterlogging, or fungal pressure during this window "
                "has a disproportionate effect on final fibre quality and yield. "
                "Monitor daily and act on any alerts immediately."
            )

    # ------------------------------------------------------------------ #
    # 2. YIELD TRAJECTORY BOX
    # ------------------------------------------------------------------ #
    st.subheader("📊 Yield Forecast")

    all_stress = load_all_stress_records()

    if _yield_engine_ok:
        yield_est = estimate_current_yield(variety, all_stress)
    else:
        # Graceful fallback if yield_engine not available in this container
        yield_est = {
            "base_potential": 0.0,
            "total_stress_loss_percent": 0.0,
            "estimated_yield": 0.0,
            "low_estimate": 0.0,
            "high_estimate": 0.0,
            "confidence": "low",
        }

    estimated = yield_est["estimated_yield"]
    base_pot = yield_est["base_potential"]
    low_est = yield_est["low_estimate"]
    high_est = yield_est["high_estimate"]
    stress_loss = yield_est["total_stress_loss_percent"]
    confidence = yield_est["confidence"]

    with st.container(border=True):
        col_a, col_b, col_c = st.columns(3)
        col_a.metric(
            "Estimated Yield Range (t/ha)",
            f"{low_est:.2f} – {high_est:.2f}",
            help="Low–High range (±15% of point estimate). Never a single overconfident number.",
        )
        col_b.metric("Base Potential", f"{base_pot:.2f} t/ha",
                     help=f"Published research-station potential for {variety}")
        col_c.metric("Accumulated Stress Loss", f"{stress_loss:.1f}%")

        # Progress bar: green >= 85%, yellow >= 65%, red < 65%
        pct_of_base = (estimated / base_pot) if base_pot > 0 else 1.0

        if pct_of_base >= 0.85:
            bar_color = "🟢"
            bar_label = "On track"
        elif pct_of_base >= 0.65:
            bar_color = "🟡"
            bar_label = "Moderate stress losses"
        else:
            bar_color = "🔴"
            bar_label = "Significant stress losses"

        st.markdown(
            f"**Yield health:** {bar_color} {bar_label} "
            f"({pct_of_base * 100:.0f}% of base potential)"
        )
        st.progress(min(pct_of_base, 1.0))

        st.caption(f"Confidence: **{confidence}** ({len(all_stress)} stress events recorded this season)")
        st.info(
            "⚠️ **Disclaimer:** Yield estimate is based on accumulated stress events. "
            f"Limited training data — treat as indicative only.  \n"
            "Cite: stress impact weights from ICAR-NRIJ bulletins.  \n"
            "This is an early-stage estimate based on stress accumulation. "
            "Validate against actual harvest data before relying on it."
        )

    # ------------------------------------------------------------------ #
    # 3. STRESS HISTORY TABLE (last 14 days)
    # ------------------------------------------------------------------ #
    st.subheader("📋 Stress History (last 14 days)")

    stress_df = load_stress_ledger(days=14)

    if stress_df.empty:
        st.success("No stress events recorded in the last 14 days.")
        st.caption(
            "The daily_stress_runner service logs events every 24h. "
            "Events will appear here once it has run at least once."
        )
    else:
        def _severity_color(val: float) -> str:
            if val < 0.3:
                return "background-color: #d4edda; color: #155724"   # green
            if val < 0.6:
                return "background-color: #fff3cd; color: #856404"   # orange
            return "background-color: #f8d7da; color: #721c24"       # red

        display_df = stress_df.rename(columns={
            "date": "Date",
            "stress_type": "Stress Type",
            "severity": "Severity",
            "growth_stage": "Growth Stage",
            "estimated_yield_impact_percent": "Yield Impact %",
        })

        styled = (
            display_df[["Date", "Stress Type", "Severity", "Growth Stage", "Yield Impact %"]]
            .style
            .applymap(_severity_color, subset=["Severity"])
            .format({"Severity": "{:.3f}", "Yield Impact %": "{:.2f}"})
        )
        st.dataframe(styled, use_container_width=True)

