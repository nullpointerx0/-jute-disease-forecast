"""
daily_stress_runner.py — Daily Stress Event Recorder
=====================================================
Runs once every 24 hours as a background service. Reads the active season
configuration, computes yesterday's average microclimate from sensor_readings,
evaluates it for stress conditions using yield_engine.calculate_daily_stress(),
and writes any stress events to the yield_stress_ledger table.

Usage (Docker service, see docker-compose.yml):
  python services/yield_engine/daily_stress_runner.py

Graceful behaviour:
- If no active season_config exists: logs a message, sleeps, retries.
- If no sensor readings exist for yesterday: logs, sleeps, retries.
- DB or yield_engine errors are caught and logged; service never crashes.
"""

import logging
import os
import sys
import time
from datetime import datetime, timedelta

# Add parent services/ directory to path so common.db is importable
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

from common.db import connection, init_db  # noqa: E402
from yield_engine import (  # noqa: E402
    yield_engine as ye,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s daily_stress_runner %(levelname)s %(message)s",
)
log = logging.getLogger("daily_stress_runner")

SLEEP_SECONDS = int(os.environ.get("STRESS_RUNNER_INTERVAL_SECONDS", 86400))  # 24 h


# --------------------------------------------------------------------------- #
# Data access helpers
# --------------------------------------------------------------------------- #

def fetch_active_season(conn):
    """
    Fetch the most recently saved active season_config row.

    Args:
        conn: Open SQLite connection (from common.db.connection()).

    Returns:
        sqlite3.Row with columns (id, sowing_date, seed_variety,
        field_area_hectares, irrigation_type), or None if no active season.
    """
    return conn.execute(
        "SELECT * FROM season_config WHERE is_active = 1 ORDER BY id DESC LIMIT 1"
    ).fetchone()


def fetch_yesterday_avg(conn) -> dict | None:
    """
    Calculate yesterday's average sensor readings from sensor_readings.

    Averages temperature, humidity, and soil_moisture_pct for all readings
    whose UTC timestamp falls within the previous calendar day.

    Args:
        conn: Open SQLite connection.

    Returns:
        Dict with keys temperature, humidity, soil_moisture_pct (floats or None),
        or None if no readings exist for yesterday.
    """
    now_utc = datetime.utcnow()
    yesterday_start = (now_utc - timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    yesterday_end = yesterday_start + timedelta(days=1)

    ts_start = int(yesterday_start.timestamp())
    ts_end = int(yesterday_end.timestamp())

    row = conn.execute(
        """
        SELECT
            AVG(temperature)       AS temperature,
            AVG(humidity)          AS humidity,
            AVG(soil_moisture_pct) AS soil_moisture_pct
        FROM sensor_readings
        WHERE timestamp >= ? AND timestamp < ?
        """,
        (ts_start, ts_end),
    ).fetchone()

    if row is None or row["temperature"] is None:
        return None

    return {
        "temperature": row["temperature"],
        "humidity": row["humidity"],
        "soil_moisture_pct": row["soil_moisture_pct"],
    }


def already_logged_today(conn, date_str: str) -> bool:
    """
    Check whether stress events for a given date have already been written
    to yield_stress_ledger (prevents duplicate entries on service restart).

    Args:
        conn: Open SQLite connection.
        date_str: ISO date string, e.g. "2024-07-08".

    Returns:
        True if any rows for this date exist in yield_stress_ledger.
    """
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM yield_stress_ledger WHERE date = ?",
        (date_str,),
    ).fetchone()
    return row["n"] > 0


