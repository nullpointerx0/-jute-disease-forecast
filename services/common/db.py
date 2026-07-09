"""
Shared SQLite schema + connection helper for the jute fog-computing stack.

Schema is defined once here and imported by every Python service (collector,
seed_weather, forecaster, risk_engine, dashboards) so there is exactly one
source of truth. Every service calls init_db() at startup; this is idempotent
(CREATE TABLE IF NOT EXISTS / guarded ALTER TABLE) so call order between
containers never matters and no service has to wait on another to create the
schema.

Backward-compatibility rule (docs/01_ARCHITECTURE.md §5, docs/04_DATA_MODEL.md):
never drop a table, only add columns with defaults.
"""

import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.environ.get("DB_PATH", "/data/sensor_data.db")

# Columns that must exist on sensor_readings. Used both for initial CREATE
# TABLE and for backfilling older DB files via ALTER TABLE ADD COLUMN, so
# a DB created by an older version of this project self-upgrades in place.
#
# Hardware note: this build uses a DHT22 (not a BME280), so there is no
# barometric pressure sensor. `pressure` / `pressure_drop_rate` columns are
# kept per the backward-compatibility rule below (never drop a column) but
# are no longer populated by the collector — they will read NULL on all rows
# written by this version. Do not resurrect the old pressure-drop anthracnose
# nudge against these NULL columns; see docs/05_DISEASE_MODELS.md.
_SENSOR_READINGS_COLUMNS = [
    ("node_id", "TEXT NOT NULL DEFAULT ''"),
    ("temperature", "REAL"),
    ("humidity", "REAL"),
    ("pressure", "REAL"),               # unpopulated as of the DHT22 hardware change
    ("dew_point", "REAL"),
    ("soil_temp", "REAL"),
    ("soil_moisture", "INTEGER"),
    ("soil_moisture_pct", "REAL"),
    ("lw_flag", "INTEGER DEFAULT 0"),
    ("leaf_wetness_hours", "REAL DEFAULT 0.0"),
    ("pressure_drop_rate", "REAL"),     # unpopulated as of the DHT22 hardware change
    ("uv_raw", "INTEGER"),              # GUVA-S12SD raw ADC; calibrated host-side, log only
    ("uv_index", "REAL"),               # calibrated UV index; log only, not used in risk scoring
    ("battery", "REAL"),
    ("pan", "INTEGER"),                 # solar-tracker telemetry; log only
    ("tilt", "INTEGER"),                # solar-tracker telemetry; log only
    ("ldr_tl", "INTEGER"),              # raw LDR ADC, top-left; log only
    ("ldr_tr", "INTEGER"),              # raw LDR ADC, top-right; log only
    ("ldr_bl", "INTEGER"),              # raw LDR ADC, bottom-left; log only
    ("ldr_br", "INTEGER"),              # raw LDR ADC, bottom-right; log only
    ("ldr_age_ms", "INTEGER"),          # ms since the LDR quad was last actually read
    ("quality_flag", "INTEGER DEFAULT 0"),
    ("timestamp", "INTEGER NOT NULL DEFAULT 0"),
]


def get_conn():
    """New connection per call; SQLite + WAL handles multiple container
    processes reading/writing the same file reasonably well for this
    workload's low write volume (15-min sensor cadence, 15-min engine loop)."""
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def connection():
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    """Create all tables/indexes if absent. Safe to call from every service
    on every startup."""
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    with connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sensor_readings (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                node_id            TEXT    NOT NULL,
                temperature        REAL,
                humidity           REAL,
                pressure           REAL,
                dew_point          REAL,
                soil_temp          REAL,
                soil_moisture      INTEGER,
                soil_moisture_pct  REAL,
                lw_flag            INTEGER DEFAULT 0,
                leaf_wetness_hours REAL    DEFAULT 0.0,
                pressure_drop_rate REAL,
                uv_raw             INTEGER,
                uv_index           REAL,
                battery            REAL,
                pan                INTEGER,
                tilt               INTEGER,
                ldr_tl             INTEGER,
                ldr_tr             INTEGER,
                ldr_bl             INTEGER,
                ldr_br             INTEGER,
                ldr_age_ms         INTEGER,
                quality_flag       INTEGER DEFAULT 0,
                timestamp          INTEGER NOT NULL,
                created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sr_node ON sensor_readings(node_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sr_ts   ON sensor_readings(timestamp);")

        # Self-upgrade path for DBs created by an earlier schema version.
        existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(sensor_readings);")}
        for col_name, col_def in _SENSOR_READINGS_COLUMNS:
            if col_name not in existing_cols:
                try:
                    conn.execute(f"ALTER TABLE sensor_readings ADD COLUMN {col_name} {col_def};")
                except sqlite3.OperationalError:
                    pass  # column already added concurrently by another service

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS forecasts (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                forecast_for       TEXT NOT NULL,
                temp_forecast      REAL,
                humidity_forecast  REAL,
                pressure_forecast  REAL,   -- unpopulated as of the DHT22 hardware change (no barometer)
                soil_temp_forecast REAL,
                confidence_low     REAL,
                confidence_high    REAL
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_fc_for ON forecasts(forecast_for);")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                alert_type        TEXT NOT NULL,
                risk_score        REAL,
                rule_score        REAL,
                peak_window_start TEXT,
                peak_window_end   TEXT,
                recommendation    TEXT,
                features_json     TEXT,
                rule_scores_json  TEXT,
                ml_mode           TEXT DEFAULT 'rules_only',
                acknowledged      INTEGER DEFAULT 0
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_al_type ON alerts(alert_type);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_al_ack  ON alerts(acknowledged);")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS feedback (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                alert_id         INTEGER REFERENCES alerts(id),
                farmer_action    TEXT,
                observed_outcome TEXT,
                is_proxy_label   INTEGER DEFAULT 0,
                feedback_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_fb_alert ON feedback(alert_id);")

        # ------------------------------------------------------------------ #
        # Yield prediction + growth stage system tables                        #
        # (added alongside existing schema — no existing tables modified)      #
        # ------------------------------------------------------------------ #

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS season_config (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                sowing_date           TEXT NOT NULL,
                seed_variety          TEXT NOT NULL,
                field_area_hectares   REAL DEFAULT 1.0,
                irrigation_type       TEXT DEFAULT 'rainfed',
                created_at            TEXT DEFAULT CURRENT_TIMESTAMP,
                is_active             INTEGER DEFAULT 1
            );
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS yield_stress_ledger (
                id                             INTEGER PRIMARY KEY AUTOINCREMENT,
                date                           TEXT NOT NULL,
                stress_type                    TEXT NOT NULL,
                severity                       REAL,
                growth_stage                   TEXT,
                days_after_sowing              INTEGER,
                estimated_yield_impact_percent REAL,
                notes                          TEXT
            );
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ysl_date ON yield_stress_ledger(date);")

