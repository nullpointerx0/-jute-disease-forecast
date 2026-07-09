# CONTEXT.md — durable background for AI agents working on this repo

Read this once per session to get oriented. It does not change often. For "what's happening
right now / what's left to do", read `STATUS.md` instead — that one is updated continuously
and is the actual handoff document. This file explains the *why* behind decisions that STATUS.md
just references.

## What this project is

A fog-computing IoT system that predicts **jute** crop disease risk 24-48h before symptoms,
from field microclimate. Pipeline: ESP32 sensor node -> ESP-NOW -> ESP32 gateway -> (branch-
specific transport) -> MQTT (Mosquitto) -> SQLite -> LSTM forecaster -> hybrid rule+ML disease
risk engine -> Streamlit dashboards, all in Docker Compose. Full spec lives in `docs/00-08`
and `AI_BUILD_PROMPT.md` (read those for the original build spec) plus `SETUP.md`,
`TROUBLESHOOTING.md`, `CONTRIBUTING.md`, `CHANGELOG.md` at the repo root (added after the
initial build).

## Non-negotiable constraints (do not violate without asking the user first)

These come directly from the user and have been reaffirmed multiple times across sessions:

- Crop = jute only, anchored to Barrackpore, West Bengal (22.76, 88.37).
- Hardware is fixed once agreed (see "Hardware generation history" below) — do not swap
  components again without asking.
- Radio between sensor and gateway node is **ESP-NOW**, never "LoRa" or any long-range
  sub-GHz module name — **anywhere**, including negated mentions like "this is NOT LoRa".
  See "CRITICAL GOTCHA: grep-check is a literal substring match" below — this is not just a
  style preference, it's enforced by `make grep-check` and the build acceptance criteria.
- Two diseases with **opposite moisture regimes**: stem rot (hot+dry soil) vs anthracnose
  (warm+wet foliage), thresholds must cite real literature (see `docs/05_DISEASE_MODELS.md`
  for the actual citations already in place — Marquez et al. 2021 for stem rot, Niu et al.
  2016 for anthracnose).
- Real historical weather only (Open-Meteo Archive API), **never synthetic/sine-wave data**
  anywhere in the pipeline — this also applies to sensor-read-failure handling: a failed
  sensor read must be flagged (`quality_flag`), never papered over with a fabricated
  plausible-looking value.
- Crop-configurable via `services/risk_engine/crop_profiles.py` (jute validated, tomato/rice
  explicit stubs).
- No accuracy claims beyond what `docs/07_VALIDATION.md` supports. MC-Dropout confidence
  bands must be genuine (real stochastic forward passes) or omitted — never a cosmetic
  `x1.1`/`x0.9` multiplier.
- ML demo feedback labels (`services/risk_engine/demo_feedback.py`) must stay transparently
  documented as historical/proxy-derived, never described as real field validation.
- `stellar.md` (repo root, git-ignored) and `.env` are secrets — never commit, never echo
  their contents into any file, commit message, or chat response.
- **Ask before**: changing the crop, changing hardware, using synthetic data, making an
  unsupported accuracy claim, or committing any secret.

## Git branch strategy

- `master` — default branch. Deploys to a remote "stellar" host over Tailscale
  (`deploy/deploy.sh`, `make deploy`, `stellar.md`). As of the current hardware-generation
  change (see below), this branch's **gateway connects over WiFi and POSTs to a new
  `services/bridge/` FastAPI microservice**, which republishes to MQTT. The bridge is exposed
  to the public internet only via `tailscale funnel` (different from `tailscale serve`, which
  is tailnet-only and used for the dashboards).
- `local` — USB/laptop variant, no Tailscale, no internet dependency after the initial
  historical-weather seed. Gateway prints sentinel-prefixed JSON over USB serial;
  `scripts/serial_bridge/serial_bridge.py` runs on the host and publishes to MQTT directly.

**Rule of thumb for future changes:** if a change is about sensor hardware, disease science,
the ML/forecasting pipeline, or anything downstream of MQTT — it's branch-agnostic and should
be implemented once, then applied to both branches (see "Commit strategy" in STATUS.md for how
the current session is threading this: one cherry-pickable "branch-agnostic" commit on master,
then branch-specific commits on top). If a change is about how the gateway reaches the
backend (transport, secrets, deployment) — it's branch-specific and the two branches'
relevant files are intentionally different (`firmware/gateway/gateway.ino`,
`docs/01_ARCHITECTURE.md`, `SETUP.md`, parts of `CHANGELOG.md`/`TROUBLESHOOTING.md`).