def write_stress_events(
    conn,
    date_str: str,
    stress_events: list[dict],
    growth_stage: str,
    days_after_sowing: int,
) -> None:
    """
    Persist a list of stress events to yield_stress_ledger.

    Args:
        conn: Open SQLite connection (caller commits via context manager).
        date_str: Date the stress occurred, ISO format "YYYY-MM-DD".
        stress_events: List of dicts from yield_engine.calculate_daily_stress().
        growth_stage: Growth stage name at the time of the stress.
        days_after_sowing: DAS on the stress date.

    Returns:
        None. Logs each row written.
    """
    for event in stress_events:
        conn.execute(
            """
            INSERT INTO yield_stress_ledger
                (date, stress_type, severity, growth_stage,
                 days_after_sowing, estimated_yield_impact_percent, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                date_str,
                event["type"],
                event["severity"],
                growth_stage,
                days_after_sowing,
                event["yield_impact_percent"],
                f"auto: daily_stress_runner stage={growth_stage} das={days_after_sowing}",
            ),
        )
        log.info(
            "wrote stress event date=%s type=%s severity=%.3f stage=%s yield_impact=%.2f%%",
            date_str,
            event["type"],
            event["severity"],
            growth_stage,
            event["yield_impact_percent"],
        )


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

def run_once() -> None:
    """
    Execute one daily stress evaluation cycle:
      1. Init DB (idempotent).
      2. Load active season_config; skip if absent.
      3. Compute growth stage and DAS.
      4. Load yesterday's average sensor readings; skip if absent.
      5. Check for duplicate (already-logged) entries for yesterday.
      6. Call calculate_daily_stress() and write results.
    """
    init_db()
    yesterday_str = (datetime.utcnow() - timedelta(days=1)).strftime("%Y-%m-%d")

    with connection() as conn:
        season = fetch_active_season(conn)
        if season is None:
            log.info("no active season_config found — skipping stress evaluation")
            return

        sowing_date = season["sowing_date"]
        variety = season["seed_variety"]

        das = ye.get_days_after_sowing(sowing_date)
        growth_stage = ye.get_growth_stage(das, variety)

        log.info(
            "season active: variety=%s sowing=%s das=%d stage=%s",
            variety, sowing_date, das, growth_stage,
        )

        if already_logged_today(conn, yesterday_str):
            log.info("stress events for %s already written — skipping duplicate run", yesterday_str)
            return

        avg_reading = fetch_yesterday_avg(conn)
        if avg_reading is None:
            log.info("no sensor readings found for %s — skipping stress calculation", yesterday_str)
            return

        log.info(
            "yesterday averages: temp=%.1f humidity=%.1f soil_moisture_pct=%s",
            avg_reading["temperature"] or 0,
            avg_reading["humidity"] or 0,
            f"{avg_reading['soil_moisture_pct']:.1f}" if avg_reading["soil_moisture_pct"] is not None else "N/A",
        )

        stress_events = ye.calculate_daily_stress(avg_reading, variety, growth_stage)

        if not stress_events:
            log.info("no stress conditions detected for %s (variety=%s stage=%s)",
                     yesterday_str, variety, growth_stage)
            # Write a zero-stress sentinel row so we know the day was evaluated
            conn.execute(
                """
                INSERT INTO yield_stress_ledger
                    (date, stress_type, severity, growth_stage,
                     days_after_sowing, estimated_yield_impact_percent, notes)
                VALUES (?, 'none', 0.0, ?, ?, 0.0, 'no stress conditions detected')
                """,
                (yesterday_str, growth_stage, das),
            )
            return

        write_stress_events(conn, yesterday_str, stress_events, growth_stage, das)
        log.info("wrote %d stress event(s) for %s", len(stress_events), yesterday_str)


def main() -> None:
    """
    Entry point: run the stress evaluation loop with a 24-hour sleep between
    cycles. The first evaluation runs immediately on startup (no initial sleep),
    then repeats every STRESS_RUNNER_INTERVAL_SECONDS seconds.
    """
    log.info("daily_stress_runner starting; interval=%ds", SLEEP_SECONDS)
    while True:
        try:
            run_once()
        except Exception:
            log.exception("daily_stress_runner cycle failed — will retry after sleep")
        log.info("sleeping %ds until next evaluation", SLEEP_SECONDS)
        time.sleep(SLEEP_SECONDS)


if __name__ == "__main__":
    main()
