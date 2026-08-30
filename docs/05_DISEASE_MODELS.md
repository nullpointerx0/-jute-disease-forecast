# 05 — Disease Models (the scientific core)

This is the auditable heart of the project. Every threshold below is drawn from published
literature and **must be cited in code** (docstring/comment on each scoring function). Scores
are 0–100. The engine is **crop-configurable**: these thresholds live in a jute profile, not
inlined. Jute is the one *validated* profile; other crops are stubs.

> Important scientific note: jute's two flagship diseases are driven by **opposite moisture
> regimes**. Stem rot likes **hot, dry** soil (stress-driven, soil-borne). Anthracnose likes
> **warm, wet** foliage. This is why the DS18B20 soil probe matters and why the rule layer is
> non-trivial. Do not collapse them into one "high humidity = bad" rule.

---

## Profile: JUTE

### Agronomic context (for growth-stress gating and the demo window)

- Jute grows in warm humid climate; optimal air temperature ~24–37 °C (ideal ~34 °C); growth
  is hindered below 20 °C or above 40 °C. Requires ~120–150 cm rainfall and 80–90 % RH during
  growth. Sown Mar–May in West Bengal, harvested ~120 days later (roughly Jul–Sep).
  Sources: general jute agronomy references (see Sources at end).
- Implication: the disease season overlaps the monsoon; the seed-data window should cover a
  real Apr–Sep period for Barrackpore (see `docs/07_VALIDATION.md`).

---

### Disease 1 — Stem rot / charcoal rot (*Macrophomina phaseolina*)

**Mechanism.** Soil-borne fungus surviving as microsclerotia (viable 4+ years). Microsclerotia
germinate and infect roots/lower stem; disease is a **heat-and-drought-stress** disease —
symptoms are more severe under high temperature AND low soil moisture. Progresses from leaf
yellowing → wilting → death.

**Cited thresholds.**
- Microsclerotia germination / mycelial development optimal at **soil temperature 28–35 °C**;
  reduced below 25 °C or in excessively wet soil.
- Substantial disease under **high temperature (30–35 °C) + low soil moisture (< ~60 %)**;
  **low soil moisture is the more important predisposing factor** than temperature.
  Sources: Frontiers/PMC review of *M. phaseolina*; charcoal-rot temperature/moisture studies
  (see Sources).

**Scoring logic (rule layer).** Use **forecast soil temperature** and **measured/forecast soil
moisture %**. Accumulate a per-hour severity contribution over the 48 h horizon:

```
for each forecast hour:
    soil_t = soil_temp_forecast (°C)
    soil_m = soil_moisture_pct  (0..100, lower = drier = more stress)

    # Temperature favourability (germination band 28–35 °C)
    if 28 <= soil_t <= 35:      temp_fav = 1.0
    elif 25 <= soil_t < 28:     temp_fav = 0.5        # sub-optimal but active
    elif 35 < soil_t <= 38:     temp_fav = 0.7        # still hot, slightly past optimum
    else:                       temp_fav = 0.0

    # Moisture stress (drier favours charcoal rot; <60% is the documented stress zone)
    if soil_m < 40:             moist_stress = 1.0     # strong drought stress
    elif soil_m < 60:           moist_stress = 0.6     # moderate stress
    else:                       moist_stress = 0.1     # wet soil suppresses

    hour_score = temp_fav * moist_stress               # 0..1
    accumulate hour_score

risk = min( accumulated / STEMROT_ONSET_UNITS * 100 , 100 )
# STEMROT_ONSET_UNITS: number of favourable-hour-units correlating with onset.
# Start at 12 (i.e. ~half a day of strongly favourable conditions) and tune on validation.
```

- Key point for defensibility: stem rot risk **rises as soil dries under heat**, the inverse of
  foliar-fungus logic. Make this explicit in code comments.
- `soil_moisture_pct` must be the **calibrated** value (see hardware calibration). If only raw
  ADC exists, convert first.

**Recommendation strings.**
- high (>70): "High charcoal-rot risk: relieve drought stress — irrigate to raise root-zone
  soil moisture above the stress threshold; avoid mid-day water deficit; scout lower stems for
  greyish shredded tissue / microsclerotia."
- medium (40–70): "Rising charcoal-rot risk: monitor soil moisture; plan irrigation to prevent
  drought stress; inspect lower stem bases."

---

### Disease 2 — Anthracnose (*Colletotrichum corchori*)

**Mechanism.** Foliar/stem fungus; classic wet-period pathogen. Spores germinate and infect
under warm temperatures with high humidity or prolonged leaf wetness; rain and dense canopy
favour it; polycyclic with infection cycles repeating ~every 5–7 days.

**Cited thresholds.**
- Optimal temperature **20–30 °C** (most intense ~26–28 °C).
- Infection requires **high humidity (> 90–95 %) or prolonged leaf wetness**; *Colletotrichum*
  growth favoured above ~20 °C and ~95 % RH.
  Sources: jute anthracnose disease references; *Colletotrichum* pre-infection modelling
  studies (see Sources).

