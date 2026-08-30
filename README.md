# Jute Crop Disease Early-Warning System

A fog-computing IoT platform that senses a jute field's microclimate, forecasts it 48 hours
ahead, and predicts **fungal disease outbreak risk 24–48 hours before visible symptoms** —
early enough for a grower to actually act on it.

Jute is a cash crop for millions of smallholders in eastern India and Bangladesh. By the time
disease symptoms are visible, the outbreak is already established and preventive treatment is
far less effective. This system turns a weather-forecasting problem into a *disease-forecasting*
problem: it measures the field, forecasts the microclimate, and scores outbreak risk against
published epidemiological thresholds for two diseases with opposite moisture regimes — so an
alert always comes with a citable reason, not a black-box number.

## How it works

```
ESP32 sensor node                ESP32 gateway              Fog host (Docker Compose)
──────────────────               ─────────────              ─────────────────────────
DHT22 · DS18B20 · soil     ──▶    ESP-NOW RX  ──▶  MQTT ──▶  collector ──▶ SQLite
moisture · UV · battery    ESP-NOW  │                                        │
pan/tilt solar tracking    2.4 GHz  ├─ WiFi/HTTPS → bridge (FastAPI)         ├──▶ LSTM forecaster ──▶ 48h forecast
                                    └─ USB serial → serial_bridge.py         ├──▶ risk engine (rules + GBM) ──▶ alerts
                                                                             ├──▶ yield engine ──▶ season health
                                                                             └──▶ 2× Streamlit dashboards
```

- **Edge:** an ESP32 samples air temp/humidity, soil temperature, soil moisture, UV, and
  battery every 15 minutes, and drives a closed-loop pan/tilt solar tracker, over ESP-NOW to a
  second ESP32 gateway.
- **Ingest:** two interchangeable transports reach the same MQTT topic — a WiFi+HTTPS bridge
  for a remotely deployed gateway, or a USB-serial bridge for a single-laptop setup. Everything
  downstream of MQTT doesn't know or care which one was used.
- **Forecasting (Model 1):** an LSTM with self-attention forecasts temperature, humidity, and
  soil temperature 48 hours out, with genuine MC-Dropout uncertainty bands (never a cosmetic
  multiplier).
- **Disease risk (Model 2):** a rule layer encodes published thresholds for two diseases that
  respond to *opposite* soil-moisture conditions — stem rot favors hot, dry soil; anthracnose
  favors warm, wet foliage — so the two scores can't collapse into a single "humidity = bad"
  heuristic. A gradient-boosted correction layer improves on the rules once grower feedback
  accumulates, and degrades gracefully back to rules-only when it doesn't have enough data.
- **Yield & season health:** a lightweight stress-accumulation model tracks growth stage from
  sowing date and estimates a low–high yield range from accumulated heat/cold/drought/
  waterlogging stress, using ICAR-NRIJ variety-specific impact weights.
- **Validation:** seeded and evaluated entirely on **real historical weather** (Open-Meteo
  Archive API), never synthetic data — including a metrics report (detection lead time,
  precision/recall against literature-defined favorable windows, false-alarm rate, forecast
  error) comparing rules-only against rules+ML.

## Engineering highlights

- **Two ingest transports behind one interface.** The collector, forecaster, risk engine, and
  dashboards are entirely transport-agnostic — swapping a remote WiFi/HTTPS field gateway for a
  USB-tethered one touches only the gateway firmware and one bridge script, nothing downstream.
- **Honest uncertainty, enforced by CI-style checks.** `make grep-check` fails the build if a
  cosmetic `×1.1`/`×0.9` confidence multiplier ever creeps in, or if the point-to-point radio
  (ESP-NOW) ever gets mislabeled as a long-range module it isn't.
- **Failure is data, not noise.** A failed sensor read is reported as a `-999.0` sentinel with a
  `quality_flag`, and the collector turns that into a true `NULL` — never a fabricated
  plausible-looking value that would quietly corrupt training data.
- **Debugged with real data, not just code review.** Two of the trickier bugs only surfaced by
  running the full pipeline against a real historical season: alerts silently never firing
  because "now" was anchored to the wall clock instead of the latest (historical) sensor
  reading, and alert deduplication silently breaking because two code paths wrote timestamps in
  different string formats.
- **Crop-configurable by design.** Disease thresholds live in a profile keyed by crop
  (`crop_profiles.py`); jute is the one fully validated profile, with stubs showing how a new
  crop's disease model would plug in without touching the engine.

## Tech stack

