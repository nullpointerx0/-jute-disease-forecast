# 00 — Product Requirements Document (PRD)

## 1. Problem

Jute is a humid-tropical **cash crop** and the primary income source for millions of small
farmers in eastern India and Bangladesh. Its fibre yield and quality are cut by fungal
disease, and — as with most crops — by the time a farmer *sees* symptoms (leaf yellowing,
lesions, dieback), the outbreak is established and hard to stop. Fungicide and cultural
control are far more effective **before** visible infection.

These diseases are not random: each pathogen has a well-characterised environmental
"comfort zone" of temperature, moisture, and (for foliar fungi) leaf wetness. If we can
**measure the field microclimate** and **forecast it 24–48 h ahead**, we can predict an
outbreak before the plant shows any sign, and hit the preventive window.

**Thesis:** turn a weather-forecasting problem into a *disease-forecasting* problem using
validated epidemiological thresholds, on cheap edge hardware, with no cloud dependency.

## 2. Why jute (framing)

- Economically meaningful: protecting the fibre protects the farmer's margin — a direct
  "crop health → profit" story.
- Genuinely humid-climate crop → microclimate sensing is legitimately relevant.
- Less crowded than tomato/potato disease prediction → higher novelty.
- The two flagship diseases are driven by **different mechanisms**, which the sensor suite
  now covers (see §4), making the rule layer non-trivial and defensible.

## 3. Target diseases (v1)

| Disease | Pathogen | Primary driver | Sensors used |
|---------|----------|----------------|--------------|
| **Stem rot / charcoal rot** | *Macrophomina phaseolina* | High **soil temperature** + **low soil moisture** (heat/drought stress); soil-borne | DS18B20 soil temp + calibrated soil moisture |
| **Anthracnose** | *Colletotrichum corchori* | Warm air temp + **high humidity / leaf wetness**; foliar | DHT22 temp/humidity + leaf-wetness proxy + dew point |

Stem rot is the odd-one-out that makes the project interesting: unlike classic foliar fungi
it is favoured by **dry** soil under heat stress, not wetness. Full thresholds and citations
in `docs/05_DISEASE_MODELS.md`.

## 4. Users

- **Primary:** a jute grower / field manager who receives risk alerts and acts (scout, adjust
  irrigation to relieve drought stress, apply preventive control).
- **Secondary:** an agronomist / extension officer auditing *why* the system raised an alert
  (every alert traces to a cited threshold).
- **Demo/evaluator:** the EL examiner, who must be able to see the end-to-end pipeline run on
  real data and verify the science.

## 5. Goals & non-goals

**Goals**
- Predict per-disease outbreak risk (0–100) 24–48 h ahead from measured + forecast microclimate.
- Explain each alert with the triggering conditions and a cited agronomic recommendation.
- Run entirely on-site (edge + local fog); no mandatory cloud.
- Be **auditable**: every threshold cites a published source.
- Improve per-field over time via a grower-feedback loop (designed; see §7 of ML doc).

**Non-goals (v1)**
- Not a plant-image / computer-vision disease detector (different modality).
- Not a fibre-quality grader (needs harvest-outcome labels we don't have).
- Not an automated sprayer/irrigation controller (no actuator in this hardware build).
- Not a multi-crop validated product — jute is the one validated profile; others are stubs.

## 6. Functional requirements

1. Sensor node samples microclimate every 15 min and computes on-device derived signals
   (dew point, leaf-wetness flag).
2. Data reaches a local SQLite store via ESP-NOW → gateway serial → MQTT → collector.
3. A forecaster produces a 48 h hourly forecast of temp/humidity (+ soil temp); no pressure output in this hardware generation (DHT22, no barometer).
4. A risk engine scores each target disease using cited rule thresholds, optionally corrected
   by an ML layer trained on feedback.
5. Alerts above a threshold are persisted with a peak-risk window and a recommendation, and
   shown on a dashboard.
6. A grower can respond to an alert (confirmed / not-found / not-checked); responses are stored
   and used to retrain the ML correction layer.
7. A **yield forecast & season health monitor** (`services/yield_engine/`) tracks crop growth
   stage (DAS-based), accumulates daily abiotic stress events (heat, cold, drought, waterlogging,
   high-humidity), and estimates end-of-season yield as a LOW–HIGH range (never a single number)
   using ICAR-NRIJ stress-impact weights. The season is configured once per growing cycle
   (sowing date, variety, area, irrigation type) in the Recorder dashboard sidebar.

## 7. Success criteria (for the EL demo)

- `docker compose up -d` brings the whole stack up cleanly.
- The database is seeded with **real historical weather** for Barrackpore, not synthetic data.
- The risk engine produces per-disease scores and at least one explained alert on that data.
- A validation script reports, on a held-out real-weather period, how many hours/days ahead
  each disease's risk crossed threshold relative to the modelled favourable window
  (see `docs/07_VALIDATION.md`).
- The yield engine (`daily_stress_runner`) runs and writes to `yield_stress_ledger`; the
  Prediction dashboard's Yield Forecast & Season Health section shows season status, a
  LOW–HIGH yield range, and a colour-coded stress history table.
- Documentation states honestly what is validated vs. designed-but-inactive.
- No claim of accuracy rests on self-generated/synthetic data. The radio between sensor and gateway is **ESP-NOW** — it must never be labelled with the name of the long-range sub-GHz module it is not (`make grep-check` enforces this).

## 8. Constraints

- **Hardware is fixed** (see README locked decisions). Software is otherwise unconstrained.
- **Backward-compatibility mindset:** the data model must tolerate old and new firmware field
  names during any transition, and must add columns with defaults rather than dropping tables.
- Offline-first: the pipeline must run without internet after the historical-weather seed is
  fetched once. (Live weather-API forecasting is an optional enhancement, see ML doc.)
