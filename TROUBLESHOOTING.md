# Troubleshooting

Problems encountered (and fixed) during the real build and live verification of this
project, plus general guidance for issues you're likely to hit running it yourself.
Several of these were found only by running the actual stack end-to-end on real
hardware/data, not from reading the code — worth reading even if things look fine on
paper.

## Historical-seed data vs. wall-clock time

**Symptom:** the risk engine never produces any alerts, even after the forecaster has
clearly run and written forecast rows.

**Cause:** `seed_weather` backfills a real historical season (e.g. April–September 2024)
from the Open-Meteo Archive API — that's a hard project requirement, no synthetic data.
That means the *data's* "now" can be years behind the actual wall clock the risk engine
runs on. If the risk engine filters `forecast_for >= datetime.utcnow()`, every forecast
row looks like it's "in the past" relative to the real clock, even though it's in the
future relative to the seeded data — so nothing ever matches and no alert ever fires.

**Fix (already applied in `services/risk_engine/risk_engine.py`):** "now," for the
purpose of deciding which forecasts are upcoming, is anchored to the timestamp of the
**latest sensor reading in the DB**, not `datetime.utcnow()`. If you fork this code and
re-introduce a wall-clock comparison anywhere in the risk engine, you will silently
break alerting on any historically-seeded dataset — watch for this specifically if you
change the seed window or add a different crop's historical data.

## No alerts even though scores look high in the logs

Check `services/risk_engine/risk_engine.py`'s `recently_alerted()` dedup logic — alerts
are suppressed for `ALERT_DEDUP_HOURS` (default 6h) after a prior alert for the same
disease. If you're re-running the seed repeatedly during testing, you may be seeing
correctly-suppressed duplicates rather than a bug. Check the `alerts` table directly:

```bash
docker compose exec collector python -c "
from services.common.db import connection
with connection() as c:
    for row in c.execute('select * from alerts order by created_at desc limit 10'):
        print(dict(row))
"
```

(Historical note: an earlier build had a timestamp-format mismatch here — `write_alert()`
was relying on SQLite's space-separated `CURRENT_TIMESTAMP` default while
`recently_alerted()`'s cutoff comparison used a `T`-separated ISO string, so the text
comparison silently never matched. Fixed by explicitly setting `created_at` in the same
ISO format in both places. If dedup ever looks broken again, check for this class of bug
first — string-compared timestamps are fragile to any format drift.)

## `torch` install pulls down ~2 GB of CUDA packages

**Symptom:** `docker compose build` for `forecaster` or `validation` takes a long time
and downloads far more than expected, even though this stack is CPU-only.

**Cause:** the default PyPI `torch` wheel bundles CUDA runtime libraries even when you
have no GPU and never touch `.cuda()`.

**Fix (already applied):** both Dockerfiles use `ARG TARGETARCH` and install from
`https://download.pytorch.org/whl/cpu` when `TARGETARCH=amd64` (typical laptop/PC), and
fall back to the default index on other architectures — this matters in particular for
`make deploy`, since the "stellar" host is a Raspberry-Pi-class `arm64` machine where a
CPU-only wheel isn't published for the pinned torch version, so it must use the default
index there while your dev machine (usually `amd64`) uses the slim CPU one.

## `seed_weather` fails or the stack has no data at all

- It needs internet access for exactly one HTTP call to the Open-Meteo Archive API, on
  first run only — this needs to succeed on whichever host actually runs the container
  (your dev machine locally, or "stellar" after `make deploy`).
- It's idempotent (`already_seeded()` checks before fetching again), so re-running
  `docker compose up`/`make deploy` after a partial failure is safe — it won't
  double-insert.
- If you deliberately want a different season/date range, change `SEED_START` /
  `SEED_END` in `.env` **before** the first run on that host — changing it after data
  already exists won't retroactively refetch.

## Mosquitto connection refused from `serial_bridge.py`

- Confirm `docker compose ps` shows `mosquitto` as `Up` and bound to `127.0.0.1:1883` on
  whichever host `serial_bridge.py` is pointed at.
- If the bridge runs on a different machine than the broker (e.g. your laptop, while
  Mosquitto runs on "stellar"), `--mqtt-host localhost` will be wrong — you'll need
  either a Tailscale address for the broker or to run the bridge on "stellar" itself.
  The simplest setup keeps the bridge on the same host as `docker compose up`.

## `serial_bridge.py` can't find/open the serial port