| Layer | Technology |
|---|---|
| Firmware | ESP32 (Arduino), ESP-NOW, DHT22, DS18B20 (1-Wire), capacitive soil moisture, GUVA-S12SD UV |
| Messaging | MQTT (Mosquitto) |
| Storage | SQLite |
| ML | PyTorch (LSTM + attention, MC-Dropout), scikit-learn (GradientBoostingClassifier) |
| Services | Python, FastAPI (ingest bridge) |
| Dashboards | Streamlit |
| Orchestration | Docker Compose |
| Data source | Open-Meteo Archive API / NASA POWER (real historical weather) |

## Repository layout

```
firmware/           ESP32 sensor + gateway firmware (Arduino)
scripts/             USB-serial bridge for the laptop-tethered deployment
services/
  bridge/            FastAPI HTTPS ingest endpoint for the WiFi-connected gateway
  collector/         MQTT → SQLite, owns schema/migrations
  seed_weather/       one-shot real historical weather fetch
  forecaster/         LSTM microclimate forecaster (Model 1)
  risk_engine/        hybrid rule + ML disease risk engine (Model 2)
  yield_engine/       season health / yield-range estimator
  dashboard/          recorder + prediction/alerts Streamlit apps
validation/          end-to-end metrics report against real weather
docs/                architecture, hardware, protocol, data model, disease science, ML, validation
```

## Getting started

```bash
cp .env.example .env
docker compose up -d --build
```

This brings up Mosquitto, the collector, a one-shot fetch of real historical weather for
Barrackpore, West Bengal, the LSTM forecaster, the hybrid risk engine, the yield-health monitor,
both dashboards (recorder on `:8501`, prediction/alerts on `:8502`), and — on this branch — the
FastAPI ingest bridge on `:8443` for a WiFi-connected field gateway.

```bash
make validate      # prints the validation metrics table
make grep-check    # enforces the honesty/naming guardrails above
```

Real hardware: flash `firmware/sensor/sensor.ino` and `firmware/gateway/gateway.ino` (see
`SETUP.md` for both the WiFi/bridge and USB-serial deployment paths, and `docs/02_HARDWARE.md`
for wiring). `seed_weather` needs one-time internet access; after that the stack runs
offline-first.

## Documentation

| Doc | Contents |
|---|---|
| [`docs/00_PRD.md`](docs/00_PRD.md) | Problem, users, goals, success criteria |
| [`docs/01_ARCHITECTURE.md`](docs/01_ARCHITECTURE.md) | Services, data flow, deployment |
| [`docs/02_HARDWARE.md`](docs/02_HARDWARE.md) | BOM, wiring, calibration, solar tracking |
| [`docs/03_PROTOCOL.md`](docs/03_PROTOCOL.md) | Sensor struct, serial framing, MQTT topics/payloads |
| [`docs/04_DATA_MODEL.md`](docs/04_DATA_MODEL.md) | SQLite schema |
| [`docs/05_DISEASE_MODELS.md`](docs/05_DISEASE_MODELS.md) | Cited disease thresholds and scoring logic |
| [`docs/06_FORECASTING_AND_ML.md`](docs/06_FORECASTING_AND_ML.md) | LSTM forecaster + hybrid risk engine + feedback learning |
| [`docs/07_VALIDATION.md`](docs/07_VALIDATION.md) | Validation methodology and honesty guardrails |
| [`docs/08_BUILD_PLAN.md`](docs/08_BUILD_PLAN.md) | File tree and system checklist |
| [`SETUP.md`](SETUP.md) | Full setup guide |
| [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) | Known issues and fixes from live deployment |

## Design decisions

- **Crop:** jute, anchored to Barrackpore, West Bengal (22.76 N, 88.37 E) as the one fully
  validated profile — the engine itself is crop-configurable.
- **Data:** real historical weather only, never synthetic. No accuracy claim rests on
  self-generated data.
- **Radio:** ESP-NOW (2.4 GHz peer-to-peer, tens–200 m range) between sensor and gateway — no
  long-range sub-GHz radio in this build.

## Branches

- `master` — WiFi + HTTPS ingest bridge, targeting a remotely deployed fog host reached over a
  private network (Tailscale). See `SETUP.md`.
- `local` — USB-serial variant for a single-laptop setup with directly tethered hardware, no
  remote host or internet dependency beyond the one-time weather seed.

Branch-agnostic changes (sensor hardware, disease science, ML pipeline) land on one branch and
get cherry-picked to the other; only the gateway transport and deployment path differ.
