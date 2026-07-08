"""
Demo-only feedback bootstrap (docs/06_FORECASTING_AND_ML.md
"Making the 'self-learning' demonstrable WITHOUT a real farmer").

This build has no real grower and no public jute-disease incidence dataset
wired in, so — exactly as the spec's fallback path requires — labels are
derived from a TRANSPARENT PROXY on the REAL historical weather series
already sitting in sensor_readings (seeded by seed_weather.py), not from any
fabricated ground truth:

  An episode is labelled 'confirmed' (1) when the favourable conditions that
  triggered it kept going for PROXY_FOLLOWTHROUGH_HOURS more hours afterward
  (the rule's own follow-through); 'not_found' (0) when conditions collapsed
  shortly after the episode.

This demonstrates the GBM correction mechanism end-to-end; it is explicitly
NOT a claim of validated field-outbreak accuracy. See docs/07_VALIDATION.md
honesty checklist and README. In a real deployment these rows come from the
grower via the prediction dashboard's feedback buttons instead, and this
bootstrap should simply never fire (see MIN_FEEDBACK_FOR_ML gate in
risk_engine.py: only runs if real feedback hasn't already reached the
threshold).
"""

import json
import logging
from datetime import datetime

from crop_profiles import (
    ANTHRAC_HORIZON_HOURS_DEFAULT,
    LEAF_WET_HOURS_TRIGGER_DEFAULT,
    STEMROT_ONSET_UNITS_DEFAULT,
    _anthracnose_hour_fav,
    _stemrot_hour_score,
)

log = logging.getLogger("risk_engine.demo_feedback")

PROXY_FOLLOWTHROUGH_HOURS = 12
STEMROT_FAV_MIN = 0.3  # per-hour hour_score above this counts as "still favourable"


def _hourly_series_from_readings(rows):
    """rows: list of sqlite3.Row from sensor_readings for the seeded node,
    ordered by timestamp ascending. Returns a plain list of dicts with the
    fields the proxy needs (already ~hourly cadence for the historical seed)."""
    out = []
    for r in rows:
        out.append({
            "ts": r["timestamp"],
            "soil_temp": r["soil_temp"],
            "soil_moisture_pct": r["soil_moisture_pct"],
            "temperature": r["temperature"],
            "humidity": r["humidity"],
            "leaf_wetness_hours": r["leaf_wetness_hours"] or 0.0,
            "pressure_drop_rate": r["pressure_drop_rate"],
        })
    return out


def _stemrot_episodes(series, onset_units=STEMROT_ONSET_UNITS_DEFAULT, alert_threshold=40.0, dedup_gap_hours=6):
    """Replays the stem-rot accumulation rule as a rolling 48h-lookahead
    process over the real historical series (using the series' own future
    values as the 'forecast', since we have them — legitimate for validating
    rule/ML mechanics on real weather, see docs/07_VALIDATION.md §2), and
    returns merged alert episodes: (start_idx, peak_idx, score_at_peak)."""
    n = len(series)
    horizon = 48
    scores = []
    for i in range(n):
        window = series[i:i + horizon]
        if len(window) < horizon:
            scores.append(0.0)
            continue
        acc = sum(_stemrot_hour_score(h["soil_temp"], h["soil_moisture_pct"]) for h in window)
        scores.append(min(acc / onset_units * 100.0, 100.0) if onset_units > 0 else 0.0)

    return _merge_episodes(scores, alert_threshold, dedup_gap_hours)


def _anthracnose_episodes(series, horizon_hours=ANTHRAC_HORIZON_HOURS_DEFAULT,
                           leaf_wet_trigger=LEAF_WET_HOURS_TRIGGER_DEFAULT,
                           alert_threshold=40.0, dedup_gap_hours=6):
    n = len(series)
    horizon = 48
    scores = []
    for i in range(n):
        window = series[i:i + horizon]
        if len(window) < horizon:
            scores.append(0.0)
            continue
        favh = sum(1 for h in window if _anthracnose_hour_fav(h["temperature"], h["humidity"]))
        score_a = (favh / horizon_hours) * 100.0 if horizon_hours > 0 else 0.0
        cur = series[i]
        temp_in_band = cur["temperature"] is not None and 20.0 <= cur["temperature"] <= 30.0
        score_b = 0.0
        if cur["leaf_wetness_hours"] >= leaf_wet_trigger and temp_in_band:
            score_b = 60.0 + min(cur["leaf_wetness_hours"] - leaf_wet_trigger, 12.0) * 3.0
        scores.append(min(max(score_a, score_b), 100.0))

    return _merge_episodes(scores, alert_threshold, dedup_gap_hours)


def _merge_episodes(scores, threshold, dedup_gap_hours):
    episodes = []
    i = 0
    n = len(scores)
    while i < n:
        if scores[i] >= threshold:
            start = i
            peak = i
            while i < n and (scores[i] >= threshold or (i - peak) <= dedup_gap_hours and any(
                    s >= threshold for s in scores[i:min(i + dedup_gap_hours, n)])):
                if scores[i] > scores[peak]:
                    peak = i
                i += 1
            episodes.append((start, peak, scores[peak]))
        else:
            i += 1
    return episodes


