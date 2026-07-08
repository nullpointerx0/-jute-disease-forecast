# 01 — Architecture

## 1. Pattern

Classic **fog-computing IoT**: cheap edge sensing, local processing, message broker, shared
database, no cloud dependency. Each stage does one job and communicates through MQTT and a
shared SQLite file. This matters for rural fields with poor connectivity.

## 2. End-to-end data flow

```
[ESP32 Sensor Node]                 (BME280 + capacitive soil + DS18B20 + battery)
   | ESP-NOW (2.4 GHz peer-to-peer, NOT LoRa)  — 15-min interval
   v
[ESP32 Gateway Node]                prints "#DATA#{json}" over USB serial
   | USB serial
   v
[serial_bridge.py] (host)           strips sentinel, adds temporal-context fields,
   |                                republishes JSON to MQTT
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
   +--> [dashboards] (containers)   Streamlit: (a) recorder/history, (b) prediction/alerts+feedback
```

## 3. Services (containers)

| Service | Role | Reads | Writes |
|---------|------|-------|--------|
| `mosquitto` | MQTT broker | — | — |
| `collector` | Ingest MQTT → DB; owns schema/migrations | MQTT | `sensor_readings` (+ creates all tables) |
| `forecaster` | Environmental forecast (Model 1) | `sensor_readings` | `forecasts`, `predictions.json` |
| `risk_engine` | Disease risk (Model 2, hybrid) | `forecasts`, `sensor_readings`, `feedback` | `alerts`, `gbm_model.pkl` |
| `recorder_dashboard` | History/metrics UI | `sensor_readings` | — |
| `prediction_dashboard` | Forecast + alerts + feedback UI | `forecasts`, `alerts`, `predictions.json` | `feedback` (via UI) |
| `seed_weather` (one-shot) | Fetch real historical weather → DB | Open-Meteo/NASA POWER | `sensor_readings` (seed) |

All Python services share one Docker volume mounted at `/data`.

## 4. The two-model split (keep this separation)

- **Model 1 — Environmental Forecaster (LSTM).** Pure time-series. Knows nothing about
  disease. Job: "what will the microclimate be for the next 48 h." Output: hourly temp,
  humidity, pressure (and soil temperature). See `docs/06_FORECASTING_AND_ML.md`.
- **Model 2 — Disease Risk Engine (hybrid rules + ML).** The novel contribution. A rule layer
  encodes cited epidemiological thresholds; an optional ML layer corrects the rules using
  grower feedback. Degrades gracefully to rules-only when feedback is scarce.

Keep them separate services. The forecaster must not know about diseases; the risk engine must
consume forecasts through the `forecasts` table only.

## 5. Design principles (carry through the whole build)

1. **Traceable science.** Every threshold in the risk engine cites a published source in a
   docstring/comment. Every scoring function explains its agronomic reasoning.
2. **Edge stays cheap.** The device computes only trivial derived values (dew point, leaf-wet
   flag). Temporal context (leaf-wetness-hours accumulation, pressure-drop rate) is added by
   the host `serial_bridge`, not the MCU.
3. **Backward-compatible data model.** Add columns with defaults; never drop tables; tolerate
   both old and new firmware field names in the collector.
4. **Offline-first.** After a one-time historical-weather seed, the stack runs with no internet.
5. **Crop-configurable.** Disease thresholds live in a profile config keyed by crop, not
   inlined. Jute is the validated profile; other crops are stubs.
6. **Honesty.** No synthetic-data accuracy claims. ESP-NOW is called ESP-NOW.

## 6. Deployment

- Target host: a Raspberry Pi or a laptop running Docker + Docker Compose.
- One `docker-compose.yml` orchestrates all services.
- Remote access (optional) via a tunnel (e.g. Tailscale) — not required for the demo.
- The ESP32 gateway connects to the host over USB; `serial_bridge.py` runs on the host
  (not in a container, since it needs the serial device), publishing to the containerised broker.
