# 03 — Protocols & Data Formats

## 1. Sensor-node ESP-NOW struct

The sensor and gateway must share a **byte-identical** C struct. Suggested layout:

```c
struct SensorData {
  char  id[20];        // node id, e.g. "JUTE_NODE_1"
  float temp;          // air temperature, °C   (BME280)
  float humidity;      // relative humidity, %  (BME280)
  float pressure;      // pressure, hPa         (BME280)
  float dew_point;     // computed on-device (Magnus)
  float soil_temp;     // soil temperature, °C  (DS18B20)   <-- NEW in this build
  int   soil;          // capacitive soil moisture, raw ADC 0..4095
  int   lw_flag;       // leaf-wetness flag: humidity > 85% ? 1 : 0
  float battery;       // volts
  unsigned long ts;    // millis() since boot
};
```

Notes:
- Add `soil_temp` **after** the existing fields where possible; keep old fields to ease any
  transition. The gateway and sensor structs must match exactly (same order, same types).
- Send interval: `900000UL` ms (15 min). ESP-NOW channel fixed and identical on both nodes.

## 2. Gateway serial framing

Gateway prints one line per received packet:

```
#DATA#{"node_id":"JUTE_NODE_1","temp":31.4,"humidity":88.2,"pressure":1004.1,
"dew_point":29.1,"soil_temp":30.2,"soil":2450,"lw_flag":1,"battery":3.97,"ts":123456}
```

- Sentinel prefix `#DATA#` lets the host bridge ignore boot logs / noise.
- JSON keys are lower_snake_case and stable.

## 3. Host `serial_bridge.py` — enrichment layer

The bridge reads gateway serial lines, and **adds temporal context** the MCU can't cheaply
maintain, then republishes to MQTT:

- `leaf_wetness_hours` — count of the last 12 h of readings where `lw_flag == 1`
  (rolling; captures *duration*, not an instant). A single wet hour is harmless; ≥ 8
  consecutive wet hours is a fungal invitation.
- `pressure_drop_rate` — `pressure_now - pressure_3h_ago` (hPa over 3 h). A steep negative
  value signals an incoming front / rain → imminent leaf wetting.
- `soil_moisture_pct` — optional: apply two-point calibration (`soil_dry_adc`, `soil_wet_adc`)
  to convert raw `soil` to 0–100 %. If the bridge doesn't do it, the collector or risk engine
  must (define it in exactly one place).

The bridge keeps a small in-memory ring buffer of recent readings to compute the above.

## 4. MQTT

- Broker: Mosquitto, port 1883, anonymous on the local network (harden later if needed).
- **Publish topic:** `jute/sensors/<node_id>` (e.g. `jute/sensors/JUTE_NODE_1`).
- **Collector subscription:** `jute/sensors/#`.
- Payload: the enriched JSON object (sensor fields + `leaf_wetness_hours`,
  `pressure_drop_rate`, optional `soil_moisture_pct`).
- Make broker host/port/topic environment-configurable; default topic in one place shared by
  firmware config, bridge, and collector so they can't drift apart.

## 5. Forecast record (produced by forecaster → `forecasts` table)

One row per forecast hour (48 rows per cycle):

```json
{
  "forecast_for": "2026-07-09T14:00:00",
  "temp_forecast": 32.1,
  "humidity_forecast": 86.4,
  "pressure_forecast": 1003.2,
  "soil_temp_forecast": 30.8,
  "confidence_low": 30.4,
  "confidence_high": 33.9
}
```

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
