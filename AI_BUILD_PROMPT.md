# AI Build Prompt — paste this to your coding AI

> Copy everything below the line into your coding agent, with this folder's `docs/` available.

---

You are building a complete IoT project from a specification package. **Read all files in
`docs/` (00–08) and `README.md` first, in order, before writing any code.** Do not invent
requirements that contradict them; if something is ambiguous, ask me rather than assume.

## What you're building
A fog-computing IoT system that predicts **jute crop disease risk 24–48 h before symptoms**,
from field microclimate. Pipeline: ESP32 sensor node → ESP-NOW → ESP32 gateway → **(branch-specific
transport: `local` = USB serial + host bridge script; `master` = WiFi + HTTPS to a FastAPI
ingest bridge, see `docs/03_PROTOCOL.md`)** → MQTT (Mosquitto) → SQLite → LSTM forecaster →
hybrid rule+ML disease risk engine → Streamlit dashboards, all in Docker Compose.

## Non-negotiable constraints (from the spec)
1. **Crop = jute**, anchored to Barrackpore, West Bengal (lat 22.76, lon 88.37).
2. **Hardware is fixed:** ESP32 + DHT22 (air temp/humidity) + capacitive soil moisture +
   **DS18B20 soil temp** + GUVA-S12SD UV sensor (log-only, no disease relevance) + battery +
   pan/tilt solar-tracking servos + 4-LDR quadrant (telemetry/demo, no disease relevance).
   No barometer (BME280) in this hardware generation — see `docs/02_HARDWARE.md`. Radio is
   **ESP-NOW** — never label it with the name of a long-range sub-GHz radio module, anywhere,
   including negated mentions ("this is not that module's name" still trips the repo-wide check).
3. **Two diseases, opposite moisture regimes:** *stem rot* (Macrophomina — hot + DRY soil,
   uses soil temp + calibrated soil moisture) and *anthracnose* (Colletotrichum — warm + WET
   foliage, uses air temp + humidity + leaf wetness). Thresholds and citations are in
   `docs/05_DISEASE_MODELS.md`; **copy the citation next to each constant in code.**
4. **Real data only:** seed and validate on **real historical weather** via the Open-Meteo
   Archive API (see `docs/07_VALIDATION.md`). No synthetic sine waves.
5. **Crop-configurable:** disease thresholds live in `crop_profiles.py` keyed by crop; jute is
   the validated profile, others are stubs. Don't inline jute logic into the engine.
6. **Honesty:** confidence bands must be real MC-Dropout or omitted; no accuracy claim may rest
   on self-generated data; ML feedback labels for the demo are derived from historical
   data/transparent proxy and must be documented as such.

## Deliverables
Produce the exact file tree and satisfy every checkbox in `docs/08_BUILD_PLAN.md`
("Acceptance criteria"). Follow the recommended build order there.

## Deployment — fog host "stellar"
The fog stack (all containers) is meant to run on a remote host referred to as **stellar**
(a Raspberry-Pi-class machine reachable over a Tailscale tailnet). **The host address,
credentials, and any tunnel details are in `stellar.md` in the project root — read that file
for the exact values; do not hardcode or invent them.**

Requirements:
- Treat `stellar.md` as **secret**: add it (and `.env`) to `.gitignore`; never commit it, never
  echo its contents into logs, code, or the README.
- Provide a `deploy/` helper (script or Makefile target) that: copies the repo to stellar over
  SSH (or `git pull` on the host), then runs `docker compose up -d --build` there. Pull SSH
  user/host from `stellar.md`, not from literals in the script.
- The stack must also run **locally** with the same `docker compose up -d` for development; the
  stellar deploy is just the same compose on the remote host. Don't couple the app to stellar.
- Expose dashboards on loopback and (optionally) via the tailnet, per how `stellar.md` describes
  access. Keep MQTT/broker binding sane for a shared network.
- If `stellar.md` is missing or underspecified, **ask me** rather than assume host/credentials.

## Definition of done
`docker compose up -d` brings the stack up on real Barrackpore weather; the risk engine emits
per-disease scores and explained, deduplicated alerts; stem rot rises under hot+dry soil and
anthracnose under warm+humid; the GBM trains once ≥30 proxy/historical feedback labels exist
(rules-only below that); `validation/validate.py` prints the metrics table; a repo-wide grep
finds no occurrence of the long-range sub-GHz radio module's name and no cosmetic ×1.1/×0.9
band; and `stellar.md`/`.env` are git-ignored with a working `deploy/` step that reads
stellar's details from `stellar.md`.

Ask me before: choosing a different crop, changing the hardware set, using synthetic data,
making any accuracy claim not backed by `docs/07_VALIDATION.md`, or committing/echoing any
secret from `stellar.md`.
