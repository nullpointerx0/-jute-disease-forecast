# 06 — Forecasting (Model 1) & Hybrid ML (Model 2)

## Model 1 — Environmental Forecaster (LSTM)

**Job.** Pure time-series forecast of the microclimate. Knows nothing about disease. Reads the
recent history of `sensor_readings`; every 15 min writes a **48 h hourly forecast** of
temperature, humidity, and **soil temperature** to the `forecasts` table (and a
`predictions.json` for dashboards). No pressure output — this hardware generation has no
barometer (DHT22, not BME280; see `docs/02_HARDWARE.md`). `forecasts.pressure_forecast` still
exists as a DB column for backward compatibility but is always written as `NULL`.

**Actual architecture** (`services/common/forecast_model.py`, small, CPU-friendly):
- Input features (`FEATURE_COLUMNS`, per timestep): temperature, humidity, soil_temp,
  soil_moisture_pct, dew_point, leaf_wetness_hours, hour_sin, hour_cos (cyclical hour-of-day
  encoding). UV (`uv_raw`/`uv_index`) is **deliberately excluded** even though it's collected:
  it's live-hardware-only telemetry (Open-Meteo's Archive API has no historical `uv_index`
  variable, so seed/backfill data can't populate it), and training against a mostly-NULL/
  zero-filled column would be exactly the "looks like signal, isn't" input this project's
  honesty rules exist to avoid.
- Encoder: LSTM (2 layers × 64 hidden). Optional 4-head self-attention over encoder outputs.
- Decoder: Linear → ReLU → Dropout(0.1) → Linear → reshape to (horizon, n_outputs).
- Outputs (`TARGET_COLUMNS`): temperature, humidity, soil_temp (n_outputs = 3).
- Confidence: **MC-Dropout** — keep dropout active at inference, run ~50 stochastic passes,
  report mean ± 1.96·std as a 95 % band. (Do NOT fake a band with ×1.1/×0.9. If you don't do
  MC-Dropout, omit the band and say so.)
- Loss: MSE on min-max normalised features. Early stopping on validation loss.

**Honesty note.** Forecasting your own microclimate from your own recent readings is a weak
task on its own — a public weather API forecasts local weather better. Two acceptable stances,
pick one and state it:
1. **Keep the LSTM** as the ML showcase, trained/validated on real historical weather (below),
   and present it as "short-horizon on-site microclimate forecasting."
2. **Optional enhancement:** additionally pull an **Open-Meteo forecast** for the field's
   lat/long and blend/replace the LSTM's temp/humidity, because the risk engine only needs a
   *good* forecast, not necessarily a home-grown one. Soil temperature would still come from
   the LSTM/persistence since APIs don't provide root-zone temp.

Either way: **train and evaluate on real data, never synthetic sine waves.**

---

## Model 2 — Disease Risk Engine (hybrid rules + ML)

The rule layer is fully specified in `docs/05_DISEASE_MODELS.md`. This section covers the ML
correction layer and the feedback loop.

### Rule layer (baseline, always on)
Cited thresholds → per-disease 0–100 score. Works on day one with **no training data**. This is
the cold-start solution and the scientific backbone.

### ML correction layer (optional, activates with data)
- Model: `GradientBoostingClassifier` (scikit-learn).
- Input feature vector per alert (`FEATURE_KEYS` in `services/risk_engine/crop_profiles.py`):
  `hours_in_stemrot_band`, `min_soil_moisture_pct`, `consecutive_wet_hours`,
  `stem_rot_rule_score`, `anthracnose_rule_score`. (An earlier hardware generation with a
  barometer also included a pressure-drop severity term here; it was removed along with the
  rain-anticipation nudge described in `docs/05_DISEASE_MODELS.md` — no synthetic proxy was
  substituted.)
- Output: probability the alert is *genuine* (`p_genuine`).
- Correction: `corrected = rule_score * (0.5 + 0.5 * p_genuine)` — shrinks over-predictions
  toward half when the model is unsure, keeps them high when confident.
- **Graceful degradation:** if fewer than `MIN_FEEDBACK_FOR_ML` (= 30) labelled feedback
  records exist, skip ML entirely and return the rule scores unchanged. Log which mode is active.

### Feedback loop
- Each alert stores `features_json` + `rule_scores_json`.
- Grower responds via the dashboard: confirmed / not_found / not_checked.
- Retrain every 24 h: join `feedback` to `alerts`, label confirmed=1 / not_found=0
  (ignore not_checked), fit the GBM, persist to `/data/gbm_model.pkl` with a record count.

### Making the "self-learning" demonstrable WITHOUT a real farmer (required for the demo)
Because this is a demo with **public datasets only**, you will not have real grower feedback.
Generate **synthetic-but-honest labels from real historical outcomes** so the ML layer actually
trains and you can show a before/after:

1. Run the pipeline over a **real historical monsoon season** for Barrackpore (seeded weather).
2. For each alert the rule engine would have raised, derive a label from a **documented or
   modelled outcome**:
   - If a public jute-disease incidence record or extension advisory for that period/region
     indicates disease pressure → label `confirmed`; else `not_found`. If no incidence record
     exists, fall back to a **transparent proxy**: label `confirmed` when the favourable
     conditions persisted beyond the onset threshold for N more hours after the alert (i.e. the
     rule's own follow-through), and `not_found` when conditions collapsed. **Clearly document
     this proxy** — it demonstrates the mechanism, not ground-truth epidemiology.
3. Insert these as `feedback` rows (≥ 30) so the GBM trains.
4. Report **rules-only vs rules+ML** performance on a held-out slice.

State plainly in the report: with a real deployment these labels come from the grower; here
they are derived from historical data to exercise the learning mechanism.

## Constants

| Constant | Meaning | Start |
|----------|---------|-------|
| `LOOKBACK` | input timesteps to LSTM | 48 (12 h @ 15 min) |
| `FORECAST_HORIZON` | forecast steps | 48 hourly (or 192 @ 15 min, sampled hourly) |
| `MC_SAMPLES` | MC-dropout passes | 50 |
| `MIN_FEEDBACK_FOR_ML` | min labels to enable ML | 30 |
| `RETRAIN_INTERVAL` | retrain cadence | 24 h |
