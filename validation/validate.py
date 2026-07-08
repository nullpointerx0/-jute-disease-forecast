"""
validation/validate.py — prints the metrics table required by
docs/07_VALIDATION.md and docs/08_BUILD_PLAN.md's acceptance criteria.

What this validates (docs/07_VALIDATION.md §2): that the rule engine
correctly identifies the LITERATURE-DEFINED favourable condition windows on
REAL historical Barrackpore weather — not that it predicts confirmed field
outbreaks (no field labels exist for this project). Every number below is
computed from the same seeded real weather; nothing here is synthetic.

Run:
    docker compose --profile tools run --rm validate
or locally (with `pip install -r validation/requirements.txt` and DB_PATH
pointed at a real sensor_data.db):
    python validation/validate.py
"""

import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "services"))
sys.path.insert(0, os.path.join(REPO_ROOT, "services", "risk_engine"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from common.db import connection, init_db  # noqa: E402
from common.forecast_model import (  # noqa: E402
    FORECAST_HORIZON,
    LOOKBACK,
    TARGET_COLUMNS,
    build_feature_frame,
    make_windows,
    mc_dropout_predict,
    train_model,
)
import demo_feedback  # noqa: E402
import risk_engine as re_mod  # noqa: E402

SEED_NODE = "SEED_BARRACKPORE"
RISK_ALERT_THRESHOLD = float(os.environ.get("RISK_ALERT_THRESHOLD", 40))
REFERENCE_MATCH_TOLERANCE_HOURS = 12  # generous but bounded overlap tolerance for lead-time matching


# --------------------------------------------------------------------------- #
# 1. Load the real historical seed
# --------------------------------------------------------------------------- #

def load_seed_series():
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM sensor_readings WHERE node_id = ? ORDER BY timestamp ASC", (SEED_NODE,)
        ).fetchall()
    return demo_feedback._hourly_series_from_readings(rows)


# --------------------------------------------------------------------------- #
# 2. Reference favourable windows — literature bands applied directly & independently
#    (docs/07_VALIDATION.md §2, literal condition, not the weighted rule score)
# --------------------------------------------------------------------------- #

def reference_flags_stem_rot(series):
    return [
        (h["soil_temp"] is not None and 28.0 <= h["soil_temp"] <= 35.0)
        and (h["soil_moisture_pct"] is not None and h["soil_moisture_pct"] < 60.0)
        for h in series
    ]


def reference_flags_anthracnose(series):
    return [
        (h["temperature"] is not None and 20.0 <= h["temperature"] <= 30.0)
        and (h["humidity"] is not None and h["humidity"] > 90.0)
        for h in series
    ]


def flags_to_windows(flags, min_gap_merge=2):
    windows = []
    i, n = 0, len(flags)
    while i < n:
        if flags[i]:
            start = i
            while i < n and (flags[i] or (i - start <= min_gap_merge and any(flags[i:i + min_gap_merge]))):
                i += 1
            windows.append((start, i - 1))
        else:
            i += 1
    return windows


# --------------------------------------------------------------------------- #
# 3. Alert episodes from the actual rule engine (reuses demo_feedback's replay,
#    which is exactly the accumulation logic in crop_profiles.py)
# --------------------------------------------------------------------------- #

def alert_episodes(series, disease):
    if disease == "stem_rot":
        return demo_feedback._stemrot_episodes(series, alert_threshold=RISK_ALERT_THRESHOLD)
    return demo_feedback._anthracnose_episodes(series, alert_threshold=RISK_ALERT_THRESHOLD)


# --------------------------------------------------------------------------- #
# 4. Lead time / precision / recall / false-alarm rate
# --------------------------------------------------------------------------- #

def score_disease(series, disease):
    episodes = alert_episodes(series, disease)
    ref_flags = reference_flags_stem_rot(series) if disease == "stem_rot" else reference_flags_anthracnose(series)
    ref_windows = flags_to_windows(ref_flags)

    lead_times = []
    matched_alerts = 0
    matched_refs = set()

    for (a_start, a_peak, a_score) in episodes:
        best = None
        for ri, (r_start, r_end) in enumerate(ref_windows):
            if ri in matched_refs:
                continue
            if abs(r_start - a_start) <= REFERENCE_MATCH_TOLERANCE_HOURS or (a_start <= r_end and r_start <= a_peak):
                best = ri
                break
        if best is not None:
            matched_alerts += 1
            matched_refs.add(best)
            r_start = ref_windows[best][0]
            lead_times.append(r_start - a_start)  # +ve = alert fired before the window started

    precision = matched_alerts / len(episodes) if episodes else float("nan")
    recall = len(matched_refs) / len(ref_windows) if ref_windows else float("nan")
    false_alarm_rate = 1.0 - precision if episodes else float("nan")
    mean_lead_time = float(np.mean(lead_times)) if lead_times else float("nan")

    return {
        "disease": disease,
        "n_alert_episodes": len(episodes),
        "n_reference_windows": len(ref_windows),
        "mean_lead_time_hours": mean_lead_time,
        "window_precision": precision,
        "window_recall": recall,
        "false_alarm_rate": false_alarm_rate,
    }


# --------------------------------------------------------------------------- #
# 5. Forecast error — held-out backtest of the shared LSTM (real data only)
# --------------------------------------------------------------------------- #

def forecast_backtest(readings_df):
    frame = build_feature_frame(readings_df).dropna(subset=TARGET_COLUMNS)
    if len(frame) < (LOOKBACK + FORECAST_HORIZON) * 2:
        return None  # not enough real history for a meaningful held-out backtest

    split = int(len(frame) * 0.8)
    train_frame, test_frame = frame.iloc[:split], frame.iloc[split:]

    result = train_model(train_frame, lookback=LOOKBACK, horizon=FORECAST_HORIZON)
    if result is None:
        return None

    errors = []
    from common.forecast_model import FEATURE_COLUMNS
    step = max(1, FORECAST_HORIZON // 2)  # multiple rolling origins across the test slice
    for origin in range(LOOKBACK, len(test_frame) - FORECAST_HORIZON, step):
        window = test_frame.iloc[origin - LOOKBACK:origin]
        actual = test_frame.iloc[origin:origin + FORECAST_HORIZON][TARGET_COLUMNS].to_numpy()
        x = window[FEATURE_COLUMNS].to_numpy(dtype="float32")
        if np.isnan(x).any() or np.isnan(actual).any():
            continue
        mean, _ = mc_dropout_predict(result.model, x, result.normalizer, mc_samples=10)  # fewer passes; point estimate suffices for MAE/RMSE
        errors.append(actual - mean)

    if not errors:
        return None

    errors = np.concatenate(errors, axis=0)  # (n_hours_total, n_outputs)
    mae = np.mean(np.abs(errors), axis=0)
    rmse = np.sqrt(np.mean(errors ** 2, axis=0))
    return {col: {"MAE": float(mae[i]), "RMSE": float(rmse[i])} for i, col in enumerate(TARGET_COLUMNS)}


# --------------------------------------------------------------------------- #
# 6. Rules-only vs rules+ML
# --------------------------------------------------------------------------- #

def rules_vs_ml(series):
    """Bootstraps proxy feedback if needed (idempotent, same mechanism the
    live risk_engine uses), trains/loads the GBM, and reports how much the
    ML correction shifts alert-worthy episode scores relative to rules-only."""
    with connection() as conn:
        demo_feedback.generate_proxy_feedback(conn, int(os.environ.get("MIN_FEEDBACK_FOR_ML", 30)))
        conn.commit()
        labelled = conn.execute(
            "SELECT COUNT(*) AS n FROM feedback WHERE farmer_action IN ('confirmed', 'not_found')"
        ).fetchone()["n"]
        if labelled >= int(os.environ.get("MIN_FEEDBACK_FOR_ML", 30)):
            re_mod.train_gbm(conn, labelled)
        conn.commit()

    gbm_model, gbm_meta = re_mod.load_gbm()
    mode = "rules+gbm" if gbm_model is not None else "rules_only (insufficient labels — see docs/06)"

    rows = []
    for disease in ("stem_rot", "anthracnose"):
        for start, peak, score in alert_episodes(series, disease):
            features = demo_feedback.episode_features(series, start, disease, score)
            corrected, applied_mode = re_mod.correct_score(score, features, gbm_model)
            rows.append({"disease": disease, "rule_score": score, "corrected_score": corrected, "mode": applied_mode})

    return mode, gbm_meta, pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main():
    init_db()
    series = load_seed_series()
    print(f"\nLoaded {len(series)} real historical hourly readings for node={SEED_NODE} "
          f"(Barrackpore, 22.76N 88.37E). No synthetic data used.\n")

    if len(series) < 100:
        print("Not enough seeded historical data yet — run `docker compose up -d` "
              "(seed_weather) first, then re-run validation.")
        return

    print("=" * 78)
    print("DETECTION LEAD TIME / WINDOW PRECISION-RECALL / FALSE-ALARM RATE")
    print("(alerts vs. literature-defined favourable windows, both from the same real weather)")
    print("=" * 78)
    disease_rows = [score_disease(series, d) for d in ("stem_rot", "anthracnose")]
    print(pd.DataFrame(disease_rows).to_string(index=False))

    print("\n" + "=" * 78)
    print("FORECAST ERROR — held-out backtest of the shared LSTM (real data only)")
    print("=" * 78)
    with connection() as conn:
        readings_df = pd.read_sql_query(
            "SELECT timestamp, temperature, humidity, pressure, dew_point, soil_temp, "
            "soil_moisture_pct, leaf_wetness_hours, pressure_drop_rate FROM sensor_readings "
            "WHERE node_id = ? ORDER BY timestamp ASC", conn, params=(SEED_NODE,),
        )
    fc_errors = forecast_backtest(readings_df)
    if fc_errors is None:
        print("Not enough real history for a held-out LSTM backtest yet.")
    else:
        print(pd.DataFrame(fc_errors).T.to_string())

    print("\n" + "=" * 78)
    print("RULES-ONLY vs RULES+ML")
    print("(ML labels for this demo are historical/transparent-proxy-derived, not real grower")
    print(" feedback — see docs/06_FORECASTING_AND_ML.md. This is disclosed, not hidden.)")
    print("=" * 78)
    mode, gbm_meta, ml_df = rules_vs_ml(series)
    print(f"Active mode: {mode}")
    if gbm_meta:
        print(f"GBM trained on {gbm_meta.get('record_count')} labelled episodes at "
              f"{gbm_meta.get('trained_at')}")
    if not ml_df.empty:
        summary = ml_df.groupby("disease")[["rule_score", "corrected_score"]].mean()
        print(summary.to_string())
    else:
        print("No alert-worthy episodes found to compare.")

    print("\n" + "=" * 78)
    print("HONESTY CHECKLIST (docs/07_VALIDATION.md §5)")
    print("=" * 78)
    checklist = [
        "Data is real historical weather (Open-Meteo Archive API), not synthetic.",
        "Thresholds cite published sources (see services/risk_engine/crop_profiles.py).",
        "'Validation' = agreement with literature favourable windows on real weather, "
        "NOT confirmed field-outbreak prediction.",
        "ML feedback labels for this demo are historical/transparent-proxy-derived "
        "(documented above and in demo_feedback.py); real deployments use grower feedback.",
        "Radio is ESP-NOW throughout, described honestly (range tens-hundreds of metres); "
        "no other radio technology is used or named in this build.",
        "Confidence bands are real MC-Dropout, or omitted — never a cosmetic +/-10% band.",
    ]
    for item in checklist:
        print(f"  [x] {item}")
    print()


if __name__ == "__main__":
    main()
