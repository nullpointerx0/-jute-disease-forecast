# Changelog

Chronological record of the build, in the order things actually happened, including
bugs found and fixed only through live verification (not just code review). Dates are
approximate to the build session, not necessarily calendar-accurate.

## Initial build

- Scaffolded the full repo per `docs/00-08` and `AI_BUILD_PROMPT.md`: `.gitignore`,
  `.env.example`, `docker-compose.yml`, `services/common` (db schema, calibration,
  LSTM forecast model), `services/collector`, `services/seed_weather`,
  `services/forecaster`, `services/risk_engine` (`crop_profiles.py`, `risk_engine.py`),
  `services/dashboard` (recorder + prediction Streamlit apps), `scripts/serial_bridge`,
  `firmware/sensor`, `firmware/gateway`, `validation/validate.py`, `deploy/` tooling.
- Verified disease-threshold citations (stem rot: Marquez et al. 2021; anthracnose:
  Niu et al. 2016) before writing `crop_profiles.py`.
- Confirmed byte-identical `SensorData` struct between `sensor.ino` and `gateway.ino`,
  ESP-NOW only, with no mention anywhere of the long-range sub-GHz radio module this
  project explicitly does not use (including negated mentions in comments — reworded to
  satisfy the repo-wide grep check, which matches the bare substring regardless of context).

## Real build verification (Desktop Commander, on the actual target machine)

Found and fixed four real bugs that only surfaced by actually running the stack against
real historical data, not from reading the code:

- **Forecaster timestamp bug:** `last_ts` was timezone-aware while `risk_engine.py`
  compared it against timezone-naive strings, causing silent format-mismatch failures.
  Fixed by explicitly stripping tz-awareness (`.tz_localize(None)`) before use.
- **Critical: historical-seed vs. wall-clock mismatch.** The risk engine anchored "now"
  to `datetime.utcnow()`, but this project intentionally seeds a real historical weather
  season (e.g. Sept 2024) rather than synthetic present-day data — so every forecast
  looked like it was already in the past, and no alert ever fired. Fixed by anchoring
  "now" to the latest sensor reading's own timestamp instead of the wall clock. Verified
  live: a real alert fired correctly after the fix.
- **Alert dedup timestamp format mismatch:** `write_alert()` relied on SQLite's
  space-separated `CURRENT_TIMESTAMP` default while `recently_alerted()` compared
  against a `T`-separated ISO cutoff — the string comparison silently never matched,
  which would have defeated dedup. Fixed by explicitly setting `created_at` in matching
  ISO format everywhere.
- **Docker CUDA bloat:** default PyPI `torch` installs pulled ~2 GB of unused CUDA
  packages on the CPU-only target machine. Fixed with `ARG TARGETARCH` + conditional
  `--index-url https://download.pytorch.org/whl/cpu` on `amd64`, falling back to the
  default index on other architectures (e.g. the Raspberry-Pi-class `arm64` "stellar"
  target). Confirmed the fix dropped the torch download from 755.6 MB to 186.8 MB.

Also verified live: real Open-Meteo fetch (4392 real hourly rows), real LSTM training,
correct opposite-moisture-regime rule scoring, real GBM training/correction, real
`validate.py` metrics table output, and both dashboards responding HTTP 200 on
`localhost:8501`/`8502`.

## Remote exposure

- Exposed both Streamlit dashboards over the private tailnet via
  `tailscale serve --bg --https=<port> http://127.0.0.1:<port>`, using distinct
  `--https=` values per dashboard (an initial attempt without explicit ports both
  defaulted to 443/"/" and clobbered each other — fixed by first clearing with
  `tailscale serve --https=443 off`, then setting each dashboard's own HTTPS port
  explicitly). Verified both endpoints live and distinct via
  `tailscale serve status` and HTTP 200 checks; confirmed pre-existing unrelated serve
  entries were left untouched.

## Git

- Initialized the local git repository; excluded `stellar.md` and `.env` (secrets),
  build/runtime artifacts (`__pycache__/`, `data/`, `*.db*`, `*.pt`, `*.pkl`,
  `predictions.json`, a stray `build_log.txt` from an earlier Tee-Object mishap), and
  editor/OS cruft. Made the initial commit on `master`.
- Created a `local` branch off `master` for a laptop-only, USB-hardware variant that
  bypasses Tailscale entirely (Windows-friendly `serial_bridge.py`, no hardcoded serial
  port, local-only run docs). See that branch's own `CHANGELOG.md` for its specifics —
  it does not affect anything on `master`.

## Documentation pass

- Added `SETUP.md`, `TROUBLESHOOTING.md`, `CONTRIBUTING.md`, and this `CHANGELOG.md` at
  the repo root, covering the "stellar"/Tailscale deployment path this branch targets,
  and pointing at the `local` branch for the USB-only laptop alternative.

## Hardware generation 2: DHT22 + UV + solar tracking, WiFi ingest bridge (in progress)

Replaced the original BME280-based sensor set with a new generation, confirmed with the
project owner before implementing (never assume a hardware change):

- **Sensor swap:** DHT22 (air temp/humidity) replaces the BME280; the BME280's barometric
  pressure reading has no replacement in this generation — the anthracnose rule's
  pressure-drop rain-anticipation nudge was removed entirely rather than faked from a
  proxy signal (`services/risk_engine/crop_profiles.py`, `docs/05_DISEASE_MODELS.md`).
  `pressure`/`pressure_drop_rate` DB columns and `pressure_forecast` are kept for backward
  compatibility but are now permanently unpopulated (`NULL`).