## Hardware generation history

1. **Original build (BME280 generation).** ESP32 + BME280 (temp/humidity/pressure) +
   capacitive soil moisture + DS18B20 + battery. This is what `docs/00-08` originally
   described and what got built and verified live in earlier sessions.
2. **Current generation (DHT22 generation) — what's being built in this session.** The user
   asked to swap sensors: **DHT22** for air temp/humidity (replacing the BME280 entirely — no
   barometric pressure sensor anymore), **DS18B20** kept for soil temp, **capacitive soil
   moisture** kept, **GUVA-S12SD UV sensor** added (log-only telemetry, not used in disease
   scoring — no cited jute UV threshold exists), plus a **pan/tilt solar-tracking servo rig
   with a 4-LDR quadrant** for real (not just simulated) light-seeking correction, adopted
   from a prior reference project (see below). Removing the barometer also removed the old
   "pressure-drop rain-anticipation nudge" from the anthracnose rule in `crop_profiles.py`
   (it was already flagged as an uncited engineering heuristic, not a literature threshold —
   removing it does not weaken the validated science).

All of these hardware-change decisions were confirmed with the user via `AskUserQuestion`
before implementation (per the "ask before changing hardware" rule) — do not re-ask, they are
settled:

- DHT22 (not DHT11) — better precision, closer to what BME280 offered.
- Pressure-drop nudge removed entirely (not replaced) — no barometer to feed it.
- UV sensor added now, raw-ADC-only from firmware, calibrated host-side in
  `services/common/calibration.py` (`uv_adc_to_index()`), log-only (recorder dashboard shows
  it; risk engine and LSTM forecaster both deliberately exclude it).
- Gateway transport split by branch (see "Git branch strategy" above) rather than picking one
  universally — this mirrors the reference project's own two variants.
- Solar tracking: replicate the reference project's *baseline* (open-loop simulated
  east-west sweep, timer-driven) **plus** add real closed-loop correction from the 4 LDRs,
  which the reference project defined pins for but never actually wired up (abandoned due to
  an ESP32 hardware limitation — see next paragraph). The user explicitly asked for the LDRs
  to be wired up "for periodic reads between transmissions" and, when told the engineering
  tradeoff, said to use the reference project's pin numbers and did not object to the
  recommended implementation strategy (brief WiFi/ESP-NOW teardown around each LDR read
  burst) — proceed with that.

**ESP32 ADC2/WiFi conflict (real hardware constraint, not a design choice):** GPIO 25/26/27
are ADC2 pins, which the ESP32 silicon makes **unreadable for the entire time the WiFi/ESP-NOW
driver is running**, not just during active transmission. Only GPIO 34 (also used for an LDR)
is ADC1 and stays readable. The firmware (`firmware/sensor/sensor.ino`) handles this by
briefly calling `esp_now_deinit()` + `WiFi.mode(WIFI_OFF)`, reading all 4 LDRs together, then
bringing ESP-NOW back up and re-registering the peer — done at most once per
`LDR_READ_INTERVAL_MS` (default 5 min), not every loop. **This exact approach is NOT
hardware-verified** (no physical hardware available in this environment) — flag this to the
user/next agent, and suggest real-hardware verification before field deployment. LDR wiring
polarity (whether more light = higher or lower ADC) is also unspecified/unverifiable without
real hardware — there's an `LDR_POLARITY_INVERTED` flag in the firmware to flip it.

## Reference project (called "v2" by the user)

Location: `C:\My_projects_1\Sem_4\temp\IoT_EL_Final` (a sibling folder, NOT part of this git
repo). This is a prior, more mature agri-IoT project that this whole build was originally
"rebuilt and re-focused" from (see root `README.md`). It contains two firmware/backend
generations:

- `Old_Project/IOT_EL_2/firmware/{sensor,gateway_serial}` — USB-serial variant. Its
  `gateway_serial.ino` header literally says "for the LOCAL docker stack". This is what the
  `local` branch's transport already matches (byte-for-byte the same `#DATA#` sentinel + JSON
  pattern). Its sensor struct (`{id, temp, humidity, soil, uv, battery, qf, pan, tilt, ts}`)
  is the direct source for this session's new sensor set (DHT22 + soil + UV + battery +
  pan/tilt), plus this project's own pre-existing DS18B20 addition layered on top.
