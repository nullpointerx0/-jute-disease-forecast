# 03 — Protocols & Data Formats

## 1. Sensor-node ESP-NOW struct

The sensor and gateway must share a **byte-identical** C struct. Current layout (both
branches — this struct is identical whether the gateway then goes out over USB serial or
WiFi/HTTPS):

```c
struct SensorData {
  char  id[20];             // node id, e.g. "JUTE_NODE_1"
  float temp;                // air temperature, degC (DHT22). -999.0 + quality_flag=1 on failure.
  float humidity;              // relative humidity, %        (DHT22). -999.0 + quality_flag=1 on failure.
  float dew_point;               // computed on-device (Magnus), from temp+humidity
  float soil_temp;                 // soil temperature, degC       (DS18B20)
  int   soil;                        // capacitive soil moisture, raw ADC 0..4095
  int   lw_flag;                       // leaf-wetness flag: humidity > 85% ? 1 : 0
  int   uv_raw;                          // GUVA-S12SD, raw ADC 0..4095 (calibrated host-side)
  float battery;                           // volts, after divider scaling
  int   pan;                                 // solar-tracker pan angle, degrees 0..180 (telemetry only)
  int   tilt;                                  // solar-tracker tilt angle, degrees 0..180 (telemetry only)
  int   ldr_tl;                                  // raw LDR ADC, top-left     (-1 = not yet read)
  int   ldr_tr;                                    // raw LDR ADC, top-right    (-1 = not yet read)
  int   ldr_bl;                                      // raw LDR ADC, bottom-left  (-1 = not yet read)
  int   ldr_br;                                        // raw LDR ADC, bottom-right (-1 = not yet read)
  unsigned long ldr_age_ms;                              // ms since the LDR quad was last actually read
  int   quality_flag;                                       // 1 = one or more readings failed/out of range
  unsigned long ts;                                           // millis() since boot
};
```

No barometric pressure field — this build uses a DHT22, not a BME280 (`docs/02_HARDWARE.md`).

**Honest-failure convention:** if a sensor read fails or is out of physical range, the
firmware reports the fixed sentinel `-999.0` (float fields) and sets `quality_flag = 1`,
rather than substituting a smooth fabricated value. Consumers (the collector) convert this
sentinel back to a true NULL — see `docs/04_DATA_MODEL.md`. Never reintroduce a
synthetic/simulated fallback for a failed sensor read; that would violate this project's
"no synthetic data" rule.

Notes:
- Send interval: `900000UL` ms (15 min). ESP-NOW channel fixed and identical on both nodes.
- `pan`/`tilt`/`ldr_*`/`battery` are solar-tracking/power telemetry — logged for the
  dashboards, never consumed by the risk engine or the forecaster.

## 2. Gateway → ingest path (branch-specific — pick the one you're on)

### `local` branch: USB serial

Gateway prints one line per received packet over USB serial:

```
#DATA#{"node_id":"JUTE_NODE_1","temp":31.4,"humidity":88.2,
"dew_point":29.1,"soil_temp":30.2,"soil":2450,"lw_flag":1,"uv_raw":1840,
"battery":3.97,"pan":92,"tilt":47,"ldr_tl":2100,"ldr_tr":1950,
"ldr_bl":2200,"ldr_br":2080,"ldr_age_ms":41000,"quality_flag":0,"ts":123456}
```

- Sentinel prefix `#DATA#` lets the host bridge ignore boot logs / noise.
- JSON keys are lower_snake_case and stable.
- `scripts/serial_bridge/serial_bridge.py` reads these lines, adds temporal context (see §3),
  and republishes to MQTT.

### `master` branch: WiFi + HTTPS bridge

Gateway POSTs the same fields (JSON body, `X-API-Key` header) to `services/bridge/`'s
`/ingest` endpoint:

```
POST https://<bridge-host>:8443/ingest
X-API-Key: <SMARTAGRI_API_KEY>
Content-Type: application/json

{"node_id":"JUTE_NODE_1","timestamp":1720000000,"temp":31.4,"humidity":88.2,
 "dew_point":29.1,"soil_temp":30.2,"soil":2450,"lw_flag":1,"uv_raw":1840,
 "battery":3.97,"pan":92,"tilt":47,"ldr_tl":2100,"ldr_tr":1950,
 "ldr_bl":2200,"ldr_br":2080,"ldr_age_ms":41000,"quality_flag":0}
```

The bridge validates the API key and republishes to the same MQTT topic the serial path
uses (see §4) — the collector does not know or care which branch's gateway produced a
given reading.

## 3. Host-side temporal enrichment

Whichever branch's ingest path is in use, the same enrichment happens before/at the point a
reading reaches MQTT:

- `leaf_wetness_hours` — count of the last 12 h of readings where `lw_flag == 1`
  (rolling; captures *duration*, not an instant). A single wet hour is harmless; ≥ 8
  consecutive wet hours is a fungal invitation. Computed by `serial_bridge.py` (`local`
  branch) using a small in-memory ring buffer.
- `soil_moisture_pct` / `uv_index` — two-point/dark-offset calibrations applied host-side by
  the collector (`services/common/calibration.py`) — the one place these conversions happen,
  regardless of which branch's ingest path produced the raw ADC values.

There is no pressure-drop-rate enrichment in this build (no barometer).

## 4. MQTT

- Broker: Mosquitto, port 1883, anonymous on the local network (harden later if needed).
- **Publish topic:** `jute/sensors/<node_id>` (e.g. `jute/sensors/JUTE_NODE_1`).
- **Collector subscription:** `jute/sensors/#`.
- Payload: the sensor fields (+ `leaf_wetness_hours` from the `local` branch's serial bridge;
  the `master` branch's bridge does not add `leaf_wetness_hours` itself — the collector
  computes what it can from the raw fields it receives either way).
- Make broker host/port/topic environment-configurable; default topic in one place shared by
  firmware config, bridge(s), and collector so they can't drift apart.

## 5. Forecast record (produced by forecaster → `forecasts` table)

One row per forecast hour (48 rows per cycle):

```json
{
  "forecast_for": "2026-07-09T14:00:00",
  "temp_forecast": 32.1,
  "humidity_forecast": 86.4,
  "soil_temp_forecast": 30.8,
  "confidence_low": 30.4,
  "confidence_high": 33.9
}
```

`pressure_forecast` still exists as a DB column (backward compatibility) but is always NULL
in this build — no barometer.

## 6. Alert record (produced by risk_engine → `alerts` table)

```json
{
  "alert_type": "stem_rot",                // stem_rot | anthracnose | (future: ...)
  "risk_score": 72.5,                      // 0..100
  "peak_window_start": "2026-07-10T12:00:00",
  "peak_window_end":   "2026-07-10T18:00:00",
  "recommendation": "Relieve drought stress: irrigate to raise root-zone soil moisture; ...",
  "created_at": "2026-07-08T09:00:00",
  "acknowledged": 0
}
```

## 7. Feedback record (grower → `feedback` table)

```json
{
  "alert_id": 42,
  "farmer_action": "confirmed",            // confirmed | not_found | not_checked
  "observed_outcome": "grey lesions on lower stem",
  "feedback_at": "2026-07-12T07:30:00"
}
```

Only `confirmed` (label 1) and `not_found` (label 0) become ML training examples;
`not_checked` is stored but ignored by training.
