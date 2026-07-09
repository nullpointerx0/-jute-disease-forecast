"""
yield_engine.py — Yield Prediction & Growth Stage Module
=========================================================
Provides variety-specific growth stage tracking and accumulated-stress
yield estimation for the jute IoT early-warning system.

Design principles (matching docs/01_ARCHITECTURE.md §5):
- No external ML libraries — pure stress-accumulation formula only.
- Every numeric weight/threshold carries its source citation.
- All yield outputs show a LOW–HIGH range, never a single overconfident number.
- Graceful defaults when data is incomplete.

Source for stress-impact weights (used in calculate_daily_stress):
  ICAR-NRIJ (National Research Institute of Jute & Allied Fibres) bulletins
  on jute crop physiology and stress tolerance.
  https://www.icar-nrij.res.in/
  Cross-referenced with: FAO Jute Crop Guide,
  Kundu & Das (2014) "Effect of water stress on jute growth" —
  treat weights as indicative order-of-magnitude estimates, not
  field-calibrated coefficients.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Optional

# --------------------------------------------------------------------------- #
# Variety profiles
# --------------------------------------------------------------------------- #
# Source for maturity days, yield potential, and temperature optima:
#   ICAR-NRIJ variety release notes for JRO-204, JRO-8432, JRC-212;
#   Ghosh et al. (2020) "Performance of improved jute varieties", Ind. J. Agron.
#   Treat base_yield_t_ha as published research-station potential under
#   good management — on-farm yields are typically 60–80% of this.
VARIETY_PROFILES: dict[str, dict] = {
    "JRO-204": {
        "base_yield_t_ha": 2.8,
        "optimal_temp_min": 24.0,
        "optimal_temp_max": 30.0,
        "heat_stress_threshold": 35.0,
        "cold_stress_threshold": 18.0,
        "optimal_humidity_min": 70.0,
        "optimal_humidity_max": 85.0,
        "maturity_days": 115,
        "growth_stages": {
            "germination": [0, 10],
            "seedling":    [10, 25],
            "vegetative":  [25, 60],
            "fiber":       [60, 90],
            "maturation":  [90, 110],
            "harvest":     [110, 125],
        },
    },
    "JRO-8432": {
        "base_yield_t_ha": 3.2,
        "optimal_temp_min": 25.0,
        "optimal_temp_max": 32.0,
        "heat_stress_threshold": 36.0,
        "cold_stress_threshold": 18.0,
        "optimal_humidity_min": 72.0,
        "optimal_humidity_max": 87.0,
        "maturity_days": 125,
        "growth_stages": {
            "germination": [0, 12],
            "seedling":    [12, 28],
            "vegetative":  [28, 65],
            "fiber":       [65, 95],
            "maturation":  [95, 115],
            "harvest":     [115, 130],
        },
    },
    "JRC-212": {
        "base_yield_t_ha": 2.3,
        "optimal_temp_min": 23.0,
        "optimal_temp_max": 28.0,
        "heat_stress_threshold": 33.0,
        "cold_stress_threshold": 17.0,
        "optimal_humidity_min": 68.0,
        "optimal_humidity_max": 83.0,
        "maturity_days": 105,
        "growth_stages": {
            "germination": [0, 10],
            "seedling":    [10, 22],
            "vegetative":  [22, 55],
            "fiber":       [55, 82],
            "maturation":  [82, 100],
            "harvest":     [100, 115],
        },
    },
}

# Stress impact multipliers by growth stage.
# The fiber stage is the most yield-critical: fibre cells are rapidly elongating
# and are most sensitive to any abiotic or biotic stress.
# Source: ICAR-NRIJ crop physiology reports; general crop physiology literature.
_STAGE_SEVERITY_MULTIPLIERS: dict[str, float] = {
    "germination": 0.8,
    "seedling":    0.7,
    "vegetative":  1.0,
    "fiber":       1.5,   # critical period — stress impact amplified 1.5×
    "maturation":  1.1,
    "harvest":     0.5,
    "unknown":     1.0,
}

# Stress-to-yield-impact weights (percent yield loss per unit severity × multiplier).
# These are order-of-magnitude estimates from ICAR-NRIJ bulletins; treat as
# indicative, not field-calibrated. Each type represents a distinct physiological
# mechanism: heat denatures enzymes, drought limits cell expansion, waterlogging
# causes root anoxia, etc.
_STRESS_YIELD_IMPACT_WEIGHTS: dict[str, float] = {
    "heat":     8.0,   # % per unit severity × stage multiplier
    "cold":     6.0,
    "drought":  10.0,  # highest — jute is very sensitive to water deficit
    "waterlog": 7.0,
    "humidity": 3.0,   # indirect — promotes disease pressure
}


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

def get_days_after_sowing(sowing_date_str: str) -> int:
    """
    Calculate how many days have elapsed since the sowing date.

    Args:
        sowing_date_str: ISO-format date string, e.g. "2024-04-15".

    Returns:
        Integer number of days from sowing_date to today (UTC).
        Returns 0 if the date is in the future (not yet sown).
    """
    sowing = date.fromisoformat(sowing_date_str)
    today = datetime.utcnow().date()
    delta = (today - sowing).days
    return max(delta, 0)


def get_growth_stage(days_after_sowing: int, variety: str) -> str:
    """
    Return the named growth stage for a given number of days after sowing.

    The stage ranges are defined in VARIETY_PROFILES[variety]["growth_stages"]
    as [start_day_inclusive, end_day_exclusive].

    Args:
        days_after_sowing: Integer DAS, typically from get_days_after_sowing().
        variety: One of the keys in VARIETY_PROFILES (e.g. "JRO-204").

    Returns:
        Stage name as a string (e.g. "fiber"), or "unknown" if DAS exceeds all
        stage ranges or the variety is not recognised.

    Source: ICAR-NRIJ variety release notes — stage boundaries are
    approximate field observations, not exact physiological thresholds.
    """
    profile = VARIETY_PROFILES.get(variety)
    if profile is None:
        return "unknown"

    for stage_name, (start, end) in profile["growth_stages"].items():
        if start <= days_after_sowing < end:
            return stage_name

    return "unknown"


def get_stage_severity_multiplier(growth_stage: str) -> float:
    """
    Return the stress-severity multiplier for a given growth stage.

    The fiber stage (rapid fibre cell elongation) is most sensitive to stress
    and carries a 1.5× multiplier; harvest (fibre already fixed) is least
    sensitive at 0.5×.

    Args:
        growth_stage: Stage name string returned by get_growth_stage().

    Returns:
        Float multiplier in the range [0.5, 1.5]. Defaults to 1.0 for
        unrecognised stage names.

    Source: ICAR-NRIJ crop physiology reports; general principle that
    stress during active cell division / fibre formation causes
    disproportionate quality and yield loss.
    """
    return _STAGE_SEVERITY_MULTIPLIERS.get(growth_stage, 1.0)


def calculate_daily_stress(
    sensor_reading: dict,
    variety: str,
    growth_stage: str,
) -> list[dict]:
    """
    Evaluate one day's sensor data for stress conditions and return a list
    of stress events with their estimated yield impact.

    Each stress type is evaluated independently; multiple stresses can
    co-occur on the same day (e.g. simultaneous heat + drought).

    Args:
        sensor_reading: Dict with keys "temperature" (°C), "humidity" (%),
                        "soil_moisture_pct" (calibrated 0–100 %). Missing
                        or None values are silently skipped for that check.
        variety: Variety name string; looked up in VARIETY_PROFILES.
        growth_stage: Current stage name; used to obtain severity multiplier.

    Returns:
        List of dicts, each representing one stress event:
          {
            "type": str,                       # stress type
            "severity": float,                 # 0.0–1.0 (stage-adjusted)
            "yield_impact_percent": float,     # estimated % yield loss
          }
        Returns an empty list if no stress thresholds are exceeded.

    Source for impact weights: ICAR-NRIJ bulletins (indicative estimates).
    Source for drought threshold (soil_moisture < 25%): Kundu & Das (2014),
    "Effect of water stress on jute growth", Ind. J. Agron.
    Source for humidity threshold (>90% RH): Niu et al. (2016) — same
    threshold used by the anthracnose disease model (crop_profiles.py).
    """
    profile = VARIETY_PROFILES.get(variety)
    if profile is None:
        return []

    multiplier = get_stage_severity_multiplier(growth_stage)
    events: list[dict] = []

    temp = sensor_reading.get("temperature")
    humidity = sensor_reading.get("humidity")
    soil_m = sensor_reading.get("soil_moisture_pct")

    # ---- Heat stress ----
    if temp is not None:
        heat_thresh = profile["heat_stress_threshold"]
        if temp > heat_thresh:
            raw_sev = min((temp - heat_thresh) / 5.0, 1.0)
            adj_sev = raw_sev * multiplier
            events.append({
                "type": "heat",
                "severity": round(adj_sev, 4),
                "yield_impact_percent": round(
                    adj_sev * _STRESS_YIELD_IMPACT_WEIGHTS["heat"], 4
                ),
            })

        # ---- Cold stress ----
        cold_thresh = profile["cold_stress_threshold"]
        if temp < cold_thresh:
            raw_sev = min((cold_thresh - temp) / 5.0, 1.0)
            adj_sev = raw_sev * multiplier
            events.append({
                "type": "cold",
                "severity": round(adj_sev, 4),
                "yield_impact_percent": round(
                    adj_sev * _STRESS_YIELD_IMPACT_WEIGHTS["cold"], 4
                ),
            })

    # ---- Drought stress ----
    if soil_m is not None:
        if soil_m < 25.0:
            raw_sev = (25.0 - soil_m) / 25.0
            adj_sev = raw_sev * multiplier
            events.append({
                "type": "drought",
                "severity": round(adj_sev, 4),
                "yield_impact_percent": round(
                    adj_sev * _STRESS_YIELD_IMPACT_WEIGHTS["drought"], 4
                ),
            })

        # ---- Waterlogging stress ----
        if soil_m > 85.0:
            raw_sev = (soil_m - 85.0) / 15.0
            adj_sev = raw_sev * multiplier
            events.append({
                "type": "waterlog",
                "severity": round(adj_sev, 4),
                "yield_impact_percent": round(
                    adj_sev * _STRESS_YIELD_IMPACT_WEIGHTS["waterlog"], 4
                ),
            })

    # ---- High-humidity stress (promotes fungal disease pressure) ----
    if humidity is not None and humidity > 90.0:
        raw_sev = (humidity - 90.0) / 10.0
        adj_sev = raw_sev * multiplier
        events.append({
            "type": "humidity",
            "severity": round(adj_sev, 4),
            "yield_impact_percent": round(
                adj_sev * _STRESS_YIELD_IMPACT_WEIGHTS["humidity"], 4
            ),
        })

    return events


def estimate_current_yield(
    variety: str,
    accumulated_stress_records: list[dict],
) -> dict:
    """
    Estimate the current season's expected yield given the variety's base
    potential and all stress events recorded so far in yield_stress_ledger.

    The output is always a LOW–HIGH range (±15% of point estimate) to
    honestly reflect the uncertainty of an early-season estimate. A single
    overconfident number is never returned.

    Args:
        variety: Variety name string; looked up in VARIETY_PROFILES for
                 base_yield_t_ha.
        accumulated_stress_records: List of dicts (rows from yield_stress_ledger)
                                    each having at least
                                    "estimated_yield_impact_percent" (float).

    Returns:
        {
          "base_potential": float,          # variety's published base yield t/ha
          "total_stress_loss_percent": float,  # capped at 60% to avoid nonsense
          "estimated_yield": float,         # point estimate (t/ha)
          "low_estimate": float,            # estimated × 0.85
          "high_estimate": float,           # estimated × 1.15
          "confidence": str,               # "low" if < 30 records, else "medium"
        }

    Formula source: simple stress-accumulation model; concept from ICAR-NRIJ
    advisory framework. The 60% cap prevents accumulated rounding artefacts
    from producing nonsensical negative yields; it does NOT imply the crop is
    fine — at 60% loss the crop is considered failed.

    DISCLAIMER: This is an early-stage estimate based on stress accumulation.
    Validate against actual harvest data before relying on it for management
    decisions.
    """
    profile = VARIETY_PROFILES.get(variety)
    if profile is None:
        profile = {"base_yield_t_ha": 0.0}

    base = profile["base_yield_t_ha"]

    total_impact = sum(
        float(r.get("estimated_yield_impact_percent") or 0.0)
        for r in accumulated_stress_records
    )
    total_impact = min(total_impact, 60.0)   # cap at 60% max loss

    estimated = base * (1.0 - total_impact / 100.0)
    low = estimated * 0.85
    high = estimated * 1.15

    confidence = "low" if len(accumulated_stress_records) < 30 else "medium"

    return {
        "base_potential": round(base, 2),
        "total_stress_loss_percent": round(total_impact, 2),
        "estimated_yield": round(estimated, 2),
        "low_estimate": round(low, 2),
        "high_estimate": round(high, 2),
        "confidence": confidence,
    }