**Scoring logic (rule layer).** Use forecast air temperature + humidity, plus measured
`leaf_wetness_hours`. Two pathways (take the stronger):

```
# Pathway A — humid warm hours over the horizon
favh = count of forecast hours where (20 <= temp <= 30) and (humidity > 90)
score_A = favh / ANTHRAC_HORIZON_HOURS * 100          # ANTHRAC_HORIZON_HOURS ~ 24

# Pathway B — sustained leaf wetness in the warm band (germination pathway)
# Uses measured leaf_wetness_hours (last 12 h) and current/near-term temperature.
if leaf_wetness_hours >= 8 and (20 <= near_term_temp <= 30):
    score_B = 60 + min(leaf_wetness_hours - 8, 12) * 3   # ramps up with duration
else:
    score_B = 0

risk = min(max(score_A, score_B), 100)
```

- Peak window = the contiguous block of forecast hours meeting Pathway A conditions with the
  highest mean score.
- An earlier hardware generation (with a barometer) added a rain-anticipation nudge here
  (falling pressure → imminent wetting → raise risk slightly). This build has no barometer
  (DHT22, not BME280 — see `docs/02_HARDWARE.md`) so that nudge has been removed entirely
  rather than faked from a proxy signal. If a future hardware generation adds pressure back,
  reintroduce the nudge as its own cited, testable term — don't silently derive "pressure drop"
  from something else.

**Recommendation strings.**
- high (>70): "High anthracnose risk: apply preventive foliar control before the wet window;
  improve canopy airflow (thinning/spacing); avoid overhead wetting; scout leaves/stems for
  sunken dark lesions and dieback."
- medium (40–70): "Rising anthracnose risk: scout foliage for lesions; prepare preventive
  spray; improve air circulation in dense canopy."

---

## Engine mechanics (shared across diseases)

- Run every 15 min. Pull the 48 h `forecasts` and the last 12 h of `sensor_readings`.
- Compute rule scores per disease. Apply optional ML correction (see `06_FORECASTING_AND_ML.md`).
- If a corrected score exceeds `RISK_ALERT_THRESHOLD` (start at 40), find the peak-risk window,
  generate the recommendation, and write an alert — **deduplicated** within a 6 h window per
  disease (don't spam).
- Persist `features_json` and `rule_scores_json` on each alert for later ML training.

## Tunable constants (expose as config, tune on validation)

| Constant | Meaning | Start value |
|----------|---------|-------------|
| `STEMROT_ONSET_UNITS` | favourable-hour-units → stem-rot onset | 12 |
| `ANTHRAC_HORIZON_HOURS` | normaliser for anthracnose pathway A | 24 |
| `RISK_ALERT_THRESHOLD` | score above which an alert fires | 40 |
| `ALERT_DEDUP_HOURS` | suppress duplicate alerts per disease | 6 |
| `LEAF_WET_HOURS_TRIGGER` | sustained wetness trigger (pathway B) | 8 |

## Honesty guardrails

- These are **favourability / risk-index** models grounded in published optima, not a
  field-calibrated forecast with a validated false-positive rate for jute specifically. Say so
  in the report. The stem-rot thresholds in particular come from *M. phaseolina* on several
  hosts (soybean/sorghum/jute); note the cross-host provenance.
- Do not present rule output as measured accuracy. Accuracy claims come only from the
  validation procedure in `docs/07_VALIDATION.md`.

## Sources (put the real URLs into code citations too)

- *Macrophomina phaseolina* — General Characteristics of Pathogenicity and Methods of Control,
  Frontiers in Plant Science (2021): https://www.frontiersin.org/journals/plant-science/articles/10.3389/fpls.2021.634397/full
- *Macrophomina phaseolina* review, PMC: https://pmc.ncbi.nlm.nih.gov/articles/PMC8100579/
- Charcoal rot temperature/soil-moisture effects (sorghum) — EurekaMag summary:
  https://eurekamag.com/research/024/586/024586238.php
- Diseases of Jute (anthracnose *Colletotrichum corchori*), teaching note (PDF):
  https://gau.edu.bd/tanbir/wp-content/uploads/sites/170/2021/09/14-Diseases-of-Jute.pdf
- *Colletotrichum* spp. associated with jute anthracnose, PMC:
  https://pmc.ncbi.nlm.nih.gov/articles/PMC4848545/
- Jute cultivation conditions (temp/RH/rainfall/sowing): YourArticleLibrary; Wikipedia
  "Jute cultivation"; tractorkarvan jute guide (see `docs/07_VALIDATION.md` for exact links).

Each threshold constant carries its citation (author/year where available) as a code comment
next to its definition in `crop_profiles.py`, so the scoring logic and its scientific
justification never drift apart.