def episode_features(series, start, disease, peak_score):
    """Shared feature-vector construction for one rule-engine episode — used
    both by the demo bootstrap (below) and by validation/validate.py so the
    two never compute features differently for what is conceptually the same
    kind of event. Matches crop_profiles.FEATURE_KEYS."""
    cur = series[start]
    return {
        "hours_in_stemrot_band": sum(
            1 for h in series[start:start + 48]
            if h["soil_temp"] is not None and 28.0 <= h["soil_temp"] <= 35.0
        ),
        "min_soil_moisture_pct": min(
            (h["soil_moisture_pct"] for h in series[start:start + 48] if h["soil_moisture_pct"] is not None),
            default=None,
        ),
        "consecutive_wet_hours": cur["leaf_wetness_hours"],
        "pressure_drop_severity": abs(min(cur["pressure_drop_rate"] or 0.0, 0.0)),
        "stem_rot_rule_score": peak_score if disease == "stem_rot" else None,
        "anthracnose_rule_score": peak_score if disease == "anthracnose" else None,
    }


def episode_confirmed(series, peak, disease) -> bool:
    """Transparent-proxy label for one episode (see module docstring)."""
    followthrough = series[peak + 1: peak + 1 + PROXY_FOLLOWTHROUGH_HOURS]
    if not followthrough:
        return False
    if disease == "stem_rot":
        fav_count = sum(1 for h in followthrough if _stemrot_hour_score(h["soil_temp"], h["soil_moisture_pct"]) >= STEMROT_FAV_MIN)
    else:
        fav_count = sum(1 for h in followthrough if _anthracnose_hour_fav(h["temperature"], h["humidity"]))
    return fav_count >= (len(followthrough) / 2.0)


def generate_proxy_feedback(conn, min_labels_needed: int) -> int:
    """Runs the transparent-proxy bootstrap over the seeded historical series
    and inserts synthetic-but-honest 'alerts' + 'feedback' rows (is_proxy_label=1)
    so the GBM has something to train on for the demo. Idempotent: skips if
    proxy rows already exist. Returns number of rows inserted."""
    existing = conn.execute("SELECT COUNT(*) AS n FROM feedback WHERE is_proxy_label = 1").fetchone()["n"]
    if existing > 0:
        log.info("proxy feedback already bootstrapped (%d rows) — skipping", existing)
        return 0

    rows = conn.execute(
        "SELECT * FROM sensor_readings WHERE node_id = 'SEED_BARRACKPORE' ORDER BY timestamp ASC"
    ).fetchall()
    if len(rows) < 60:
        log.info("not enough seeded historical data yet (%d rows) to bootstrap proxy feedback", len(rows))
        return 0

    series = _hourly_series_from_readings(rows)
    inserted = 0

    for disease, episodes_fn in (("stem_rot", _stemrot_episodes), ("anthracnose", _anthracnose_episodes)):
        episodes = episodes_fn(series)
        for start, peak, peak_score in episodes:
            if peak + 1 >= len(series):
                continue
            confirmed = episode_confirmed(series, peak, disease)
            features = episode_features(series, start, disease, peak_score)
            cur = series[start]
            created_at = datetime.utcfromtimestamp(cur["ts"]).isoformat()
            cur_disease_score = peak_score

            cursor = conn.execute(
                """
                INSERT INTO alerts
                    (created_at, alert_type, risk_score, rule_score, peak_window_start,
                     peak_window_end, recommendation, features_json, rule_scores_json, ml_mode)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at, disease, cur_disease_score, cur_disease_score,
                    datetime.utcfromtimestamp(series[start]["ts"]).isoformat(),
                    datetime.utcfromtimestamp(series[peak]["ts"]).isoformat(),
                    "[DEMO/HISTORICAL BOOTSTRAP — proxy-labelled, not a live alert] see docs/06_FORECASTING_AND_ML.md",
                    json.dumps(features), json.dumps({"disease": disease, "score": cur_disease_score}),
                    "historical_proxy_bootstrap",
                ),
            )
            alert_id = cursor.lastrowid
            conn.execute(
                """
                INSERT INTO feedback (alert_id, farmer_action, observed_outcome, is_proxy_label)
                VALUES (?, ?, ?, 1)
                """,
                (alert_id, "confirmed" if confirmed else "not_found",
                 "proxy label: favourable conditions " + ("persisted" if confirmed else "collapsed") +
                 f" for {PROXY_FOLLOWTHROUGH_HOURS}h after episode peak (transparent proxy, not real grower feedback)"),
            )
            inserted += 1

    log.info("bootstrapped %d proxy feedback rows from real historical data (need >= %d for GBM training)",
              inserted, min_labels_needed)
    return inserted
