# Setup Guide (`master` branch — remote "stellar" host via Tailscale)

This branch's default deployment target is a remote, Raspberry-Pi-class host referred to
throughout the repo as **stellar**, reached over a private Tailscale tunnel. If you'd
rather run the whole stack on a single laptop with USB-connected hardware and no
Tailscale/remote host at all, switch to the `local` branch and read its `SETUP.md`
instead — the two are independent deployment paths, not alternatives that conflict.

## 1. Prerequisites

- Docker (or Docker Engine + Compose plugin) on both your dev machine and the target
  host — runs Mosquitto, the collector, the one-shot historical-weather seed, the LSTM
  forecaster, the risk engine, and both Streamlit dashboards.
- Python 3.10+ wherever `scripts/serial_bridge/serial_bridge.py` will run — it runs
  directly on a host, outside Docker, because it needs direct access to the physical USB
  serial device the ESP32 gateway is plugged into.
- Two ESP32 dev boards (sensor node + gateway), DHT22 (air temp/humidity), GUVA-S12SD UV sensor,
  capacitive soil moisture sensor, DS18B20 waterproof probe, battery pack, two micro-servos (pan/tilt)
  and 4× LDR (solar tracking) — see `docs/02_HARDWARE.md` for wiring and BOM.
- Arduino IDE or PlatformIO with the ESP32 board package, for flashing
  `firmware/sensor/sensor.ino` and `firmware/gateway/gateway.ino`.
