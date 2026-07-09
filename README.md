# Jute Crop Health & Disease Early-Warning IoT System — Build Specification

This folder is a **specification package**, not code. It describes, in enough detail for an
AI coding agent (or a developer) to build the entire project from scratch: a fog-computing
IoT system that senses the microclimate of a jute field, forecasts it, and predicts
**jute disease outbreak risk 24–48 h before symptoms appear**, then alerts the grower.

The system is a **rebuild and re-focus** of a prior generic agri-IoT project. It keeps the
proven pipeline shape (ESP32 sensor → serial/MQTT → SQLite → forecaster → risk engine →
dashboard) but re-targets it at **jute (*Corchorus* spp.)** as a cash crop, adds a
**DS18B20 soil-temperature probe**, replaces synthetic data with **real historical weather**,
and encodes **published, cited disease thresholds**.

## How to use this package

1. Read the docs in numeric order (they build on each other).
2. `AI_BUILD_PROMPT.md` is a ready-to-paste instruction for a coding AI — it points at
   these docs and states the build order and acceptance criteria.
3. Build order and file tree are in `docs/08_BUILD_PLAN.md`.

## Document index

| File | Purpose |
|------|---------|
| `AI_BUILD_PROMPT.md` | Paste-in prompt to hand the whole build to an AI agent |
| `docs/00_PRD.md` | Product requirements: problem, users, goals, scope, success criteria |
| `docs/01_ARCHITECTURE.md` | System architecture, services, data flow, container layout |
| `docs/02_HARDWARE.md` | Sensor-node BOM, wiring (incl. DS18B20), calibration, placement |
| `docs/03_PROTOCOL.md` | On-wire formats: sensor struct, serial framing, MQTT topics/payloads |
| `docs/04_DATA_MODEL.md` | SQLite schema for all tables |
| `docs/05_DISEASE_MODELS.md` | **Scientific core** — jute disease profiles with cited thresholds |
| `docs/06_FORECASTING_AND_ML.md` | LSTM forecaster + hybrid risk engine + feedback learning |
| `docs/07_VALIDATION.md` | Validation plan using public data; honesty/claims guidance |
| `docs/08_BUILD_PLAN.md` | Ordered build steps, file tree, acceptance criteria |

## Locked decisions (do not re-litigate during build)

- **Crop focus:** Jute, anchored to **Barrackpore, West Bengal (~22.76 N, 88.37 E)**.
- **Architecture:** crop-**configurable disease profiles**; jute is the validated profile,
  others are stubs. Do not hardcode jute-only logic into the engine.
- **Hardware (final):** ESP32 + DHT22 (air temp/humidity, replaces the original BME280) + capacitive
  soil-moisture + **DS18B20 soil temperature** + GUVA-S12SD UV (log-only) + battery divider +
  pan/tilt solar-tracking servos + 4-LDR quadrant (telemetry, log-only). Radio is **ESP-NOW** —
  call it ESP-NOW everywhere; never label it with the long-range sub-GHz module's name
  (`make grep-check` catches the bare substring regardless of context or negation). No relay/actuator, no RFM95 in this build.
- **Data:** seed and validate on **real historical weather** (Open-Meteo Archive API /
  NASA POWER), never synthetic sine waves.
- **Goal:** a defensible, demoable college project (EL). Every threshold must cite a source;
  no accuracy claim may rest on self-generated data.

## Intended audience

A coding AI or a student developer. Prose is deliberately explicit about *why* each choice
was made so the science is auditable, which is the whole point of the project.

---

## Running the built stack

The docs/ above are the specification; the implementation now lives alongside them (see
`docs/08_BUILD_PLAN.md` for the file tree). To run it:

```bash
cp .env.example .env        # optional — docker-compose.yml has sane defaults either way
docker compose up -d --build
```

This starts Mosquitto, the collector, a one-shot `seed_weather` fetch of real historical
Barrackpore weather, the LSTM forecaster, the hybrid rule+ML risk engine, both
dashboards (recorder on http://localhost:8501, prediction/alerts on http://localhost:8502),
the `daily_stress_runner` yield-health monitor (runs its first stress evaluation 24 h after
start; configure your season first via the recorder dashboard sidebar → 🌱 Season Setup),
and (master branch only) the `bridge` FastAPI ingest service on port 8443 for WiFi-connected
field gateways.

Useful commands (see `Makefile`):

- `make up` / `make down` / `make logs`
- `make validate` — runs `validation/validate.py` in a throwaway container and prints the
  metrics table (detection lead time, window precision/recall, false-alarm rate, forecast
  error, rules-only vs rules+ML).
- `make grep-check` — confirms the disallowed radio-tech name never appears and there is
  no cosmetic confidence-band multiplier anywhere in the repo.
- `make deploy` — copies this repo to the fog host "stellar" (details in the git-ignored
  `stellar.md`) and runs `docker compose up -d --build` there. See `deploy/deploy.sh`.

Real hardware (master branch): flash `firmware/sensor/sensor.ino` and `firmware/gateway/gateway.ino`;
the gateway sends telemetry over WiFi + HTTPS to the `bridge` service (see `SETUP.md` for
`config.h` setup and Tailscale Funnel exposure). Real hardware (local branch): plug the gateway
into the host over USB and run
`python scripts/serial_bridge/serial_bridge.py --port /dev/ttyUSB0` on the host (not in
Docker — it needs the physical serial device) to feed live readings into the same MQTT
broker the containerised stack uses.

Note: `seed_weather` needs one-time internet access to fetch real historical weather from
the Open-Meteo Archive API; after that the stack is offline-first.
