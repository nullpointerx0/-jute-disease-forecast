# 02 — Hardware

## 1. Nodes

Two ESP32 dev boards:
- **Sensor node** — reads sensors, transmits via ESP-NOW every 15 min.
- **Gateway node** — receives ESP-NOW packets, prints them over USB serial to the host.

Radio is **ESP-NOW** (Espressif 2.4 GHz peer-to-peer). Realistic range is tens of metres to
~200 m line-of-sight. **Do not call this LoRa** anywhere in code, comments, or docs. If range
becomes a real requirement later, that is a separate hardware project (RFM95/SX127x); it is
explicitly out of scope for this build.

## 2. Sensor-node Bill of Materials

| Component | Interface | ESP32 pin | Notes |
|-----------|-----------|-----------|-------|
| ESP32 dev board | — | — | STA mode, no WiFi association, fixed ESP-NOW channel |
| BME280 | I2C (0x76) | SDA/SCL (default) | temperature °C, humidity %, pressure hPa |
| Capacitive soil-moisture sensor | ADC | GPIO 33 | raw 0–4095; **must be calibrated** (see §4) |
| **DS18B20 soil-temperature probe** | 1-Wire | GPIO 32 (data) | **needs 4.7 kΩ pull-up** between data and 3.3 V |
| Battery voltage divider | ADC | GPIO 35 | scale 12-bit ADC → 0–4.2 V |

Waterproof (stainless) DS18B20 variant recommended for burying at root depth.

## 3. Wiring notes

- **DS18B20:** VDD→3.3 V, GND→GND, DATA→GPIO 32, and a **4.7 kΩ resistor from DATA to 3.3 V**
  (mandatory — without it the bus floats and reads garbage / 85 °C default). Use libraries
  `OneWire` + `DallasTemperature`. Insert the probe at root zone depth (~5–10 cm), where stem
  rot dynamics live.
- **BME280:** I2C address 0x76 (some breakouts are 0x77 — make it configurable).
- Keep the DS18B20 1-Wire pin and the capacitive-moisture ADC pin physically separated from
  the battery-divider ADC to reduce cross-noise.

## 4. Calibration & placement (free accuracy — required)

- **Soil moisture (two-point calibration).** Record the raw ADC in (a) dry air and (b) a
  saturated/submerged sample. Store `soil_dry_adc` and `soil_wet_adc` as config; convert
  readings to a 0–100 % "relative soil moisture" (higher = wetter). The stem-rot model needs a
  *meaningful* low-moisture threshold, not an arbitrary raw ADC number.
- **Radiation shield + canopy placement.** Mount BME280 at canopy height, shaded from direct
  sun in a simple radiation shield. Humidity thresholds pivot at RH 90–95 %; a sun-baked sensor
  reads garbage and flips risk state. Placement error dwarfs sensor error.
- **Soil probe depth** kept constant across the field for comparability.

## 5. On-device computation (keep minimal)

The sensor firmware computes only:
- **Dew point** via the Magnus approximation (proxy for overnight leaf condensation).
- **Leaf-wetness flag** `lw_flag` = (humidity > 85 %) ? 1 : 0. This is an approximation of an
  actual leaf-wetness sensor; note it as such in comments. (A real leaf-wetness sensor is a
  future accuracy upgrade, not in this build.)

Everything temporal (leaf-wetness *hours*, pressure-drop *rate*) is computed by the host
`serial_bridge`, not the MCU. See `docs/03_PROTOCOL.md`.

## 6. Sensor → variable → disease mapping (why each part exists)

| Measured / derived | Feeds | Disease relevance |
|--------------------|-------|-------------------|
| Soil temperature (DS18B20) | stem-rot model | Microsclerotia germinate at 28–35 °C |
| Soil moisture (calibrated) | stem-rot model | Low soil moisture (<~60 %) = drought stress favouring charcoal rot |
| Air temperature (BME280) | anthracnose + growth-stress | Anthracnose optimum 20–30 °C |
| Humidity (BME280) | anthracnose | Infection needs RH > 90–95 % / leaf wetness |
| Dew point (derived) | anthracnose | Overnight condensation → leaf wetting |
| Leaf-wetness flag/hours | anthracnose | Duration of surface wetness drives germination |
| Pressure + drop-rate | rain anticipation | Falling barometer → incoming rain → wetting soon |
| Battery | health | Node uptime / data-quality gating |

Full thresholds and citations: `docs/05_DISEASE_MODELS.md`.
