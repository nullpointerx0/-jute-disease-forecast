"""
forecaster — Model 1, Environmental Forecaster (docs/06_FORECASTING_AND_ML.md).

Every 15 minutes: reads recent sensor_readings, (re)trains the shared LSTM
(services/common/forecast_model.py) when due, and writes a 48-hourly-row
forecast to the `forecasts` table plus predictions.json for the dashboards.

Knows NOTHING about disease thresholds — that separation is architectural
(docs/01_ARCHITECTURE.md §4) and is deliberately preserved here: this file
never imports crop_profiles or anything from risk_engine.

Honesty (docs/06 + docs/07 checklist):
- Trained/evaluated only on real data (live readings + the real historical
  seed) — never synthetic sine waves.
- Confidence bands are real MC-Dropout, or omitted (NULL) when the model
  falls back to persistence because there isn't enough history yet to train.
  Never a cosmetic +/-10% band.
"""

import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common.db import connection, init_db  # noqa: E402
from common.forecast_model import (  # noqa: E402
    FORECAST_HORIZON,
    LOOKBACK,
    MC_SAMPLES,
    TARGET_COLUMNS,
    build_feature_frame,
    load_model,
    mc_dropout_predict,
    persistence_forecast,
    save_model,
    train_model,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s forecaster %(levelname)s %(message)s")
log = logging.getLogger("forecaster")

DB_PATH = os.environ.get("DB_PATH", "/data/sensor_data.db")
MODEL_PATH = os.environ.get("FORECASTER_MODEL_PATH", "/data/forecaster_model.pt")
PREDICTIONS_JSON = os.environ.get("PREDICTIONS_JSON_PATH", "/data/predictions.json")
CYCLE_SECONDS = int(os.environ.get("FORECASTER_CYCLE_SECONDS", 900))          # 15 min
RETRAIN_INTERVAL_SECONDS = int(os.environ.get("RETRAIN_INTERVAL_HOURS", 24)) * 3600
FORECAST_RETENTION_HOURS = 72
IST_OFFSET = timedelta(hours=5, minutes=30)

# forecasts.confidence_low/high are single columns (docs/04_DATA_MODEL.md),
# not one pair per variable, so they carry the band for the PRIMARY variable
# (temperature) — the same choice illustrated by the example record in
# docs/03_PROTOCOL.md (temp_forecast 32.1, confidence_low 30.4, confidence_high 33.9).
PRIMARY_VAR_INDEX = TARGET_COLUMNS.index("temperature")


def load_all_readings() -> pd.DataFrame:
    with connection() as conn:
        df = pd.read_sql_query(
            "SELECT timestamp, temperature, humidity, pressure, dew_point, soil_temp, "
            "soil_moisture_pct, leaf_wetness_hours, pressure_drop_rate FROM sensor_readings "
            "ORDER BY timestamp ASC",
            conn,
        )
    return df


def get_or_train_model(frame: pd.DataFrame):
    model, normalizer, meta = load_model(MODEL_PATH)
    now = time.time()
    needs_train = model is None or (now - meta.get("trained_at", 0)) > RETRAIN_INTERVAL_SECONDS
    if not needs_train:
        return model, normalizer, meta, False

    log.info("training forecaster LSTM on %d hourly-resampled rows (real data only)", len(frame))
    result = train_model(frame, lookback=LOOKBACK, horizon=FORECAST_HORIZON)
    if result is None:
        log.warning("not enough history yet to train (%d rows) — will use persistence fallback", len(frame))
        return model, normalizer, meta, False  # keep any previously-trained model, if any

    meta = {"trained_at": now, "n_train_windows": result.n_train_windows,
             "n_val_windows": result.n_val_windows, "val_loss": result.val_loss}
    save_model(MODEL_PATH, result.model, result.normalizer, meta)
    log.info("trained forecaster: %d train windows, %d val windows, val_loss(MSE, normalized)=%.5f",
              result.n_train_windows, result.n_val_windows, result.val_loss)
    return result.model, result.normalizer, meta, True


def write_forecasts(forecast_for_list, means, stds):
    with connection() as conn:
        cutoff = int(time.time()) - FORECAST_RETENTION_HOURS * 3600
        # forecast_for is stored as ISO text so compare as text against a
        # generated cutoff ISO string (retention is a housekeeping nicety,
        # not safety-critical, so a simple text cutoff is adequate here).
        cutoff_iso = (datetime.utcnow() - timedelta(hours=FORECAST_RETENTION_HOURS)).isoformat()
        conn.execute("DELETE FROM forecasts WHERE forecast_for < ?", (cutoff_iso,))
        for i, forecast_for in enumerate(forecast_for_list):
            temp, hum, pres, soil_t = means[i]
            if stds is not None:
                lo = float(temp - 1.96 * stds[i][PRIMARY_VAR_INDEX])
                hi = float(temp + 1.96 * stds[i][PRIMARY_VAR_INDEX])
            else:
                lo, hi = None, None
            conn.execute(
                """
                INSERT INTO forecasts
                    (forecast_for, temp_forecast, humidity_forecast, pressure_forecast,
                     soil_temp_forecast, confidence_low, confidence_high)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (forecast_for, float(temp), float(hum), float(pres), float(soil_t), lo, hi),
            )


def run_cycle():
    init_db()
    raw = load_all_readings()
    if raw.empty:
        log.info("no sensor_readings yet (waiting on seed_weather/collector) — skipping cycle")
        return

    frame = build_feature_frame(raw)
    frame_clean = frame.dropna(subset=TARGET_COLUMNS)
    if frame_clean.empty:
        log.info("no usable hourly-resampled rows yet — skipping cycle")
        return

    model, normalizer, meta, just_trained = get_or_train_model(frame_clean)

    # frame_clean's index is tz-aware UTC (build_feature_frame/resample_hourly).
    # Strip tzinfo before formatting so forecast_for is a plain naive-UTC ISO
    # string ("...T14:00:00", no "+00:00" suffix) — this MUST match the format
    # risk_engine.py uses for `datetime.utcnow().isoformat()` comparisons
    # against forecast_for, or text comparison of the two differing ISO
    # formats would not sort/filter correctly.
    last_ts = frame_clean.index[-1].tz_localize(None)
    forecast_for_list = [
        (last_ts + timedelta(hours=i + 1)).isoformat() for i in range(FORECAST_HORIZON)
    ]

    if model is not None and normalizer is not None and len(frame_clean) >= LOOKBACK:
        window = frame_clean.iloc[-LOOKBACK:]
        from common.forecast_model import FEATURE_COLUMNS
        x_window = window[FEATURE_COLUMNS].to_numpy(dtype="float32")
        mean, std = mc_dropout_predict(model, x_window, normalizer, mc_samples=MC_SAMPLES)
        write_forecasts(forecast_for_list, mean, std)
        mode = "lstm_mc_dropout"
    else:
        mean = persistence_forecast(frame_clean, horizon=FORECAST_HORIZON)  # (horizon, n_outputs)
        write_forecasts(forecast_for_list, mean, None)
        mode = "persistence_fallback (not enough history to train yet — NO confidence band, per honesty guardrail)"

    log.info("wrote %d forecast rows starting %s [%s]%s", FORECAST_HORIZON, forecast_for_list[0], mode,
              " (retrained this cycle)" if just_trained else "")

    try:
        payload = {
            "generated_at": datetime.utcnow().isoformat(),
            "mode": mode,
            "horizon_hours": FORECAST_HORIZON,
            "forecast_for": forecast_for_list,
        }
        os.makedirs(os.path.dirname(PREDICTIONS_JSON) or ".", exist_ok=True)
        with open(PREDICTIONS_JSON, "w") as f:
            json.dump(payload, f)
    except OSError:
        log.exception("could not write predictions.json")


def main():
    log.info("forecaster starting; cycle=%ss lookback=%sh horizon=%sh mc_samples=%s",
              CYCLE_SECONDS, LOOKBACK, FORECAST_HORIZON, MC_SAMPLES)
    while True:
        try:
            run_cycle()
        except Exception:
            log.exception("forecaster cycle failed")
        time.sleep(CYCLE_SECONDS)


if __name__ == "__main__":
    main()
