# 02 — Hardware

## 1. Nodes

Two ESP32 dev boards:
- **Sensor node** — reads sensors, transmits via ESP-NOW every 15 min. Identical firmware
  and hardware regardless of which branch/deployment you use.
- **Gateway node** — receives ESP-NOW packets. On the `master` branch it connects to WiFi and
  POSTs to the `services/bridge/` ingest service over HTTPS. On the `local` branch it has no
  WiFi at all and instead prints them over USB serial to the host. The two branches ship
  different `firmware/gateway/gateway.ino` files — do not merge them.

Radio between the two nodes is **ESP-NOW** (Espressif 2.4 GHz peer-to-peer). Realistic range
is tens of metres to ~200 m line-of-sight. **Never label this radio with the name of a
long-range sub-GHz module** anywhere in code, comments, or docs. If real long-range coverage
becomes a requirement later, that is a separate hardware project (e.g. RFM95/SX127x-class
modules); it is explicitly out of scope for this build.

## 2. Sensor-node Bill of Materials

| Component | Interface | ESP32 pin | Notes |
|-----------|-----------|-----------|-------|
| ESP32 dev board | — | — | STA mode; WiFi only briefly associated for gateway/channel-lock purposes, not for the sensor node itself |
| DHT22 (AM2302) | Digital, 1-wire-ish | GPIO 4 | 10 kΩ pull-up to 3.3 V; temperature °C + humidity % |
| Capacitive soil-moisture sensor | ADC1 | GPIO 33 | raw 0–4095; **must be calibrated** (see §4) |
| **DS18B20 soil-temperature probe** | 1-Wire | GPIO 18 (data) | **needs 4.7 kΩ pull-up** between data and 3.3 V |
| GUVA-S12SD UV sensor | ADC1 | GPIO 32 | raw 0–4095; calibrated host-side (see §4); log-only, not a risk-engine input |
| Battery voltage divider | ADC1 | GPIO 35 | scale 12-bit ADC → real cell voltage via a documented divider ratio |
| Pan servo (solar-tracking) | PWM | GPIO 16 | telemetry/demo feature; see §5 |
| Tilt servo (solar-tracking) | PWM | GPIO 17 | telemetry/demo feature; see §5 |
| LDR — top-left | ADC1 | GPIO 34 | readable even while WiFi/ESP-NOW is running |
| LDR — top-right | ADC2 | GPIO 27 | **unreadable while WiFi/ESP-NOW is running** — see §5 |
| LDR — bottom-left | ADC2 | GPIO 25 | **unreadable while WiFi/ESP-NOW is running** — see §5 |
| LDR — bottom-right | ADC2 | GPIO 26 | **unreadable while WiFi/ESP-NOW is running** — see §5 |

No barometric pressure sensor (BME280) in this build — an earlier hardware generation used
one; this build uses a DHT22 for air temperature/humidity instead, and there is no direct
pressure substitute. The old pressure-drop "rain is coming" heuristic has been removed from
the anthracnose rule accordingly (`docs/05_DISEASE_MODELS.md`).

Waterproof (stainless) DS18B20 variant recommended for burying at root depth.

## 3. Wiring notes

- **DHT22:** VDD→3.3 V, GND→GND, DATA→GPIO 4, with a 10 kΩ pull-up resistor from DATA to
  3.3 V. Use the "DHT sensor library" (Adafruit) via the Arduino Library Manager.
- **DS18B20:** VDD→3.3 V, GND→GND, DATA→GPIO 18, and a **4.7 kΩ resistor from DATA to 3.3 V**
  (mandatory — without it the bus floats and reads garbage / 85 °C default). Use libraries
  `OneWire` + `DallasTemperature`. Insert the probe at root zone depth (~5–10 cm), where stem
  rot dynamics live.
- **GUVA-S12SD:** VCC→3.3 V, GND→GND, OUT→GPIO 32 (ADC1, safe to read continuously).
- **Battery divider:** size the divider so the ESP32's 3.3 V ADC never sees more than 3.3 V at
  full charge; the firmware's `BATT_DIVIDER_RATIO` constant must match your actual resistor
  values (see §4).
- **Solar-tracking servos:** standard hobby servos (e.g. SG90-class), signal on GPIO 16/17,
  powered from a source that can supply their stall current (not directly off the ESP32's
  3.3 V rail for anything beyond a micro-servo).
- **LDR quadrant:** four LDRs in a voltage-divider configuration (LDR + fixed resistor per
  channel), physically arranged in a top-left/top-right/bottom-left/bottom-right pattern
  around the tracked panel. **Wiring polarity (whether more light reads as a higher or lower
  ADC value) is not specified here** — it depends on which side of each divider the LDR sits
  on, and must be verified empirically once assembled. `firmware/sensor/sensor.ino` has an
  `LDR_POLARITY_INVERTED` flag to flip the sign without changing the tracking logic.
