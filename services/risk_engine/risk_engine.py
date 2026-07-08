"""
risk_engine — Model 2, hybrid rules+ML Disease Risk Engine
(docs/05_DISEASE_MODELS.md, docs/06_FORECASTING_AND_ML.md, docs/01_ARCHITECTURE.md §4).

Every 15 min: reads the 48h `forecasts` + recent `sensor_readings`, scores
each disease in the active crop profile (services/risk_engine/crop_profiles.py),
optionally corrects with a GradientBoostingClassifier trained on grower (or,
for this demo, proxy/historical — see demo_feedback.py) feedback, and writes
deduplicated, explained alerts.

This file must never hardcode a disease threshold — everything crop/disease
specific comes from crop_profiles.py (docs/01_ARCHITECTURE.md §5).
"""

import json
import logging
import os
import pickle
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common.db import connection, init_db  # noqa: E402

sys.path.insert(0, os.path.dirname(__file__))
from crop_profiles import (  # noqa: E402
    FEATURE_KEYS,
    get_profile,
    recommendation_for,
    vectorize_features,
)
import demo_feedback  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s risk_engine %(levelname)s %(message)s")
log = logging.getLogger("risk_engine")

CYCLE_SECONDS = int(os.environ.get("RISK_ENGINE_CYCLE_SECONDS", 900))   # 15 min, per docs/05 "Engine mechanics"
CROP_PROFILE_NAME = os.environ.get("CROP_PROFILE", "jute")

ENGINE_CONFIG = {
    "STEMROT_ONSET_UNITS": float(os.environ.get("STEMROT_ONSET_UNITS", 12)),
    "ANTHRAC_HORIZON_HOURS": float(os.environ.get("ANTHRAC_HORIZON_HOURS", 24)),
    "LEAF_WET_HOURS_TRIGGER": float(os.environ.get("LEAF_WET_HOURS_TRIGGER", 8)),
}
RISK_ALERT_THRESHOLD = float(os.environ.get("RISK_ALERT_THRESHOLD", 40))
ALERT_DEDUP_HOURS = float(os.environ.get("ALERT_DEDUP_HOURS", 6))
MIN_FEEDBACK_FOR_ML = int(os.environ.get("MIN_FEEDBACK_FOR_ML", 30))
RETRAIN_INTERVAL_SECONDS = int(os.environ.get("RETRAIN_INTERVAL_HOURS", 24)) * 3600

GBM_MODEL_PATH = os.environ.get("GBM_MODEL_PATH", "/data/gbm_model.pkl")
RETRAIN_STATE_PATH = os.environ.get("RETRAIN_STATE_PATH", "/data/risk_engine_state.json")


# --------------------------------------------------------------------------- #
# Data access
# --------------------------------------------------------------------------- #

def fetch_future_forecasts(conn, now_iso: str):
    rows = conn.execute(
        "SELECT forecast_for, temp_forecast, humidity_forecast, pressure_forecast, "
        "soil_temp_forecast, confidence_low, confidence_high FROM forecasts "
        "WHERE forecast_for >= ? ORDER BY forecast_for ASC",
        (now_iso,),
    ).fetchall()
    return [dict(r) for r in rows]