- Top-level `firmware/{sensor_node,gateway_node}` + `services/bridge/` — WiFi + HTTPS +
  FastAPI bridge + Tailscale Funnel variant. This is the source for the `master` branch's new
  `services/bridge/` microservice and WiFi gateway firmware.
- Top-level `firmware/sensor_node/include/config.h` is the source for pin assignments (DHT_PIN
  4, UV_PIN 32, SOIL_PIN 33, BATT_PIN 35, SERVO_PAN_PIN 16, SERVO_TILT_PIN 17) and the UV
  calibration formula (dark-offset + slope). `Old_Project/.../sensor.ino` additionally defines
  LDR_TL=34, LDR_TR=27, LDR_BL=25, LDR_BR=26 (never wired up there — see ADC2 note above) and
  the open-loop sweep math (`SUN_CYCLE_MS`, `SERVO_STEP`, sinusoidal tilt).

**SECURITY WARNING — do not copy real values out of this reference project.** Its
`firmware/gateway_node/include/config.h` and similar files contain **real, live secrets**:
an actual WiFi password, an actual Tailscale hostname that matches this project's own real
`stellar.md` (100.90.90.2), and an actual-looking API key. When porting *structure* from that
project (which config keys exist, what format), always substitute placeholder values (e.g.
`YOUR_WIFI_SSID`, `CHANGE_ME_GENERATE_A_REAL_RANDOM_KEY`) — see
`firmware/gateway/config.example.h` in this repo for the pattern already used. Never paste the
reference project's real values into any committed file, and don't paste them into chat
responses either.

## CRITICAL GOTCHA: `make grep-check` is a literal substring match, not context-aware

`Makefile`'s `grep-check` target does `grep -rn -i "LoRa"` (built via string concatenation to
avoid self-matching) across the whole repo except `.git` and `Makefile` itself. This means
**any** occurrence of the substring "lora" (case-insensitive) fails the check — including
inside a comment that says "this is NOT LoRa" or "never call this LoRa". You must phrase
radio-naming warnings without spelling out the disallowed word at all, e.g.: "never label this
radio with the long-range sub-GHz module's name" — see `firmware/sensor/sensor.ino` and
`firmware/gateway/gateway.ino` (both branches) for the pattern already in use.

**Known pre-existing violations found this session** (predate this session's hardware change,
were not previously caught): `docs/00_PRD.md`, `docs/01_ARCHITECTURE.md` (original, now fixed
on master), `docs/07_VALIDATION.md`, `docs/08_BUILD_PLAN.md`, root `README.md`,
`AI_BUILD_PROMPT.md`, and this session's own first-draft `CONTRIBUTING.md`/`CHANGELOG.md` all
contain literal "LoRa" in negated form. **Fixing these is folded into the current docs pass**
(see STATUS.md task list) since those files are being touched anyway for the hardware change —
don't treat it as a separate task, just make sure the substring is gone by the time each file
is edited.

## Where things are (quick file map)

- `firmware/sensor/sensor.ino` — branch-agnostic, both branches use the identical file.
- `firmware/gateway/gateway.ino` — **branch-specific**, different content on master vs local.
- `firmware/gateway/config.example.h` — master-only (WiFi/bridge secrets template).
- `services/bridge/` — master-only (new FastAPI ingest microservice).
- `services/common/{db,calibration,forecast_model}.py` — branch-agnostic.
- `services/{collector,seed_weather,forecaster,risk_engine,dashboard}/` — branch-agnostic.
- `scripts/serial_bridge/serial_bridge.py` — local-branch-only in practice (master's
  `.env.example` notes it's not part of master's primary flow but leaves the file alone there).
- `docs/02,03,04,05,06,07_*.md` — branch-agnostic (hardware/science/ML content).
- `docs/00_PRD.md`, `docs/01_ARCHITECTURE.md`, `docs/08_BUILD_PLAN.md` — have branch-specific
  bits (transport description, file tree).
- Root `SETUP.md`, `TROUBLESHOOTING.md`, `README.md` — branch-specific (already diverged
  before this session, from the tailscale-exposure work).
- Root `CONTRIBUTING.md`, `CHANGELOG.md` — mostly shared content but with a branch-layout note
  and branch-specific changelog entries; written separately per branch (not cherry-picked)
  historically — follow that precedent.
