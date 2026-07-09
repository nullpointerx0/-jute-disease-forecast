"""
Soil-moisture calibration — the ONE place raw capacitive-sensor ADC values are
converted to a 0-100% "relative soil moisture" index (docs/04_DATA_MODEL.md
"Notes for the builder": define this in exactly one place). Both live hardware
readings (collector.py, from raw ADC via serial_bridge/MQTT) and the historical
weather seed (seed_weather.py, from Open-Meteo volumetric soil moisture) route
through this module so the stem-rot rule layer always sees the same scale.

Two-point ADC calibration (docs/02_HARDWARE.md §4):
  Record raw ADC in (a) dry air and (b) a saturated/submerged sample, store as
  SOIL_DRY_ADC / SOIL_WET_ADC. Typical capacitive sensors read a HIGHER raw ADC
  value when dry and LOWER when wet (voltage divider drops as the capacitive
  probe's dielectric changes), so SOIL_DRY_ADC > SOIL_WET_ADC is expected
  (.env.example defaults: dry=3200, wet=1400).
"""

from __future__ import annotations


def raw_adc_to_pct(raw_adc, dry_adc: float, wet_adc: float):
    """Convert a raw capacitive soil-moisture ADC reading (0-4095) to a 0-100%
    relative-wetness index using two-point calibration. Returns None if the
    raw reading or calibration points are unusable (never guesses)."""
    if raw_adc is None:
        return None
    try:
        raw = float(raw_adc)
        dry = float(dry_adc)
        wet = float(wet_adc)
    except (TypeError, ValueError):
        return None
    if dry == wet:
        return None  # uncalibrated / degenerate — refuse to fabricate a number
    pct = (dry - raw) / (dry - wet) * 100.0
    return max(0.0, min(100.0, pct))


# Open-Meteo's soil_moisture_7_to_28cm is volumetric water content (m3/m3),
# not a 0-100% index. There is no field-capacity/wilting-point measurement for
# the Barrackpore field in this project, so we cannot do a true two-point
# calibration for the historical seed the way we can for the physical ADC
# sensor. Instead we linearly rescale against a documented plausible range for
# loam/clay-loam soils (FAO irrigation & drainage guidance: readily available
# water for loams sits roughly between wilting point ~0.05 m3/m3 and a wet
# upper bound ~0.45 m3/m3 near saturation). This is an approximation and is
# called out as such in docs/07_VALIDATION.md's honesty checklist and in
# seed_weather.py — it is NOT the same calibration as the physical sensor's
# two-point ADC calibration, only an analogous 0-100% rescaling so the same
# rule thresholds (e.g. "<60% moisture") are comparable in kind.
SEED_VWC_MIN = 0.05
SEED_VWC_MAX = 0.45


def seed_vwc_to_pct(vwc):
    """Rescale Open-Meteo volumetric soil water content (m3/m3) to an
    approximate 0-100% relative-wetness index. See module docstring/comment
    above for the documented approximation and its limits."""
    if vwc is None:
        return None
    pct = (float(vwc) - SEED_VWC_MIN) / (SEED_VWC_MAX - SEED_VWC_MIN) * 100.0
    return max(0.0, min(100.0, pct))


# ---------------------------------------------------------------------------
# UV (GUVA-S12SD) calibration — same "one place" rule as soil moisture above.
# The firmware (firmware/sensor/sensor.ino) sends the RAW ADC value only; this
# is the one place it gets converted to a UV index. Formula and default
# constants match the GUVA-S12SD datasheet approximation used by the prior
# SmartAgri project this build's sensor set is derived from:
#   Vout      = raw_adc / 4095 * UV_VREF_V
#   uv_index  = (Vout - UV_DARK_V) / UV_SLOPE_V   (clamped to >= 0)
#
# UV logging is currently raw-data-only: no disease model in
# docs/05_DISEASE_MODELS.md cites a UV threshold for jute stem rot or
# anthracnose, so uv_index is stored and shown on the recorder dashboard but
# is NOT a risk_engine input. Do not wire it into scoring without first
# finding and citing a real source, per this project's honesty rules.
UV_VREF_V = 3.3
UV_DARK_V = 0.10
UV_SLOPE_V = 0.10


def uv_adc_to_index(raw_adc, vref_v: float = UV_VREF_V, dark_v: float = UV_DARK_V,
                     slope_v: float = UV_SLOPE_V):
    """Convert a raw GUVA-S12SD ADC reading (0-4095) to an approximate UV
    index. Returns None if the raw reading is unusable (never guesses)."""
    if raw_adc is None:
        return None
    try:
        raw = float(raw_adc)
        vref = float(vref_v)
        dark = float(dark_v)
        slope = float(slope_v)
    except (TypeError, ValueError):
        return None
    if slope == 0:
        return None  # uncalibrated / degenerate — refuse to fabricate a number
    vout = raw / 4095.0 * vref
    idx = (vout - dark) / slope
    return max(0.0, idx)