def fetch_latest_reading(conn):
    row = conn.execute(
        "SELECT * FROM sensor_readings ORDER BY timestamp DESC LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def build_forecast_hours(forecasts, latest_reading):
    """Stem rot needs soil_moisture_pct per forecast hour, but Model 1 does
    not forecast soil moisture (docs/04_DATA_MODEL.md `forecasts` table has
    no such column — soil moisture changes far more slowly than air
    temperature). docs/05_DISEASE_MODELS.md itself says "measured/forecast
    soil moisture %", so holding the latest MEASURED value constant across
    the horizon is a documented, spec-sanctioned simplification, not a fudge
    factor. Made explicit here rather than buried."""
    soil_pct = latest_reading.get("soil_moisture_pct") if latest_reading else None
    hours = []
    for f in forecasts:
        hours.append({
            "forecast_for": f["forecast_for"],
            "soil_temp_forecast": f["soil_temp_forecast"],
            "soil_moisture_pct": soil_pct,
            "temp_forecast": f["temp_forecast"],
            "humidity_forecast": f["humidity_forecast"],
        })
    return hours


def build_recent(latest_reading):
    if not latest_reading:
        return {"leaf_wetness_hours": 0.0, "near_term_temp": None, "pressure_drop_rate": None}
    return {
        "leaf_wetness_hours": latest_reading.get("leaf_wetness_hours") or 0.0,
        "near_term_temp": latest_reading.get("temperature"),
        "pressure_drop_rate": latest_reading.get("pressure_drop_rate"),
    }


def compute_shared_features(forecast_hours, recent, rule_scores: dict) -> dict:
    """Same feature schema as demo_feedback.py's bootstrap — see
    crop_profiles.FEATURE_KEYS. Keep these two in lockstep."""
    hours_in_band = sum(
        1 for h in forecast_hours
        if h["soil_temp_forecast"] is not None and 28.0 <= h["soil_temp_forecast"] <= 35.0
    )
    moisture_values = [h["soil_moisture_pct"] for h in forecast_hours if h["soil_moisture_pct"] is not None]
    return {
        "hours_in_stemrot_band": hours_in_band,
        "min_soil_moisture_pct": min(moisture_values) if moisture_values else None,
        "consecutive_wet_hours": recent.get("leaf_wetness_hours"),
        "pressure_drop_severity": abs(min(recent.get("pressure_drop_rate") or 0.0, 0.0)),
        "stem_rot_rule_score": rule_scores.get("stem_rot", {}).get("score"),
        "anthracnose_rule_score": rule_scores.get("anthracnose", {}).get("score"),
    }


# --------------------------------------------------------------------------- #
# GBM correction layer (graceful degradation per docs/06)
# --------------------------------------------------------------------------- #

def load_gbm():
    if not os.path.exists(GBM_MODEL_PATH):
        return None, {}
    try:
        with open(GBM_MODEL_PATH, "rb") as f:
            bundle = pickle.load(f)
        return bundle.get("model"), bundle.get("meta", {})
    except (OSError, pickle.PickleError):
        log.exception("failed to load GBM model, falling back to rules-only")
        return None, {}


def correct_score(rule_score: float, features: dict, gbm_model):
    """corrected = rule_score * (0.5 + 0.5 * p_genuine) (docs/06). Returns
    (corrected_score, mode_string)."""
    if gbm_model is None:
        return rule_score, "rules_only"
    vec = [vectorize_features(features)]
    try:
        p_genuine = float(gbm_model.predict_proba(vec)[0][1])
    except Exception:
        log.exception("GBM prediction failed, falling back to rules-only for this alert")
        return rule_score, "rules_only"
    corrected = rule_score * (0.5 + 0.5 * p_genuine)
    return corrected, f"rules+gbm(p_genuine={p_genuine:.2f})"


# --------------------------------------------------------------------------- #
# Alerting
# --------------------------------------------------------------------------- #

def recently_alerted(conn, alert_type: str, dedup_hours: float) -> bool:
    cutoff = (datetime.utcnow() - timedelta(hours=dedup_hours)).isoformat()
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM alerts WHERE alert_type = ? AND created_at >= ?",
        (alert_type, cutoff),
    ).fetchone()
    return row["n"] > 0


