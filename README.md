# Jute Crop Disease Early-Warning System

[![ESP32](https://img.shields.io/badge/firmware-ESP32-E7352C?logo=espressif&logoColor=white)](firmware)
[![MQTT](https://img.shields.io/badge/messaging-MQTT-660066?logo=mqtt&logoColor=white)](docs/03_PROTOCOL.md)
[![Python](https://img.shields.io/badge/services-Python-3776AB?logo=python&logoColor=white)](services)
[![PyTorch](https://img.shields.io/badge/forecast-PyTorch%20LSTM-EE4C2C?logo=pytorch&logoColor=white)](docs/06_FORECASTING_AND_ML.md)
[![FastAPI](https://img.shields.io/badge/ingest-FastAPI-009688?logo=fastapi&logoColor=white)](services/bridge)
[![Streamlit](https://img.shields.io/badge/dashboards-Streamlit-FF4B4B?logo=streamlit&logoColor=white)](services/dashboard)
[![Docker Compose](https://img.shields.io/badge/runs%20on-Docker%20Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yml)

A fog-computing IoT system for jute fields. It senses the field microclimate, forecasts it 48 hours ahead, and scores how favourable the coming conditions are for two fungal diseases: stem rot and anthracnose.

By the time a grower sees symptoms, an infection is already established and harder to control. This project looks at the weather conditions that favour infection instead. Every disease threshold comes from published literature and is cited in the code, so each alert can be traced to a reason.

> **What the validation covers.** The system is checked against favourable-weather windows defined in the literature, using real historical weather for Barrackpore, West Bengal. It has not been tested against confirmed field outbreaks, because no field labels exist for this project. See [`docs/07_VALIDATION.md`](docs/07_VALIDATION.md).

## How it works

```mermaid
flowchart LR
    subgraph field["Field"]
        S["ESP32 sensor node<br/>air, soil, UV, battery"]
        G["ESP32 gateway"]
    end
    subgraph host["Fog host (Docker Compose)"]
        B["Ingest bridge<br/>FastAPI"]
        M["Mosquitto<br/>MQTT broker"]
        C["Collector"]
        W["Weather seed<br/>runs once"]
        DB[("SQLite")]
        F["LSTM forecaster"]
        R["Risk engine<br/>rules + optional ML"]
        Y["Daily stress runner<br/>yield and season health"]
        D["Two Streamlit<br/>dashboards"]
    end
    O["Open-Meteo<br/>Archive API"]

    S -- "ESP-NOW" --> G
    G -- "HTTPS + API key" --> B
    B --> M --> C --> DB
    O --> W --> DB
    DB <--> F
    DB <--> R
    DB <--> Y
    DB <--> D
```

- **Sensing.** Every 15 minutes the sensor node sends air temperature and humidity, soil temperature, soil moisture, UV and battery readings to the gateway over ESP-NOW. It also drives a pan/tilt solar tracker, which is telemetry only and does not affect disease scores.
- **Ingest.** The gateway posts each reading over WiFi and HTTPS to a FastAPI bridge, which checks an API key and republishes the reading to MQTT. Nothing after MQTT depends on how the reading arrived.
- **Forecast (Model 1).** An LSTM with self-attention predicts temperature, humidity and soil temperature for the next 48 hours. Its uncertainty bands come from MC-Dropout. If there is too little history to train on, it uses a persistence forecast and shows no band.
- **Disease risk (Model 2).** A rule layer scores each disease from 0 to 100. A gradient-boosted classifier can adjust those scores once at least 30 feedback labels exist. Below that, the rules run alone.
- **Yield and season health.** A stress-accumulation model tracks growth stage from the sowing date and gives a yield range, fixed at 15% either side of its estimate. Its stress weights are order-of-magnitude estimates, not field-calibrated values.

### Two diseases with opposite triggers

| Disease | Pathogen | Favourable conditions used by the rules |
|---|---|---|
| Stem rot (charcoal rot) | *Macrophomina phaseolina* | Soil at 28 to 35 &deg;C **and dry**, below about 60% relative soil moisture |
| Anthracnose | *Colletotrichum corchori* | Air at 20 to 30 &deg;C **and wet**, above 90% humidity or with 8 or more hours of leaf wetness |

One disease favours dry soil and the other favours wet foliage, so a single "high humidity is bad" rule would miss stem rot. Citations and scoring logic are in [`docs/05_DISEASE_MODELS.md`](docs/05_DISEASE_MODELS.md).

## Validation and limits

`make validate` replays the seeded 2024 season (April to September) and prints a report with:

- lead time, precision, recall and false-alarm rate of alert windows against the literature-defined favourable windows
- LSTM error (MAE and RMSE) on held-out weather
- rules-only scores next to rules plus ML

The repository does not include a saved copy of this report, so no results are quoted here. Keep these limits in mind when you read the output:

- The alerts and the reference windows use the same published thresholds, so some agreement is expected by design.
- The replay uses the recorded weather as its forecast. The lead time therefore does not include LSTM forecast error, which is reported separately.
- The ML labels in the demo are proxies derived from the weather series, not feedback from growers.
- Soil moisture for the seeded season is an approximate rescaling of Open-Meteo data, not a field calibration.
- The stem rot thresholds draw on studies of several host crops, not only jute.
- Leaf-wetness hours are calculated for the seeded weather, but not yet for live readings that arrive through the WiFi bridge.
- The light-sensor correction in the solar tracker has not been verified on hardware.

## Engineering notes

- **Failed reads stay visible.** A failed sensor read is sent as `-999.0` with a quality flag, and the collector stores it as `NULL`. It is never replaced with a plausible-looking value.
- **Bugs found by running the full pipeline.** Alerts never fired at first because "now" came from the wall clock instead of the latest historical reading. Alert deduplication failed because two code paths wrote timestamps in different formats. Both fixes are described in [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).
- **Configurable by crop.** Thresholds live in a crop profile in [`crop_profiles.py`](services/risk_engine/crop_profiles.py). Jute is the only implemented profile. Tomato and rice are stubs that return no scores.
- **Self-checks.** `make grep-check` searches the repository for cosmetic confidence multipliers and mislabelled radio names, and prints any match for review.

## Tech stack

| Layer | Technology |
|---|---|
| Firmware | ESP32 (Arduino), ESP-NOW, DHT22, DS18B20, capacitive soil moisture, GUVA-S12SD UV |
| Messaging | MQTT (Mosquitto) |
| Storage | SQLite |
| ML | PyTorch (LSTM, attention, MC-Dropout), scikit-learn (GradientBoostingClassifier) |
| Services | Python, FastAPI |
| Dashboards | Streamlit |
| Orchestration | Docker Compose |
| Historical weather | Open-Meteo Archive API |

## Getting started

You need Docker with the Compose plugin, and internet access for the first run.

```bash
git clone https://github.com/nullpointerx0/-jute-disease-forecast.git jute-disease-forecast
cd jute-disease-forecast
cp .env.example .env
```

Set `SMARTAGRI_API_KEY` in `.env` before you start, because Compose stops with an error if it is empty. You can generate a value with:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Then start the stack:

```bash
docker compose up -d --build
```

This fetches the historical weather once and starts every service. No hardware is needed to try it.

| Service | Address |
|---|---|
| Recorder dashboard and season setup | http://localhost:8501 |
| Forecast, alerts and feedback dashboard | http://localhost:8502 |
| Ingest bridge for the gateway | http://localhost:8443 |

Once the weather seed has finished, print the validation report:

```bash
make validate
```

To use real hardware, flash `firmware/sensor/sensor.ino` and `firmware/gateway/gateway.ino`. [`SETUP.md`](SETUP.md) covers the bridge and remote access, and [`docs/02_HARDWARE.md`](docs/02_HARDWARE.md) covers wiring and calibration. After the first weather download, the services on the host can run offline. The gateway still needs WiFi with internet access to reach the bridge.

## Repository layout

```text
firmware/          ESP32 sensor and gateway firmware (Arduino)
scripts/           USB-serial bridge for bench testing
services/
  bridge/          FastAPI ingest endpoint for the WiFi gateway
  collector/       MQTT to SQLite, owns the schema
  common/          shared database, calibration and forecast model code
  seed_weather/    one-time historical weather download
  forecaster/      LSTM microclimate forecaster (Model 1)
  risk_engine/     disease rules and ML correction (Model 2)
  yield_engine/    season health and yield range
  dashboard/       two Streamlit apps
  mosquitto/       broker configuration
validation/        validation report
deploy/            script for deploying to a remote host
docs/              design documents
```

The gateway firmware here supports WiFi and HTTPS only. The USB-serial bridge script needs a serial version of the gateway firmware, which is not included.

## Documentation

| Document | Contents |
|---|---|
| [`docs/00_PRD.md`](docs/00_PRD.md) | Problem, users, goals and success criteria |
| [`docs/01_ARCHITECTURE.md`](docs/01_ARCHITECTURE.md) | Services, data flow and deployment |
| [`docs/02_HARDWARE.md`](docs/02_HARDWARE.md) | Parts, wiring, calibration and solar tracking |
| [`docs/03_PROTOCOL.md`](docs/03_PROTOCOL.md) | Sensor struct, serial framing and MQTT payloads |
| [`docs/04_DATA_MODEL.md`](docs/04_DATA_MODEL.md) | SQLite schema |
| [`docs/05_DISEASE_MODELS.md`](docs/05_DISEASE_MODELS.md) | Cited disease thresholds and scoring logic |
| [`docs/06_FORECASTING_AND_ML.md`](docs/06_FORECASTING_AND_ML.md) | Forecaster, ML correction and feedback loop |
| [`docs/07_VALIDATION.md`](docs/07_VALIDATION.md) | Validation method and what it can claim |
| [`docs/08_BUILD_PLAN.md`](docs/08_BUILD_PLAN.md) | File tree and verification checklist |
| [`SETUP.md`](SETUP.md) | Full setup guide |
| [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) | Known problems and fixes |
