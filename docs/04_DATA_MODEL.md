# 04 — Data Model (SQLite)

One SQLite file, `/data/sensor_data.db`, shared by all services. The **collector owns schema
creation and migrations**. Follow the backward-compatible rules: `CREATE TABLE IF NOT EXISTS`,
add columns with `ALTER TABLE ... ADD COLUMN ... DEFAULT ...` wrapped in try/except, never drop.

## `sensor_readings`

```sql
CREATE TABLE IF NOT EXISTS sensor_readings (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id            TEXT    NOT NULL,
    temperature        REAL,
    humidity           REAL,
    pressure           REAL,          -- unpopulated: no barometer in this hardware generation (DHT22)
    dew_point          REAL,
    soil_temp          REAL,          -- DS18B20 root-zone temperature, °C
    soil_moisture      INTEGER,       -- raw ADC 0..4095
    soil_moisture_pct  REAL,          -- calibrated 0..100 % (may be NULL if uncalibrated)
    lw_flag            INTEGER DEFAULT 0,
    leaf_wetness_hours REAL    DEFAULT 0.0,
    pressure_drop_rate REAL,          -- unpopulated: no barometer in this hardware generation (DHT22)
    uv_raw             INTEGER,       -- GUVA-S12SD raw ADC; log only, not a risk-engine input
    uv_index           REAL,          -- calibrated UV index; log only, not a risk-engine input
    battery            REAL,
    pan                INTEGER,       -- solar-tracker telemetry; log only
    tilt               INTEGER,       -- solar-tracker telemetry; log only
    ldr_tl             INTEGER,       -- raw LDR ADC, top-left; log only
    ldr_tr             INTEGER,       -- raw LDR ADC, top-right; log only
    ldr_bl             INTEGER,       -- raw LDR ADC, bottom-left; log only
    ldr_br             INTEGER,       -- raw LDR ADC, bottom-right; log only
    ldr_age_ms         INTEGER,       -- ms since the LDR quad was last actually read
    quality_flag       INTEGER DEFAULT 0,
    timestamp          INTEGER NOT NULL,           -- epoch seconds
    created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_sr_node ON sensor_readings(node_id);
CREATE INDEX IF NOT EXISTS idx_sr_ts   ON sensor_readings(timestamp);
```

Collector must accept **both** old and new key names when parsing MQTT JSON
(`temp`/`temperature`, `soil`/`soil_moisture`, `lw_flag`/`high_humidity_flag`, `soil_temp`,
`uv_raw`/`uv`), storing NULL when a field is absent. This tolerates firmware transitions
without data loss. It also translates the firmware's `-999.0` error sentinel (see
`docs/03_PROTOCOL.md` §1) back to a true NULL, so a flagged bad reading never pollutes an
average/min/max.

## `forecasts`

```sql
CREATE TABLE IF NOT EXISTS forecasts (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    forecast_for       TEXT NOT NULL,      -- ISO-8601
    temp_forecast      REAL,
    humidity_forecast  REAL,
    pressure_forecast  REAL,
    soil_temp_forecast REAL,               -- NEW: needed by stem-rot model
    confidence_low     REAL,
    confidence_high    REAL
);
CREATE INDEX IF NOT EXISTS idx_fc_for ON forecasts(forecast_for);
```

The forecaster deletes rows older than 72 h each cycle and writes 48 fresh hourly rows.

## `alerts`

```sql
CREATE TABLE IF NOT EXISTS alerts (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    alert_type        TEXT NOT NULL,       -- 'stem_rot' | 'anthracnose' | future
    risk_score        REAL,
    peak_window_start TEXT,
    peak_window_end   TEXT,
    recommendation    TEXT,
    features_json     TEXT,                -- snapshot of features at alert time (for ML)
    rule_scores_json  TEXT,                -- snapshot of rule scores (for ML)
    acknowledged      INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_al_type ON alerts(alert_type);
CREATE INDEX IF NOT EXISTS idx_al_ack  ON alerts(acknowledged);
```

`features_json` and `rule_scores_json` are stored **on the alert** so that when a grower later
gives feedback, the exact inputs are available to build a training example (no need to
reconstruct history).

## `feedback`

```sql
CREATE TABLE IF NOT EXISTS feedback (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id         INTEGER REFERENCES alerts(id),
    farmer_action    TEXT,                 -- 'confirmed' | 'not_found' | 'not_checked'
    observed_outcome TEXT,
    feedback_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

## Retention

- `sensor_readings`: keep all (SQLite handles a season of 15-min data easily).
- `forecasts`: rolling 72 h.
- `alerts` / `feedback`: keep all (they are the learning record and the audit trail).

## Notes for the builder

- Define the calibrated-moisture conversion in exactly one place (bridge OR collector OR a
  shared util) to avoid drift.
- Store timestamps consistently (epoch seconds in `sensor_readings.timestamp`; ISO-8601 in
  forecast/alert time fields). Document the timezone assumption (use local IST or UTC — pick
  one and be consistent; the demo is in IST).
