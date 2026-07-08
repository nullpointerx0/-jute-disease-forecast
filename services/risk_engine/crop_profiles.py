"""
Crop-configurable disease profiles — the scientific core of this project
(docs/05_DISEASE_MODELS.md). risk_engine.py MUST dispatch through this module
and never inline crop- or disease-specific thresholds; adding a new crop
means adding a profile + scoring functions here, not editing the engine
(docs/01_ARCHITECTURE.md §5 "Crop-configurable").

JUTE is the one VALIDATED profile (see docs/07_VALIDATION.md). Every other
crop below is an explicit STUB: it returns no scores and says so, rather than
silently reusing jute's thresholds on a different crop.

Every threshold constant below carries its literature citation as a comment,
copied from docs/05_DISEASE_MODELS.md "Sources", per the build spec's
"copy the citation next to the constant in code" requirement.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


# --------------------------------------------------------------------------- #
# JUTE — validated profile
# --------------------------------------------------------------------------- #
#
# Scientific framing (docs/05_DISEASE_MODELS.md): jute's two flagship diseases
# are driven by OPPOSITE moisture regimes. Stem rot favours hot+DRY soil
# (stress-driven, soil-borne). Anthracnose favours warm+WET foliage. Do not
# collapse these into a single "high humidity = bad" rule.

# ---- Stem rot / charcoal rot (Macrophomina phaseolina) ----
#
# Citation (temperature band + moisture-stress interaction):
#   Marquez, N., Giachero, M. L., Declerck, S., & Ducasse, D. A. (2021).
#   "Macrophomina phaseolina: General Characteristics of Pathogenicity and
#   Methods of Control." Frontiers in Plant Science, 12:634397.
#   https://doi.org/10.3389/fpls.2021.634397
#   (mirrored: https://pmc.ncbi.nlm.nih.gov/articles/PMC8100579/)
#   — microsclerotia germination/mycelial development optimal ~28-35 degC,
#     reduced below 25 degC or in excessively wet soil; substantial disease
#     under high temperature (30-35 degC) + low soil moisture (<~60%), with
#     low soil moisture noted as the MORE important predisposing factor.
# Additional corroborating source (cross-host: sorghum charcoal rot
# temperature/soil-moisture interaction) — cross-host provenance noted
# honestly per docs/05 "Honesty guardrails":
#   Charcoal rot temperature/soil-moisture effects (sorghum), EurekaMag
#   summary: https://eurekamag.com/research/024/586/024586238.php
STEMROT_TEMP_OPTIMAL_LOW = 28.0    # degC, germination band lower bound
STEMROT_TEMP_OPTIMAL_HIGH = 35.0   # degC, germination band upper bound
STEMROT_TEMP_SUBOPTIMAL_LOW = 25.0  # degC, "active but sub-optimal" lower bound
STEMROT_TEMP_HOT_EXTEND_HIGH = 38.0  # degC, "still hot, past optimum" upper bound
STEMROT_MOISTURE_SEVERE_PCT = 40.0   # % — below this: strong drought stress
STEMROT_MOISTURE_STRESS_PCT = 60.0   # % — documented stress threshold in the literature
STEMROT_ONSET_UNITS_DEFAULT = 12     # favourable-hour-units correlating with onset (tune on validation)

# ---- Anthracnose (Colletotrichum corchori) ----
#
# Citation (temperature optimum + humidity/leaf-wetness requirement):
#   Niu, X., Gao, H., Qi, J., Chen, M., Tao, A., Xu, J., Dai, Z., & Su, J.
#   (2016). "Colletotrichum species associated with jute (Corchorus
#   capsularis L.) anthracnose in southeastern China." Scientific Reports,
#   6:25179. https://doi.org/10.1038/srep25179
#   (mirrored: https://pmc.ncbi.nlm.nih.gov/articles/PMC4848545/)
#   — optimal temperature 20-30 degC (most intense ~26-28 degC); infection
#     requires high humidity (>90-95% RH) or prolonged leaf wetness.
# Additional teaching-note source (agronomic context / symptomology):
#   "Diseases of Jute" teaching note, Sher-e-Bangla Agricultural University:
#   https://gau.edu.bd/tanbir/wp-content/uploads/sites/170/2021/09/14-Diseases-of-Jute.pdf
ANTHRAC_TEMP_LOW = 20.0             # degC, optimal band lower bound
ANTHRAC_TEMP_HIGH = 30.0            # degC, optimal band upper bound
ANTHRAC_HUMIDITY_PCT = 90.0         # % RH, infection-favouring threshold
ANTHRAC_HORIZON_HOURS_DEFAULT = 24  # normaliser for pathway A
LEAF_WET_HOURS_TRIGGER_DEFAULT = 8  # sustained-wetness trigger, pathway B

# The following pressure-drop "rain is coming soon" nudge is an ENGINEERING
# HEURISTIC, not a literature-cited threshold — flagged explicitly so it is
# never mistaken for a cited constant. It only ever adds a small, capped
# nudge; it cannot by itself cross the alert threshold.
ANTHRAC_RAIN_NUDGE_PRESSURE_DROP_HPA = -1.5  # hPa over 3h considered "incoming front"
ANTHRAC_RAIN_NUDGE_POINTS = 5.0


@dataclass
class DiseaseThresholds:
    """Bag of tunables for one disease; engine-level constants (alert
    threshold, dedup window) live one level up in risk_engine.py since they
    are not disease-specific."""
    name: str
    pathogen: str
    citation: str


JUTE_STEM_ROT = DiseaseThresholds(
    name="stem_rot",
    pathogen="Macrophomina phaseolina",
    citation="Marquez et al. 2021, Frontiers in Plant Science 12:634397, https://doi.org/10.3389/fpls.2021.634397",
)
JUTE_ANTHRACNOSE = DiseaseThresholds(
    name="anthracnose",
    pathogen="Colletotrichum corchori",
    citation="Niu et al. 2016, Scientific Reports 6:25179, https://doi.org/10.1038/srep25179",
)


def _stemrot_hour_score(soil_temp: Optional[float], soil_moisture_pct: Optional[float]) -> float:
    """One forecast hour's contribution to stem-rot risk (docs/05_DISEASE_MODELS.md
    "Scoring logic"). Returns 0..1. Missing inputs contribute 0 (never guessed)."""
    if soil_temp is None or soil_moisture_pct is None:
        return 0.0

    if STEMROT_TEMP_OPTIMAL_LOW <= soil_temp <= STEMROT_TEMP_OPTIMAL_HIGH:
        temp_fav = 1.0
    elif STEMROT_TEMP_SUBOPTIMAL_LOW <= soil_temp < STEMROT_TEMP_OPTIMAL_LOW:
        temp_fav = 0.5
    elif STEMROT_TEMP_OPTIMAL_HIGH < soil_temp <= STEMROT_TEMP_HOT_EXTEND_HIGH:
        temp_fav = 0.7
    else:
        temp_fav = 0.0

    # Moisture STRESS — the inverse of a typical foliar-fungus rule: DRIER
    # favours this disease. Do not "fix" this to reward high moisture.
    if soil_moisture_pct < STEMROT_MOISTURE_SEVERE_PCT:
        moist_stress = 1.0
    elif soil_moisture_pct < STEMROT_MOISTURE_STRESS_PCT:
        moist_stress = 0.6
    else:
        moist_stress = 0.1

    return temp_fav * moist_stress


def score_stem_rot(forecast_hours: list[dict], onset_units: float = STEMROT_ONSET_UNITS_DEFAULT) -> dict:
    """forecast_hours: ordered list of dicts with 'forecast_for' (ISO str),
    'soil_temp_forecast', 'soil_moisture_pct' (calibrated %, from the
    latest measured reading blended forward, or forecast if/when available).
    Returns dict with score (0..100), per-hour breakdown, and the
    highest-scoring contiguous peak window."""
    per_hour = []
    for h in forecast_hours:
        s = _stemrot_hour_score(h.get("soil_temp_forecast"), h.get("soil_moisture_pct"))
        per_hour.append(s)

    accumulated = sum(per_hour)
    risk = min(accumulated / onset_units * 100.0, 100.0) if onset_units > 0 else 0.0

    peak_window = _best_contiguous_window(per_hour, forecast_hours, min_score=0.05)
    return {
        "disease": "stem_rot",
        "score": risk,
        "per_hour": per_hour,
        "peak_window": peak_window,
        "citation": JUTE_STEM_ROT.citation,
    }


def _anthracnose_hour_fav(temp: Optional[float], humidity: Optional[float]) -> bool:
    if temp is None or humidity is None:
        return False
    return (ANTHRAC_TEMP_LOW <= temp <= ANTHRAC_TEMP_HIGH) and (humidity > ANTHRAC_HUMIDITY_PCT)


def score_anthracnose(forecast_hours: list[dict], leaf_wetness_hours: float, near_term_temp: Optional[float],
                       pressure_drop_rate: Optional[float] = None,
                       horizon_hours: float = ANTHRAC_HORIZON_HOURS_DEFAULT,
                       leaf_wet_trigger: float = LEAF_WET_HOURS_TRIGGER_DEFAULT) -> dict:
    """Two pathways, stronger one wins (docs/05_DISEASE_MODELS.md):
    A) count of forecast hours in the warm+humid band, normalised by horizon.
    B) sustained measured leaf wetness (>= trigger hours) while near-term temp
       is in the favourable band — the germination pathway.
    Optional small nudge if a pressure drop signals imminent wetting AND the
    near-term temperature is already in band (engineering heuristic, flagged
    as such above — never literature-cited, never enough on its own to cross
    the alert threshold from zero)."""
    fav_flags = [_anthracnose_hour_fav(h.get("temp_forecast"), h.get("humidity_forecast")) for h in forecast_hours]
    favh = sum(1 for f in fav_flags if f)
    score_a = (favh / horizon_hours) * 100.0 if horizon_hours > 0 else 0.0

    score_b = 0.0
    temp_in_band = near_term_temp is not None and ANTHRAC_TEMP_LOW <= near_term_temp <= ANTHRAC_TEMP_HIGH
    if leaf_wetness_hours >= leaf_wet_trigger and temp_in_band:
        score_b = 60.0 + min(leaf_wetness_hours - leaf_wet_trigger, 12.0) * 3.0

    risk = max(score_a, score_b)

    nudge_applied = False
    if (pressure_drop_rate is not None and pressure_drop_rate <= ANTHRAC_RAIN_NUDGE_PRESSURE_DROP_HPA
            and temp_in_band and risk > 0):
        risk = min(risk + ANTHRAC_RAIN_NUDGE_POINTS, 100.0)
        nudge_applied = True

    risk = min(risk, 100.0)

    per_hour = [100.0 if f else 0.0 for f in fav_flags]  # for peak-window search (pathway A)
    peak_window = _best_contiguous_window(per_hour, forecast_hours, min_score=1.0)

    return {
        "disease": "anthracnose",
        "score": risk,
        "score_pathway_a": score_a,
        "score_pathway_b": score_b,
        "rain_nudge_applied": nudge_applied,
        "peak_window": peak_window,
        "citation": JUTE_ANTHRACNOSE.citation,
    }


def _best_contiguous_window(per_hour_scores: list[float], forecast_hours: list[dict], min_score: float):
    """Find the contiguous run of favourable hours (score > min_score) with
    the highest total score, and return its (start, end) forecast_for
    timestamps. Returns (None, None) if no hour is favourable."""
    best_start, best_end, best_sum = None, None, 0.0
    cur_start, cur_sum = None, 0.0
    for i, s in enumerate(per_hour_scores):
        if s > min_score:
            if cur_start is None:
                cur_start, cur_sum = i, 0.0
            cur_sum += s
            if cur_sum > best_sum:
                best_sum = cur_sum
                best_start, best_end = cur_start, i
        else:
            cur_start, cur_sum = None, 0.0

    if best_start is None:
        return None, None
    return forecast_hours[best_start]["forecast_for"], forecast_hours[best_end]["forecast_for"]


def recommendation_for(disease: str, score: float) -> str:
    """Recommendation strings copied verbatim from docs/05_DISEASE_MODELS.md
    so the alert always carries an agronomically-grounded, cited action."""
    if disease == "stem_rot":
        if score > 70:
            return ("High charcoal-rot risk: relieve drought stress — irrigate to raise "
                    "root-zone soil moisture above the stress threshold; avoid mid-day water "
                    "deficit; scout lower stems for greyish shredded tissue / microsclerotia. "
                    f"[{JUTE_STEM_ROT.citation}]")
        return ("Rising charcoal-rot risk: monitor soil moisture; plan irrigation to prevent "
                f"drought stress; inspect lower stem bases. [{JUTE_STEM_ROT.citation}]")
    if disease == "anthracnose":
        if score > 70:
            return ("High anthracnose risk: apply preventive foliar control before the wet "
                    "window; improve canopy airflow (thinning/spacing); avoid overhead wetting; "
                    "scout leaves/stems for sunken dark lesions and dieback. "
                    f"[{JUTE_ANTHRACNOSE.citation}]")
        return ("Rising anthracnose risk: scout foliage for lesions; prepare preventive spray; "
                f"improve air circulation in dense canopy. [{JUTE_ANTHRACNOSE.citation}]")
    return "No recommendation available for this disease/crop combination."


# --------------------------------------------------------------------------- #
# Profile registry
# --------------------------------------------------------------------------- #

def _jute_score_all(forecast_hours, recent, engine_config) -> dict:
    stem = score_stem_rot(forecast_hours, onset_units=engine_config.get("STEMROT_ONSET_UNITS", STEMROT_ONSET_UNITS_DEFAULT))
    anthrac = score_anthracnose(
        forecast_hours,
        leaf_wetness_hours=recent.get("leaf_wetness_hours", 0.0),
        near_term_temp=recent.get("near_term_temp"),
        pressure_drop_rate=recent.get("pressure_drop_rate"),
        horizon_hours=engine_config.get("ANTHRAC_HORIZON_HOURS", ANTHRAC_HORIZON_HOURS_DEFAULT),
        leaf_wet_trigger=engine_config.get("LEAF_WET_HOURS_TRIGGER", LEAF_WET_HOURS_TRIGGER_DEFAULT),
    )
    return {"stem_rot": stem, "anthracnose": anthrac}


def _stub_score_all(forecast_hours, recent, engine_config) -> dict:
    return {}


@dataclass
class CropProfile:
    crop: str
    validated: bool
    diseases: list
    score_all: callable
    note: str = ""


CROP_PROFILES = {
    "jute": CropProfile(
        crop="jute",
        validated=True,
        diseases=["stem_rot", "anthracnose"],
        score_all=_jute_score_all,
        note="Validated profile — see docs/05_DISEASE_MODELS.md and docs/07_VALIDATION.md.",
    ),
    # --- Stubs: architecture proves out crop-configurability; NOT validated. ---
    "tomato": CropProfile(
        crop="tomato", validated=False, diseases=[], score_all=_stub_score_all,
        note="Stub only — no thresholds implemented. Do not use for real tomato risk decisions.",
    ),
    "rice": CropProfile(
        crop="rice", validated=False, diseases=[], score_all=_stub_score_all,
        note="Stub only — no thresholds implemented. Do not use for real rice risk decisions.",
    ),
}


def get_profile(crop: str) -> CropProfile:
    profile = CROP_PROFILES.get(crop)
    if profile is None:
        raise ValueError(f"Unknown crop profile '{crop}'. Known: {list(CROP_PROFILES)}")
    return profile


# --------------------------------------------------------------------------- #
# Shared ML feature schema (docs/06_FORECASTING_AND_ML.md "Model 2 ... ML
# correction layer"): ONE feature vector per alert, containing extracted
# conditions plus EACH disease's rule score, regardless of which disease
# triggered the alert. Centralised here so risk_engine.py (live alerts) and
# demo_feedback.py (historical/proxy bootstrap alerts) can never drift apart.
# --------------------------------------------------------------------------- #

FEATURE_KEYS = [
    "hours_in_stemrot_band",
    "min_soil_moisture_pct",
    "consecutive_wet_hours",
    "pressure_drop_severity",
    "stem_rot_rule_score",
    "anthracnose_rule_score",
]


def vectorize_features(features: dict) -> list:
    """Order + default-fill a features dict into a fixed-length numeric
    vector for the GBM. Missing/None values become 0.0 — an explicit,
    documented choice (not a guess at a "real" value)."""
    return [float(features.get(k) or 0.0) for k in FEATURE_KEYS]