def write_alert(conn, alert_type, corrected_score, rule_score, peak_window, recommendation,
                 features, rule_scores_snapshot, ml_mode):
    start, end = peak_window
    # created_at is set explicitly (not left to SQLite's CURRENT_TIMESTAMP
    # default) because it MUST use the same naive-UTC, "T"-separated
    # isoformat() string style as recently_alerted()'s cutoff and
    # demo_feedback.py's historical rows. Mixing SQLite's default
    # "YYYY-MM-DD HH:MM:SS" (space-separated) with isoformat()'s
    # "YYYY-MM-DDTHH:MM:SS" would silently break the >= text comparison used
    # for dedup (space sorts before "T" in ASCII regardless of actual time).
    created_at = datetime.utcnow().isoformat()
    conn.execute(
        """
        INSERT INTO alerts
            (created_at, alert_type, risk_score, rule_score, peak_window_start, peak_window_end,
             recommendation, features_json, rule_scores_json, ml_mode)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (created_at, alert_type, corrected_score, rule_score, start, end, recommendation,
         json.dumps(features), json.dumps(rule_scores_snapshot), ml_mode),
    )
    log.info("ALERT %s corrected_score=%.1f rule_score=%.1f mode=%s window=%s..%s",
              alert_type, corrected_score, rule_score, ml_mode, start, end)


# --------------------------------------------------------------------------- #
# Retraining
# --------------------------------------------------------------------------- #

def load_retrain_state():
    if os.path.exists(RETRAIN_STATE_PATH):
        try:
            with open(RETRAIN_STATE_PATH) as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
    return {"last_retrain_at": 0}


def save_retrain_state(state):
    os.makedirs(os.path.dirname(RETRAIN_STATE_PATH) or ".", exist_ok=True)
    with open(RETRAIN_STATE_PATH, "w") as f:
        json.dump(state, f)


def maybe_retrain(conn):
    state = load_retrain_state()
    now = time.time()
    if (now - state.get("last_retrain_at", 0)) < RETRAIN_INTERVAL_SECONDS:
        return

    labelled = conn.execute(
        "SELECT COUNT(*) AS n FROM feedback WHERE farmer_action IN ('confirmed', 'not_found')"
    ).fetchone()["n"]

    if labelled < MIN_FEEDBACK_FOR_ML:
        log.info("only %d labelled feedback rows (need %d) — attempting demo proxy bootstrap "
                  "(docs/06: real deployments get these from the grower instead)",
                  labelled, MIN_FEEDBACK_FOR_ML)
        demo_feedback.generate_proxy_feedback(conn, MIN_FEEDBACK_FOR_ML)
        conn.commit()
        labelled = conn.execute(
            "SELECT COUNT(*) AS n FROM feedback WHERE farmer_action IN ('confirmed', 'not_found')"
        ).fetchone()["n"]

    state["last_retrain_at"] = now
    save_retrain_state(state)

    if labelled < MIN_FEEDBACK_FOR_ML:
        log.info("still only %d labelled feedback rows (< %d) — staying rules-only", labelled, MIN_FEEDBACK_FOR_ML)
        return

    train_gbm(conn, labelled)


def train_gbm(conn, labelled_count):
    from sklearn.ensemble import GradientBoostingClassifier

    rows = conn.execute(
        """
        SELECT a.features_json AS features_json, f.farmer_action AS farmer_action
        FROM feedback f JOIN alerts a ON f.alert_id = a.id
        WHERE f.farmer_action IN ('confirmed', 'not_found') AND a.features_json IS NOT NULL
        """
    ).fetchall()

    X, y = [], []
    for r in rows:
        try:
            features = json.loads(r["features_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        X.append(vectorize_features(features))
        y.append(1 if r["farmer_action"] == "confirmed" else 0)

    if len(X) < MIN_FEEDBACK_FOR_ML or len(set(y)) < 2:
        log.info("insufficient/one-class training data after extraction (%d rows, classes=%s) — staying rules-only",
                  len(X), set(y))
        return

    model = GradientBoostingClassifier(random_state=42)
    model.fit(X, y)

    os.makedirs(os.path.dirname(GBM_MODEL_PATH) or ".", exist_ok=True)
    with open(GBM_MODEL_PATH, "wb") as f:
        pickle.dump({
            "model": model,
            "meta": {
                "trained_at": time.time(),
                "record_count": len(X),
                "feature_keys": FEATURE_KEYS,
            },
        }, f)
    log.info("trained GBM correction model on %d labelled alerts (record_count persisted with model)", len(X))


# --------------------------------------------------------------------------- #
# Main cycle
# --------------------------------------------------------------------------- #

def run_cycle():
    init_db()
    profile = get_profile(CROP_PROFILE_NAME)
    if not profile.validated:
        log.warning("crop profile '%s' is a STUB (%s) — no scores will be produced", profile.crop, profile.note)

    with connection() as conn:
        latest_reading = fetch_latest_reading(conn)
        if latest_reading is None:
            log.info("no sensor_readings yet — skipping cycle")
            return

        # "Now" for forecast filtering is anchored to the latest DATA point,
        # not the wall clock. In a live deployment the two are within ~15 min
        # of each other anyway, so this changes nothing there — but this
        # project is explicitly seeded from a real HISTORICAL weather season
        # (docs/07_VALIDATION.md), whose "now" (e.g. Sept 2024) can be years
        # behind the actual wall clock. Comparing forecast_for against
        # datetime.utcnow() would then discard every forecast as "already
        # past" and the engine would never see anything to score.
        data_now_iso = datetime.utcfromtimestamp(latest_reading["timestamp"]).isoformat()
        forecasts = fetch_future_forecasts(conn, data_now_iso)

        if not forecasts:
            log.info("no forecasts yet (past latest reading at %s) — skipping cycle", data_now_iso)
            return

        forecast_hours = build_forecast_hours(forecasts, latest_reading)
        recent = build_recent(latest_reading)

        rule_scores = profile.score_all(forecast_hours, recent, ENGINE_CONFIG)
        if not rule_scores:
            log.info("profile '%s' produced no disease scores this cycle (stub profile)", profile.crop)
            return

        gbm_model, gbm_meta = load_gbm()
        shared_features = compute_shared_features(forecast_hours, recent, rule_scores)

        for disease_name, result in rule_scores.items():
            rule_score = result["score"]
            corrected, ml_mode = correct_score(rule_score, shared_features, gbm_model)

            log.info("%s rule_score=%.1f corrected_score=%.1f mode=%s", disease_name, rule_score, corrected, ml_mode)

            if corrected <= RISK_ALERT_THRESHOLD:
                continue
            if recently_alerted(conn, disease_name, ALERT_DEDUP_HOURS):
                log.info("%s alert suppressed — already alerted within last %sh (dedup)", disease_name, ALERT_DEDUP_HOURS)
                continue

            recommendation = recommendation_for(disease_name, corrected)
            write_alert(
                conn, disease_name, corrected, rule_score, result["peak_window"], recommendation,
                shared_features, {k: v["score"] for k, v in rule_scores.items()}, ml_mode,
            )

        maybe_retrain(conn)


def main():
    log.info("risk_engine starting; crop=%s cycle=%ss alert_threshold=%s dedup=%sh min_feedback_for_ml=%s",
              CROP_PROFILE_NAME, CYCLE_SECONDS, RISK_ALERT_THRESHOLD, ALERT_DEDUP_HOURS, MIN_FEEDBACK_FOR_ML)
    while True:
        try:
            run_cycle()
        except Exception:
            log.exception("risk_engine cycle failed")
        time.sleep(CYCLE_SECONDS)


if __name__ == "__main__":
    main()