- Confirm the OS is actually seeing the USB device (check the cable, try a different
  port, check `dmesg`/`ls /dev/tty*` on the host — this branch defaults to Linux-style
  paths since "stellar" is a Pi-class Linux host).
- Permissions error on Linux (`Permission denied: '/dev/ttyUSB0'`) — add the user to the
  `dialout` group (`sudo usermod -aG dialout $USER`, then log out/in).
- There is no hardcoded port default beyond `.env.example`'s Linux-typical
  `/dev/ttyUSB0` — override via `--port`/`SERIAL_PORT` if your actual device path
  differs.

## `tailscale serve` clobbering / wrong dashboard on the wrong port

**Symptom:** exposing a second dashboard makes the first one stop working, or both
routes point at the same service.

**Cause:** `tailscale serve --bg <port>` without an explicit `--https=<port>` value
defaults to HTTPS port 443 at path `/` — running it twice for two different local ports
just overwrites the same mapping.

**Fix:** always pass distinct explicit `--https=` values:
```bash
tailscale serve --https=443 off
tailscale serve --bg --https=8501 http://127.0.0.1:8501
tailscale serve --bg --https=8502 http://127.0.0.1:8502
tailscale serve status
```
Check `tailscale serve status` afterward to confirm both are listed distinctly, and that
you haven't accidentally clobbered an unrelated serve entry from something else running
on the same tailnet host.

## Dashboards show no data

1. Check `docker compose ps` — is `collector` up and not restart-looping?
2. Check `docker compose logs collector` — are readings actually arriving on
   `jute/sensors/#`? Without live hardware connected yet, this is expected until the
   serial bridge is running; the historical seed populates `sensor_readings` via a
   different path (`seed_weather`) and doesn't require live hardware for the
   forecaster/risk engine to have something to work with.
3. Check the browser's dev console / Streamlit's own terminal output for a stack trace
   if the page renders but a specific chart is empty.

## Validation numbers look worse/different than you expected

Re-read `docs/07_VALIDATION.md` before concluding something is broken — it documents
what each metric is actually measuring (e.g. the demo ML feedback loop is bootstrapped
from historical-data-derived proxy labels, explicitly documented as such, not from a
real farmer's confirmations — so "precision" there measures agreement with that proxy,
not ground truth in the field). Do not report any accuracy figure beyond what that
document supports.

## Deploy fails / `stellar.md` issues

- Confirm `stellar.md` exists at the repo root and matches the expected `cmd:`/`passwd:`
  format `deploy/deploy.sh` parses.
- Never paste `stellar.md`'s contents into a commit, PR description, or chat — if you
  need help debugging a deploy failure, describe the *symptom* (connection refused, auth
  failure, rsync error) rather than sharing credentials.
- If SSH auth fails, verify Tailscale connectivity first (`tailscale ping <stellar>`)
  before assuming the password is wrong — a down tailnet link looks like an auth failure
  from the client side.

## Bridge / API-key / Tailscale Funnel issues (master branch)

**Symptom:** the gateway firmware POSTs to the bridge URL but gets HTTP 401 or 403.

**Cause / Fix:** the `X-API-Key` header in `firmware/gateway/config.h` does not match the
`SMARTAGRI_API_KEY` value in `.env`. Both must be set to the same 32-byte hex secret you
generated with `python -c "import secrets; print(secrets.token_hex(32))"`. Check:
1. The `.env` on the host running Docker has `SMARTAGRI_API_KEY=<your-key>` (not the
   placeholder from `.env.example`).
2. `firmware/gateway/config.h` (never committed) has the same key in `GATEWAY_API_KEY`.
3. `docker compose logs bridge` shows the service is up and reporting `Uvicorn running`.

**Symptom:** gateway can reach the bridge inside the tailnet but not from the field.

**Cause / Fix:** `tailscale serve` (tailnet-only) was used instead of `tailscale funnel`
(public internet). Only `funnel` makes the endpoint reachable from outside the tailnet:
```bash
tailscale funnel --bg 8443
tailscale funnel status   # port 8443 should appear as "Serving"
```
Note `funnel` exposes port 8443 publicly — keep the API-key check in the bridge as the
only access control; do not remove it.

**Symptom:** bridge container exits immediately on `docker compose up`.

**Cause / Fix:** `SMARTAGRI_API_KEY` is missing or empty in `.env`. The bridge reads it
at startup and refuses to run without it (to prevent accidentally running with no auth).
Add the key to `.env` and re-run `docker compose up -d bridge`.

