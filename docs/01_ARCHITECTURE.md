# 01 — Architecture

## 1. Pattern

Classic **fog-computing IoT**: cheap edge sensing, local processing, message broker, shared
database, no cloud dependency. Each stage does one job and communicates through MQTT and a
shared SQLite file. This matters for rural fields with poor connectivity.

## 2. End-to-end data flow (this branch: WiFi + HTTPS bridge)

This is the `master` branch's transport. For a USB-tethered, no-internet-at-the-gateway
alternative, see the `local` branch's copy of this document — the two branches' gateway
firmware and ingest path are intentionally different files; everything downstream of MQTT
is identical either way.

```
[ESP32 Sensor Node]     DHT22 + capacitive soil + DS18B20 + GUVA-S12SD UV + battery +
                         pan/tilt solar-tracking servos + 4x LDR quadrant (telemetry only)
   | ESP-NOW (2.4 GHz peer-to-peer)  — 15-min interval
   v
[ESP32 Gateway Node]    connects to field WiFi (needs internet), POSTs JSON over HTTPS
   |                    (X-API-Key header) to the ingest bridge
   | HTTPS POST /ingest
   v
[bridge] (container, services/bridge/)   validates X-API-Key, republishes JSON to MQTT.
   |                                     Exposed to the public internet ONLY via
   |                                     `tailscale funnel --bg 8443` (the gateway can't
   |                                     join your tailnet itself) — different from
   |                                     `tailscale serve`, used for the dashboards.
   | MQTT publish  topic: jute/sensors/<node_id>
   v
[Mosquitto broker] (container)
   | MQTT subscribe
   v
[collector] (container)             writes each reading into SQLite `sensor_readings`
   |
   |  shared SQLite volume  (/data/sensor_data.db)
   |
   +--> [forecaster] (container)    every 15 min: reads recent readings, writes 48 h
   |                                hourly forecast to `forecasts`
   |
   +--> [risk_engine] (container)   every 15 min: reads `forecasts` + recent `sensor_readings`,
   |                                scores diseases, writes `alerts`; retrains from `feedback`
   |
   +--> [daily_stress_runner] (container)  every 24 h: reads yesterday's sensor average,
   |                                        evaluates abiotic stress via yield_engine library,
   |                                        writes events to `yield_stress_ledger`
   |
   +--> [dashboards] (containers)   Streamlit: (a) recorder/history + Season Setup sidebar,
                                    (b) prediction/alerts+feedback + Yield Forecast & Health
```

No barometric pressure sensor in this hardware generation (DHT22, not BME280) — the
`pressure`/`pressure_drop_rate` columns exist for backward compatibility but are unpopulated.
UV, battery, and solar-tracker pan/tilt/LDR readings are logged for the dashboards but are
not consumed by the risk engine or the forecaster — see `docs/02_HARDWARE.md` §6.

## 3. Services (containers)

| Service | Role | Reads | Writes |
|---------|------|-------|--------|
| `mosquitto` | MQTT broker | — | — |
| `collector` | Ingest MQTT → DB; owns schema/migrations | MQTT | `sensor_readings` (+ creates all tables) |
| `forecaster` | Environmental forecast (Model 1) | `sensor_readings` | `forecasts`, `predictions.json` |
| `risk_engine` | Disease risk (Model 2, hybrid) | `forecasts`, `sensor_readings`, `feedback` | `alerts`, `gbm_model.pkl` |
| `daily_stress_runner` | Yield health: daily abiotic stress accumulation | `sensor_readings`, `season_config` | `yield_stress_ledger` |
| `recorder_dashboard` | History/metrics UI + Season Setup form | `sensor_readings` | `season_config` (via sidebar form) |
| `prediction_dashboard` | Forecast + alerts + feedback + Yield & Health UI | `forecasts`, `alerts`, `predictions.json`, `season_config`, `yield_stress_ledger` | `feedback` (via UI) |
| `seed_weather` (one-shot) | Fetch real historical weather → DB | Open-Meteo/NASA POWER | `sensor_readings` (seed) |
| `bridge` (this branch only) | HTTPS ingest from the WiFi gateway → MQTT | Gateway HTTPS POST | MQTT publish only (no DB) |

All Python services share one Docker volume mounted at `/data`.

## 4. The two-model split (keep this separation)

- **Model 1 — Environmental Forecaster (LSTM).** Pure time-series. Knows nothing about
  disease. Job: "what will the microclimate be for the next 48 h." Output: hourly temp,
  humidity, and soil temperature (no pressure — this hardware generation has no barometer).
  See `docs/06_FORECASTING_AND_ML.md`.
- **Model 2 — Disease Risk Engine (hybrid rules + ML).** The novel contribution. A rule layer
  encodes cited epidemiological thresholds; an optional ML layer corrects the rules using
  grower feedback. Degrades gracefully to rules-only when feedback is scarce.

Keep them separate services. The forecaster must not know about diseases; the risk engine must
consume forecasts through the `forecasts` table only.

## 5. Design principles (carry through the whole build)

1. **Traceable science.** Every threshold in the risk engine cites a published source in a
   docstring/comment. Every scoring function explains its agronomic reasoning.
2. **Edge stays cheap.** The device computes only trivial derived values (dew point, leaf-wet
   flag, an on-device open-loop solar-tracking sweep). Temporal context (leaf-wetness-hours
   accumulation) is added downstream of the sensor, not the MCU.
3. **Backward-compatible data model.** Add columns with defaults; never drop tables; tolerate
   both old and new firmware field names in the collector.
4. **Offline-first once seeded.** The one-time historical-weather seed needs internet; after
   that, everything except this branch's gateway-to-bridge link is offline-capable. This
   branch's gateway itself does need field WiFi with internet access to reach the bridge.
5. **Crop-configurable.** Disease thresholds live in a profile config keyed by crop, not
   inlined. Jute is the validated profile; other crops are stubs.
6. **Honesty.** No synthetic-data accuracy claims. The radio is called ESP-NOW, never anything
   else. Sensor read failures are reported via `quality_flag`, never papered over with a
   fabricated plausible value (see `firmware/sensor/sensor.ino`).

## 6. Deployment (this branch)

- Target host for the Docker stack ("stellar" in this repo's docs/scripts): a Raspberry Pi
  or a laptop running Docker + Docker Compose, reached over Tailscale.
- One `docker-compose.yml` orchestrates all services, including `bridge`.
- The ESP32 gateway is field-deployed, separate from the Docker host — it needs its own WiFi
  with internet access, not a USB connection to the host. It reaches the `bridge` service via
  `tailscale funnel` (public HTTPS, API-key gated), independent of `tailscale serve` (used for
  the dashboards, tailnet-only).
- For a single-laptop, USB-tethered, no-internet-at-the-gateway deployment instead, use the
  `local` branch — see that branch's `SETUP.md`.