- [Tailscale](https://tailscale.com) installed and logged in on both your machine and
  the "stellar" host, if you're using the remote deployment path.
- SSH access to "stellar" with credentials recorded in `stellar.md` at the repo root —
  **this file is git-ignored and must never be committed or pasted into logs/PRs.** See
  "Secrets" below.
- One-time internet access (on whichever host runs `seed_weather`) for the initial
  historical-weather fetch — after that, the stack runs fully offline.

## 2. Clone and configure

```bash
cd IOT_v2
cp .env.example .env
```

Check in particular:

- `SERIAL_PORT` — defaults to `/dev/ttyUSB0` (typical Linux path, matching the "stellar"
  host's OS). If the bridge instead runs on a different machine/OS, override this (see
  `.env.example`'s comments for Windows/macOS equivalents), or the `local` branch if
  you're not deploying to a remote host at all.
- `SOIL_DRY_ADC` / `SOIL_WET_ADC` — placeholder two-point calibration values; replace
  with your sensor's real dry-air/saturated readings (`docs/02_HARDWARE.md` §4).

## 3. Secrets: `stellar.md`

Create `stellar.md` at the repo root (git-ignored, never committed) with the "stellar"
host's connection details, e.g.:

```
cmd: ssh <user>@<tailscale-ip-or-magicdns-name>
passwd: <password>
```

`deploy/deploy.sh` parses this file at runtime (via an `SSHPASS` env var it sets
internally) to rsync the repo and run `docker compose up -d --build` remotely — the
contents are never echoed to logs or committed anywhere. Do not paste this file's
contents into commit messages, issues, or chat.

## 4. Local dev loop (before deploying)

You can and should bring the stack up locally first, exactly like the `local` branch's
workflow, to validate everything before pushing to "stellar":

```bash
docker compose up -d --build
docker compose logs -f seed_weather   # confirm real historical rows were fetched, exit 0
```

Dashboards at http://localhost:8501 (recorder) and http://localhost:8502
(prediction/alerts).

## 5. Bridge service setup (master branch — for WiFi-connected field gateway)

The master-branch gateway POSTs over WiFi + HTTPS to the `services/bridge/` FastAPI microservice
instead of using USB serial. Three extra steps before flashing:

1. **Generate an API key** (secret, 32+ bytes of hex):
   ```bash
   python -c "import secrets; print(secrets.token_hex(32))"
   ```
   Add the result to your `.env` as `SMARTAGRI_API_KEY=<key>` and keep it out of commits.

2. **Create `firmware/gateway/config.h`** from the template:
   ```bash
   cp firmware/gateway/config.example.h firmware/gateway/config.h
   ```
   Fill in your WiFi SSID/password, the bridge URL (`https://<tailscale-funnel-host>:8443/ingest`),
   and the same API key. `config.h` is git-ignored — never commit it.

3. **Expose the bridge over Tailscale Funnel** (so the field gateway can reach it from outside
   the tailnet):
   ```bash
   tailscale funnel --bg 8443
   tailscale funnel status   # confirm port 8443 is listed
   ```
   Note: `funnel` (public internet access) is different from `serve` (tailnet-only). Use `funnel`
   only for the bridge; dashboards use `serve` (see §7).

## 6. Flash firmware and connect hardware

Same as any branch: flash `firmware/sensor/sensor.ino` and `firmware/gateway/gateway.ino`
via Arduino IDE, wire per `docs/02_HARDWARE.md`. The two boards communicate over
**ESP-NOW** (2.4 GHz peer-to-peer) — see `docs/03_PROTOCOL.md`.

On this branch the gateway connects directly to your WiFi and POSTs to the bridge (no USB serial
required for the ingest path). `scripts/serial_bridge/serial_bridge.py` is not part of this
branch's primary flow.

## 7. Deploy to "stellar"

```bash
make deploy
```

This rsyncs the repo to "stellar" using the credentials in `stellar.md`, then runs
`docker compose up -d --build` there. See `deploy/deploy.sh` for the exact steps.

## 8. Expose the dashboards remotely via Tailscale

On "stellar" (or wherever the dashboards are running), bind each dashboard to its own
HTTPS port explicitly — using `--bg` alone for multiple services without `--https=`
will have them all default to port 443 at "/" and clobber each other:

```bash
tailscale serve --https=443 off   # clear any stale default-port mapping first
tailscale serve --bg --https=8501 http://127.0.0.1:8501
tailscale serve --bg --https=8502 http://127.0.0.1:8502
tailscale serve status             # confirm both are listed, distinctly
```

Your dashboards are then reachable from any device on your tailnet at
`https://<stellar-magicdns-name>:8501` and `:8502`.

## 9. Validate

```bash
make validate
```

Prints the required metrics table (detection lead time, precision/recall, false-alarm
rate, LSTM MAE/RMSE, rules-only vs. rules+ML) — see `docs/07_VALIDATION.md` for what
each number does and doesn't claim.

## 10. Configure the yield monitor

Open the **Recorder dashboard** (port 8501 or via Tailscale HTTPS) → expand **🌱 Season
Setup** in the left sidebar. Fill in:

| Field | Example |
|---|---|
| Sowing Date | `2024-04-15` |
| Seed Variety | `JRO-204` / `JRO-8432` / `JRC-212` |
| Field Area (ha) | `1.0` |
| Irrigation Type | `rainfed` / `canal` / `drip` |

Click **💾 Save Season Config**. The `daily_stress_runner` container will evaluate yesterday's
sensor averages every 24 h and populate the `yield_stress_ledger` table. The **Prediction
dashboard** (port 8502) → **🌾 Yield Forecast & Season Health** section will then show:

- Season Status box (variety, DAS, current growth stage)
- ⚠️ Fiber-stage critical-period alert when `fiber` stage is active
- Estimated yield LOW–HIGH range (t/ha, ±15 %), accumulated stress loss %, progress bar
- 14-day stress history table with colour-coded severity

> **Note:** Stress events accumulate from the sowing date. Set the sowing date accurately
> for meaningful growth-stage tracking. The estimate is indicative only — validate against
> real harvest outcomes before using it for management decisions.



## Useful commands

| Command | What it does |
|---|---|
| `make up` / `make down` / `make logs` | local Docker Compose lifecycle |
| `make validate` | run the validation metrics report |
| `make grep-check` | confirms no disallowed radio terminology or cosmetic confidence multipliers |
| `make deploy` | rsync + remote `docker compose up -d --build` on "stellar" |

## Not part of this branch

For a laptop-only setup with USB-connected hardware and no Tailscale/remote host at all,
switch to the `local` branch and use its `SETUP.md` instead.
