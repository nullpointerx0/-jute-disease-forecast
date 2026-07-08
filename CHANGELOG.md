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
  ESP-NOW only, no LoRa/long-range-radio references anywhere (including negated
  mentions in comments — reworded to satisfy the repo-wide grep check).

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