- **New GUVA-S12SD UV sensor**, log-only: raw ADC sent by firmware, calibrated host-side
  by a new `uv_adc_to_index()` in `services/common/calibration.py`. Not wired into any
  disease score or LSTM feature — no cited jute UV threshold exists.
- **DS18B20 soil-temp probe kept**, moved from GPIO 32 to GPIO 18 to free GPIO 32 for the
  new UV sensor (both need to stay off the ESP32's WiFi-conflicted ADC2 pins).
- **New solar-tracking pan/tilt servo rig + 4-LDR quadrant**, telemetry/demo only, no
  disease relevance. Baseline open-loop sweep plus real closed-loop LDR correction that
  works around the ESP32 ADC2-vs-WiFi hardware conflict (three of four LDR pins are on
  ADC2, unreadable while ESP-NOW/WiFi is active) by briefly tearing down and restarting
  the radio around each LDR read burst. Designed fresh for this build — the reference
  project this hardware set was modeled on defined the LDR pins but never actually
  implemented periodic reads. **Not hardware-verified**; flagged as such in
  `docs/02_HARDWARE.md`.
- **Honest-failure sentinel convention added:** firmware now reports `-999.0` +
  `quality_flag=1` on a failed/out-of-range sensor read instead of any fabricated
  plausible value; the collector translates the sentinel back to a true `NULL`. Extends
  this project's no-synthetic-data rule to sensor failure handling, not just to seed data.
- **Comm architecture split by branch**, matching a reference project's two deployment
  variants: `master` now sends gateway→ingest traffic over WiFi + HTTPS to a new
  `services/bridge/` FastAPI microservice (API-key gated, exposed via Tailscale Funnel),
  which republishes to the same MQTT topic the `local` branch's `serial_bridge.py` also
  uses — the collector is transport-agnostic. `local` keeps its existing USB-serial path.
- Removed `surface_pressure` from the Open-Meteo seed fetch (`services/seed_weather/`) —
  confirmed via Open-Meteo's own Archive API docs that `uv_index` isn't available there
  either, so UV correctly stays live-hardware-only rather than being backfilled.
- Threaded the sensor-set change through the full stack: DB schema, collector, forecaster/
  LSTM feature set, risk engine, both dashboards, `validation/validate.py`, and `docs/`.
- See `CONTEXT.md` for the full decision history (AskUserQuestion rounds) and `STATUS.md`
  for exactly what remains before this generation ships on both branches.

## Yield Forecast & Season Health Monitor (hardware generation 2, both branches)

Port of the `yield_engine` subsystem from IOT_v3 reference project, integrated into both
`master` and `local` branches at git tag **v10** (commit `2de7feb` / cherry-pick `5347b82`):

- **`services/yield_engine/yield_engine.py`** — pure-Python library, zero external deps:
  - Three ICAR-NRIJ variety profiles: JRO-204 (base 2.8 t/ha), JRO-8432 (3.2 t/ha),
    JRC-212 (2.3 t/ha), with maturity-day-keyed growth stage boundaries.
  - `get_growth_stage(das, variety)` — returns the named stage from DAS.
  - `calculate_daily_stress(sensor_reading, variety, growth_stage)` — evaluates five
    independent stress types (heat, cold, drought, waterlogging, high-humidity) each with
    a stage-severity multiplier (fiber stage = 1.5×, harvest = 0.5×) and ICAR-NRIJ-sourced
    yield-impact weights (drought highest at 10 %/unit).
  - `estimate_current_yield(variety, records)` — returns LOW–HIGH range (±15 %) capped at
    60 % total loss; confidence label "low" (<30 events) or "medium".
- **`services/yield_engine/daily_stress_runner.py`** — 24-h loop service: reads yesterday's
  `AVG(temperature, humidity, soil_moisture_pct)` from `sensor_readings`, calls
  `calculate_daily_stress()`, writes to `yield_stress_ledger`. Idempotent (duplicate check
  on date). Writes a zero-stress sentinel row on stress-free days so the audit trail has no
  gaps. Never crashes — all exceptions logged, service always retries after sleep.
- **`services/common/db.py`** — two new tables added (idempotent `CREATE TABLE IF NOT EXISTS`):
  `season_config` and `yield_stress_ledger` (with date index).
- **`services/dashboard/recorder_dashboard.py`** — added 🌱 Season Setup sidebar expander:
  sowing date picker, variety dropdown (JRO-204 / JRO-8432 / JRC-212), area, irrigation type.
  Writes to `season_config` (deactivates prior rows first). Shows current active season summary.
- **`services/dashboard/prediction_dashboard.py`** — added 🌾 Yield Forecast & Season Health
  section: Season Status box (variety, sowing date, DAS, current stage with emoji), fiber-stage
  critical-period red alert, Yield Forecast box (LOW–HIGH metric, base potential, accumulated
  stress %, colour-coded progress bar 🟢/🟡/🔴), and 14-day Stress History table (colour-coded
  severity: green/orange/red).
- **`docker-compose.yml`** — added `daily_stress_runner` service (depends on `collector`;
  `STRESS_RUNNER_INTERVAL_SECONDS` tunable, default 86400).
- **`.env.example`** — added `STRESS_RUNNER_INTERVAL_SECONDS=86400` with usage note.
- All docs updated: `00_PRD.md` (req §6.7 + success criteria), `01_ARCHITECTURE.md` (data
  flow + services table), `04_DATA_MODEL.md` (full schema for both new tables), `08_BUILD_PLAN.md`
  (file tree + build step 10 + acceptance criteria).

