# 08 — System Overview, File Tree & Verification Checklist

## File tree

```
IOT_v2/
├── docker-compose.yml
├── .env.example
├── firmware/
│   ├── sensor/sensor.ino            # DHT22 + DS18B20 + soil + UV + battery + pan/tilt/LDR, ESP-NOW TX
│   └── gateway/
│       ├── gateway.ino              # master: ESP-NOW RX → WiFi HTTPS POST to bridge service
│       └── config.example.h         # placeholder WiFi/bridge/API-key template (copy to config.h, git-ignored)
├── scripts/
│   └── serial_bridge/
│       ├── serial_bridge.py         # local branch only: serial → enrich → MQTT
│       └── requirements.txt
├── services/
│   ├── mosquitto/mosquitto.conf
│   ├── bridge/                       # master only: FastAPI HTTPS ingest (API-key gated → MQTT)
│   │   ├── app.py  Dockerfile  requirements.txt
│   ├── collector/                   # MQTT → SQLite; owns schema + migrations
│   │   ├── collector.py  Dockerfile  requirements.txt
│   ├── seed_weather/                 # one-shot: Open-Meteo → sensor_readings
│   │   ├── seed_weather.py  Dockerfile  requirements.txt
│   ├── forecaster/                   # LSTM Model 1
│   │   ├── forecaster.py  Dockerfile  requirements.txt
│   ├── risk_engine/                  # hybrid Model 2 (rules + GBM)
│   │   ├── risk_engine.py
│   │   ├── crop_profiles.py          # jute thresholds (validated) + stubs
│   │   ├── Dockerfile  requirements.txt
│   ├── yield_engine/                  # abiotic stress accumulation + yield forecast
│   │   ├── yield_engine.py            # variety profiles, growth stage, stress calc, estimate
│   │   ├── daily_stress_runner.py     # 24-h loop: reads sensor avg, writes yield_stress_ledger
│   │   ├── Dockerfile  requirements.txt  __init__.py
│   └── dashboard/
│       ├── recorder_dashboard.py     # history + Season Setup sidebar (writes season_config)
│       ├── prediction_dashboard.py   # forecast + alerts + feedback + Yield Forecast & Health
│       ├── Dockerfile  requirements.txt
├── validation/
│   └── validate.py                   # runs risk engine over seeded season, reports metrics
└── docs/  (architecture, hardware, protocol, data model, disease science, ML, validation)
```

## Build order (for extending or re-implementing a piece of this)

1. **Data model + collector.** Implement the schema in `04_DATA_MODEL.md`. Collector subscribes
   to `jute/sensors/#`, parses old+new keys, stores readings. Verify with a mock MQTT publish.
2. **Seed real weather.** Implement `seed_weather.py` (Open-Meteo Archive → `sensor_readings`)
   per `07_VALIDATION.md`. This must run before forecaster/risk engine so they have real data.
3. **Forecaster (Model 1).** Implement per `06`. Confirm it writes 48 hourly `forecasts` rows
   incl. `soil_temp_forecast`, with real (or omitted) confidence bands.
4. **Crop profiles + risk engine (Model 2).** Implement `crop_profiles.py` with the jute
   stem-rot and anthracnose thresholds from `05_DISEASE_MODELS.md` (with citations in comments).
   Implement rule scoring, alert generation with dedup + peak window + recommendation, storing
   `features_json`/`rule_scores_json`. Add the GBM correction + graceful degradation.
5. **Feedback + dashboards.** Prediction dashboard shows forecast + alerts and captures grower
   feedback → `feedback` table. Recorder dashboard shows history.
6. **ML activation for demo.** Implement the historical/proxy-label generation from `06` so the
   GBM trains (≥30 labels); show rules-only vs rules+ML.
7. **Validation script.** `validation/validate.py` produces the metrics table from `07`.
8. **Firmware.** `sensor.ino` (DHT22 + DS18B20 via OneWire/DallasTemperature, 4.7 kΩ pull-up +
   GUVA-S12SD UV + pan/tilt servos + 4-LDR quadrant) and `gateway.ino`. Keep struct byte-identical.
   Radio is **ESP-NOW** — never use the long-range sub-GHz module's name anywhere in the repo
   (the `make grep-check` target catches the bare substring regardless of context or negation).
9. **Compose + docs.** Wire all services in `docker-compose.yml` (shared `/data` volume);
   `risk_engine` depends on `collector` + `forecaster`; dashboards depend on their producers.
10. **Yield monitor.** Implement `yield_engine.py` (variety profiles, stage tracker, stress
    calculator, yield estimator) and `daily_stress_runner.py` (24-h loop). Add `season_config`
    and `yield_stress_ledger` tables to `common/db.py`. Add Season Setup sidebar to
    `recorder_dashboard.py`. Add Yield Forecast & Season Health section to
    `prediction_dashboard.py`. Add `daily_stress_runner` to `docker-compose.yml`.

## Verification checklist

- [ ] `docker compose up -d` starts mosquitto, collector, seed_weather (one-shot), forecaster,
      risk_engine, both dashboards — all healthy.
- [ ] `sensor_readings` is populated with **real Barrackpore historical weather** (not synthetic).
- [ ] `forecasts` gets 48 hourly rows per cycle including `soil_temp_forecast`.
- [ ] `risk_engine` produces per-disease scores for **stem_rot** and **anthracnose** and writes
      at least one explained, deduplicated alert with a peak window + cited recommendation.
- [ ] Stem-rot risk correctly rises under **hot + dry soil**; anthracnose under **warm + humid**
      — verify the two respond to opposite moisture regimes.
- [ ] GBM trains once ≥30 (proxy/historical) feedback labels exist; falls back to rules-only
      below that, logging which mode is active.
- [ ] `validation/validate.py` prints the metrics table (lead time, window precision/recall,
      false-alarm rate, forecast error, rules vs rules+ML).
- [ ] Every threshold constant has a source citation in code.
- [ ] Grep the repo (`make grep-check`): **no occurrence of the long-range sub-GHz radio module's name**; no cosmetic ×1.1/×0.9 confidence band.
- [ ] Firmware compiles; DS18B20 wiring (4.7 kΩ pull-up) documented in a comment.
- [ ] Yield monitor: `season_config` and `yield_stress_ledger` tables created; `daily_stress_runner`
      starts and writes at least one row to `yield_stress_ledger` after the first 24-h cycle.
- [ ] Prediction dashboard shows Yield Forecast & Season Health section (season status box, LOW–HIGH
      yield range, stress history table) when a season is configured.

## Environment / config (`.env.example`)

```
MQTT_BROKER=mosquitto
MQTT_PORT=1883
MQTT_TOPIC=jute/sensors/#
DB_PATH=/data/sensor_data.db
FIELD_LAT=22.76
FIELD_LON=88.37
SEED_START=2024-04-01
SEED_END=2024-09-30
SOIL_DRY_ADC=3200
SOIL_WET_ADC=1400
CROP_PROFILE=jute
SMARTAGRI_API_KEY=<generate with: python -c "import secrets; print(secrets.token_hex(32))">
```