- Keep the DS18B20 1-Wire pin and the capacitive-moisture/UV ADC pins physically separated
  from the battery-divider ADC to reduce cross-noise.

## 4. Calibration & placement (free accuracy — required)

- **Soil moisture (two-point calibration).** Record the raw ADC in (a) dry air and (b) a
  saturated/submerged sample. Store `SOIL_DRY_ADC` and `SOIL_WET_ADC` as config; convert
  readings to a 0–100 % "relative soil moisture" (higher = wetter) — done host-side in
  `services/common/calibration.py`, the one place this conversion happens. The stem-rot model
  needs a *meaningful* low-moisture threshold, not an arbitrary raw ADC number.
- **UV (GUVA-S12SD) calibration.** Same one-place philosophy: the firmware sends the raw ADC
  value only; `services/common/calibration.py`'s `uv_adc_to_index()` converts it to an
  approximate UV index using a dark-offset/slope model (`UV_VREF_V`, `UV_DARK_V`,
  `UV_SLOPE_V` in `.env.example`). This is logged for the dashboards; no disease model in this
  build uses it (see docs/05_DISEASE_MODELS.md) — do not wire it into scoring without first
  finding and citing a real source.
- **Radiation shield + canopy placement.** Mount the DHT22 at canopy height, shaded from
  direct sun in a simple radiation shield. Humidity thresholds pivot at RH 90–95 %; a
  sun-baked sensor reads garbage and flips risk state. Placement error dwarfs sensor error.
- **Soil probe depth** kept constant across the field for comparability.
- **Battery divider ratio.** `BATT_DIVIDER_RATIO` (firmware) must match your actual resistor
  divider — measure your board's real output with a multimeter at a known battery voltage and
  solve for the ratio rather than trusting a datasheet nominal value.
- **LDR quadrant polarity.** See "Wiring notes" above — verify empirically, there is no
  factory-standard polarity for a hand-wired 4-LDR array.

## 5. Solar tracking (demo/telemetry feature — not disease-relevant)

The sensor node drives a small pan/tilt servo rig, logged alongside the environmental
readings purely as telemetry (`pan`, `tilt`, `ldr_tl`, `ldr_tr`, `ldr_bl`, `ldr_br` columns).
It does **not** feed any disease scoring.

- **Baseline motion** is an open-loop simulated east→west sweep (a fixed timer-driven
  pan/tilt trajectory), duty-cycled — active for a short burst, then the servos are detached
  (idle) for the rest of each cycle to save battery.
- **Real closed-loop correction** happens periodically from the 4-LDR quadrant. This is the
  part that needed real engineering: three of the four LDR pins are on the ESP32's ADC2,
  which the silicon makes **unreadable for the entire time the WiFi/ESP-NOW driver is
  running** — not just during active transmission. `firmware/sensor/sensor.ino` handles this
  by briefly tearing down ESP-NOW (`esp_now_deinit()` + `WiFi.mode(WIFI_OFF)`), reading all 4
  LDRs together, then bringing the radio back up and re-registering the ESP-NOW peer. This
  happens at most once every `LDR_READ_INTERVAL_MS` (default 5 min), not every loop, to limit
  the time the node is unreachable.
- **Not hardware-verified.** This exact WiFi-stop/restart-around-LDR-read approach was
  designed for this build — an earlier version of this sensor set defined the LDR pins but
  never actually wired up periodic reads, for the same ADC2 reason. Verify on real hardware
  before trusting it in the field, and re-check the LDR polarity assumption (§3/§4) once
  assembled.

## 6. Sensor → variable → disease mapping (why each part exists)

| Measured / derived | Feeds | Disease relevance |
|--------------------|-------|-------------------|
| Soil temperature (DS18B20) | stem-rot model | Microsclerotia germinate at 28–35 °C |
| Soil moisture (calibrated) | stem-rot model | Low soil moisture (<~60 %) = drought stress favouring charcoal rot |
| Air temperature (DHT22) | anthracnose + growth-stress | Anthracnose optimum 20–30 °C |
| Humidity (DHT22) | anthracnose | Infection needs RH > 90–95 % / leaf wetness |
| Dew point (derived) | anthracnose | Overnight condensation → leaf wetting |
| Leaf-wetness flag/hours | anthracnose | Duration of surface wetness drives germination |
| Battery | health | Node uptime / data-quality gating |
| UV index (GUVA-S12SD) | *(none — log only)* | No cited jute stem-rot/anthracnose UV threshold exists yet |
| Pan/tilt/LDR (solar tracking) | *(none — log only)* | Demo/telemetry feature, not agronomic |

Full thresholds and citations: `docs/05_DISEASE_MODELS.md`.
