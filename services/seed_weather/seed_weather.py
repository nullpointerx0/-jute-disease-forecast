"""
seed_weather — one-shot: real historical Barrackpore weather -> sensor_readings
(docs/07_VALIDATION.md §1).

This is the project's substitute for "no live field yet": it loads a REAL
recorded weather season (Open-Meteo Archive API, free, no key) instead of any
synthetic/sine-wave data, so the forecaster and risk engine have real
microclimate history to learn from and be judged against from minute one.
Runs once (docker-compose `restart: "no"`), then the stack is offline-first.

Field: Barrackpore, West Bengal (lat 22.76, lon 88.37) — locked, see README.
"""

import logging
import os
import sys
import time
from datetime import datetime, timezone

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common.calibration import seed_vwc_to_pct   # noqa: E402
from common.db import connection, init_db        # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s seed_weather %(levelname)s %(message)s")
log = logging.getLogger("seed_weather")

FIELD_LAT = os.environ.get("FIELD_LAT", "22.76")
FIELD_LON = os.environ.get("FIELD_LON", "88.37")
SEED_START = os.environ.get("SEED_START", "2024-04-01")
SEED_END = os.environ.get("SEED_END", "2024-09-30")
NODE_ID = "SEED_BARRACKPORE"
QUALITY_FLAG_HISTORICAL = 1  # 0 = live sensor reading, 1 = seeded historical weather (this script)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
# No surface_pressure: this build uses a DHT22 (not a BME280), so there is no
# barometric sensor and nothing to compare seeded pressure against — see
# docs/02_HARDWARE.md. Also note: Open-Meteo's Archive/Historical API does not
# offer a uv_index hourly variable (confirmed against its published parameter
# list), so the historical seed cannot backfill UV either — UV is
# live-hardware-only in this project, and seeded rows simply have uv_raw/
# uv_index = NULL. Never fabricate either of these to fill the gap.
HOURLY_VARS = ",".join([
    "temperature_2m",
    "relative_humidity_2m",
    "soil_temperature_7_to_28cm",
    "soil_moisture_7_to_28cm",
    "dew_point_2m",
    "precipitation",
])


def fetch_archive():
    params = {
        "latitude": FIELD_LAT,
        "longitude": FIELD_LON,
        "start_date": SEED_START,
        "end_date": SEED_END,
        "hourly": HOURLY_VARS,
        # IST — docs/04_DATA_MODEL.md: "the demo is in IST", pick one and be
        # consistent. Requesting the archive already in local time avoids a
        # separate UTC->IST conversion step downstream.
        "timezone": "Asia/Kolkata",
    }
    log.info("fetching Open-Meteo Archive API for lat=%s lon=%s %s..%s", FIELD_LAT, FIELD_LON, SEED_START, SEED_END)
    for attempt in range(5):
        try:
            resp = requests.get(ARCHIVE_URL, params=params, timeout=60)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            wait = min(60, 2 ** attempt)
            log.warning("Open-Meteo fetch failed (%s), retrying in %ss", e, wait)
            time.sleep(wait)
    raise RuntimeError("Could not fetch Open-Meteo Archive API after retries")


def already_seeded(min_expected_rows: int) -> bool:
    with connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM sensor_readings WHERE node_id = ?", (NODE_ID,)
        ).fetchone()
        n = row["n"] if row else 0
    if n >= min_expected_rows:
        log.info("already have %d seeded rows for %s (>= expected %d) — skipping re-fetch", n, NODE_ID, min_expected_rows)
        return True
    return False


def build_rows(payload: dict):
    hourly = payload.get("hourly", {})
    times = hourly.get("time", [])
    temp = hourly.get("temperature_2m", [])
    rh = hourly.get("relative_humidity_2m", [])
    soil_t = hourly.get("soil_temperature_7_to_28cm", [])
    soil_vwc = hourly.get("soil_moisture_7_to_28cm", [])
    dew = hourly.get("dew_point_2m", [])
    precip = hourly.get("precipitation", [])

    n = len(times)
    rows = []
    # rolling trailing-12h leaf-wetness-hours needs a small ring buffer of the
    # last 12 lw_flag values, mirroring the definition used by serial_bridge
    # for live data (docs/03_PROTOCOL.md §3).
    lw_ring = []

    for i in range(n):
        h = rh[i] if i < len(rh) else None
        t = temp[i] if i < len(temp) else None
        st = soil_t[i] if i < len(soil_t) else None
        svwc = soil_vwc[i] if i < len(soil_vwc) else None
        dp = dew[i] if i < len(dew) else None
        pr = precip[i] if i < len(precip) else None

        lw_flag = 1 if ((h is not None and h > 85) or (pr is not None and pr > 0)) else 0
        lw_ring.append(lw_flag)
        if len(lw_ring) > 12:
            lw_ring.pop(0)
        leaf_wetness_hours = float(sum(lw_ring))

        soil_pct = seed_vwc_to_pct(svwc)

        # times are ISO strings already in Asia/Kolkata local time (tz param above)
        dt_naive = datetime.fromisoformat(times[i])
        # Represent as IST wall-clock -> epoch seconds using a fixed +05:30 offset
        # (Asia/Kolkata has no DST, so this is exact, not an approximation).
        ist_offset_seconds = 5 * 3600 + 30 * 60
        epoch = int(dt_naive.replace(tzinfo=timezone.utc).timestamp()) - ist_offset_seconds

        rows.append({
            "node_id": NODE_ID,
            "temperature": t,
            "humidity": h,
            "pressure": None,   # no barometer in this hardware generation (DHT22)
            "dew_point": dp,
            "soil_temp": st,
            "soil_moisture": None,   # no raw ADC for historical seed — only the derived pct
            "soil_moisture_pct": soil_pct,
            "lw_flag": lw_flag,
            "leaf_wetness_hours": leaf_wetness_hours,
            "pressure_drop_rate": None,   # no barometer in this hardware generation (DHT22)
            "battery": None,
            "quality_flag": QUALITY_FLAG_HISTORICAL,
            "timestamp": epoch,
        })
    return rows


def insert_rows(rows):
    with connection() as conn:
        conn.executemany(
            """
            INSERT INTO sensor_readings
                (node_id, temperature, humidity, pressure, dew_point, soil_temp,
                 soil_moisture, soil_moisture_pct, lw_flag, leaf_wetness_hours,
                 pressure_drop_rate, battery, quality_flag, timestamp)
            VALUES (:node_id, :temperature, :humidity, :pressure, :dew_point, :soil_temp,
                    :soil_moisture, :soil_moisture_pct, :lw_flag, :leaf_wetness_hours,
                    :pressure_drop_rate, :battery, :quality_flag, :timestamp)
            """,
            rows,
        )


def main():
    init_db()

    # Rough expected row count for the configured window (hourly data).
    start = datetime.fromisoformat(SEED_START)
    end = datetime.fromisoformat(SEED_END)
    expected_hours = int((end - start).total_seconds() / 3600)

    if already_seeded(int(expected_hours * 0.9)):
        return

    payload = fetch_archive()
    rows = build_rows(payload)
    if not rows:
        raise RuntimeError("Open-Meteo Archive API returned no hourly data — check SEED_START/SEED_END/lat/lon")

    insert_rows(rows)
    log.info("seeded %d real historical hourly readings for %s (%s..%s) into sensor_readings",
              len(rows), NODE_ID, SEED_START, SEED_END)


if __name__ == "__main__":
    main()
