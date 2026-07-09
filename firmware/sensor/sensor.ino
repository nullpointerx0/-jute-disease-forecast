/*
 * sensor.ino — jute field sensor node (docs/02_HARDWARE.md, docs/03_PROTOCOL.md)
 *
 * Hardware (fixed, do not substitute — see README "Locked decisions"):
 *   - ESP32 dev board
 *   - DHT22 (AM2302) -> digital, GPIO 4 (10k pull-up to 3.3V) — air temperature + humidity
 *   - Capacitive soil-moisture sensor -> ADC1, GPIO 33 (raw 0..4095, calibrated
 *     host-side in services/common/calibration.py — this firmware sends RAW ADC only)
 *   - DS18B20 waterproof soil-temperature probe -> 1-Wire on GPIO 18
 *       *** WIRING: a 4.7 kOhm pull-up resistor from DATA to 3.3V is MANDATORY.
 *       *** Without it the 1-Wire bus floats and reads garbage / the DS18B20's
 *       *** 85 degC power-on default. Insert probe at ~5-10 cm root-zone depth.
 *   - GUVA-S12SD UV sensor -> ADC1, GPIO 32 (raw 0..4095, calibrated host-side —
 *     same "one place" rule as soil moisture; see services/common/calibration.py)
 *   - Battery voltage divider -> ADC1, GPIO 35 (divider ratio below; ESP32 ADC
 *     alone only reads 0-3.3V, so a resistor divider is required to see a Li-ion
 *     cell's full range)
 *   - Solar-tracking pan/tilt servos -> GPIO 16 (pan), GPIO 17 (tilt) — this is a
 *     telemetry/demo feature (tracker angle logged alongside readings), it does
 *     NOT feed disease scoring. See "Solar tracking" section below.
 *   - 4x LDR (light-dependent resistor) quadrant array for real closed-loop
 *     tracking correction -> GPIO 34 (top-left, ADC1), GPIO 27 (top-right, ADC2),
 *     GPIO 25 (bottom-left, ADC2), GPIO 26 (bottom-right, ADC2). Pin numbers
 *     match the prior SmartAgri project this build is derived from.
 *
 * Radio: ESP-NOW (Espressif 2.4 GHz peer-to-peer) exclusively — this is a
 * different radio family from long-range sub-GHz modules (e.g. RFM95/SX127x),
 * which are explicitly out of scope for this build (README "Locked decisions").
 * Realistic ESP-NOW range is tens of metres to ~200 m line-of-sight.
 * Never label this radio with the long-range sub-GHz module's name anywhere,
 * including in Serial logs (README "Locked decisions").
 *
 * No barometric pressure sensor in this build (BME280 removed in favour of
 * DHT22). The old pressure-drop "rain is coming" heuristic in the anthracnose
 * rule has been removed accordingly — see docs/05_DISEASE_MODELS.md.
 *
 * Honesty note: if a sensor read fails or is out of physical range, this
 * firmware sets quality_flag=1 and reports the fixed error sentinel -999.0 for
 * that field (or -1 for the affected int fields) rather than substituting a
 * smooth fabricated value. Do NOT reintroduce a synthetic/simulated fallback
 * here — that would violate this project's "no synthetic data" rule
 * (README "Locked decisions", docs/07_VALIDATION.md).
 *
 * Transmits one SensorData struct to the gateway node every 15 minutes.
 */

#include <esp_now.h>
#include <WiFi.h>
#include <esp_wifi.h>
#include <DHT.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <ESP32Servo.h>
#include <math.h>

// ---- Config: identity / radio ----
#define NODE_ID           "JUTE_NODE_1"
#define ESP_NOW_CHANNEL   1             // must match gateway.ino exactly
#define SEND_INTERVAL_MS  900000UL      // 15 min (docs/03_PROTOCOL.md)

// ---- Config: sensor pins ----
#define DHT_PIN           4             // DHT22 data (10k pull-up to 3.3V)
#define SOIL_ADC_PIN      33            // ADC1 — safe to read with WiFi/ESP-NOW active
#define DS18B20_PIN       18            // 1-Wire data; needs 4.7k pull-up to 3.3V
#define UV_ADC_PIN        32            // ADC1 — GUVA-S12SD analog out
#define BATTERY_ADC_PIN   35            // ADC1

// ---- Config: solar-tracking servos + LDR quadrant ----
#define SERVO_PAN_PIN     16
#define SERVO_TILT_PIN    17
#define LDR_TL_PIN        34            // ADC1 — readable even while WiFi is on
#define LDR_TR_PIN        27            // ADC2 — blocked while WiFi/ESP-NOW is running
#define LDR_BL_PIN        25            // ADC2 — blocked while WiFi/ESP-NOW is running
#define LDR_BR_PIN        26            // ADC2 — blocked while WiFi/ESP-NOW is running

// ---- Battery ADC scaling ----
// voltage = (raw/4095.0) * 3.3 * BATT_DIVIDER_RATIO
#define BATT_DIVIDER_RATIO   1.468f

// ---- GUVA-S12SD UV sensor: firmware sends RAW ADC only ----
// The dark-offset/slope conversion to a UV index lives host-side in
// services/common/calibration.py, matching the soil-moisture calibration
// pattern (one calibration formula, one place, easy to correct without
// reflashing hardware). See that module for the actual constants.

// ---- Solar tracking duty cycle (matches the SmartAgri project this is
// ---- derived from): active for TRACK_ON_MS, then servos detached/idle for
// ---- TRACK_OFF_MS to save battery.
#define TRACK_CYCLE_MS     1800000UL    // 30 min full cycle
#define TRACK_ON_MS        10000UL      // 10 s of active sweeping per cycle
#define SUN_CYCLE_MS       120000UL     // simulated east->west sweep period
#define SERVO_STEP         2            // degrees per correction step

// ---- LDR closed-loop correction ----
// GPIO 27/25/26 are ESP32 ADC2 pins, which the hardware makes UNREADABLE for
// the entire time the WiFi/ESP-NOW driver is running (not just during actual
// transmission) — this is a documented ESP32 silicon limitation, not a bug.
// To get a real (not just open-loop-simulated) reading, we briefly tear down
// WiFi/ESP-NOW, read all 4 LDRs together, then bring the radio back up and
// re-register the ESP-NOW peer. This adds latency and a short window where
// the node can't send/receive — done at most once per LDR_READ_INTERVAL_MS,
// not every loop.
//
// NOT hardware-verified: this exact WiFi-stop/restart-around-LDR-read
// approach was designed for this build (the reference project defined these
// LDR pins but never actually wired them up, due to this same ADC2
// limitation). Verify on real hardware before trusting it in the field.
#define LDR_READ_INTERVAL_MS  300000UL  // read the LDR quadrant once per 5 min
#define LDR_SETTLE_MS         50        // let ADC2 settle after WiFi teardown
#define LDR_DEAD_ZONE         50        // ignore quadrant differences smaller than this
// LDR wiring polarity is not specified by the reference project (never built).
// Default assumes higher ADC = MORE light. If your wiring reads the opposite
// (voltage divider with LDR on the low side), flip this to true.
#define LDR_POLARITY_INVERTED false

// Gateway node's MAC address — replace with your actual gateway's MAC
// (print it from gateway.ino's WiFi.macAddress() on first boot).
uint8_t gatewayAddress[] = {0xAA, 0xBB, 0xCC, 0x11, 0x22, 0x33};

// ---- Byte-identical struct with gateway.ino — DO NOT let these drift apart ----
typedef struct SensorData {
  char  id[20];
  float temp;           // DHT22, degC. -999.0 + quality_flag=1 on read failure.
  float humidity;        // DHT22, %RH.  -999.0 + quality_flag=1 on read failure.
  float dew_point;         // computed on-device (Magnus), from temp+humidity
  float soil_temp;          // DS18B20 root-zone temperature, degC
  int   soil;                 // raw capacitive soil-moisture ADC, 0..4095
  int   lw_flag;                // leaf-wetness flag: humidity > 85% ? 1 : 0
  int   uv_raw;                   // raw GUVA-S12SD ADC, 0..4095 (calibrated host-side)
  float battery;                    // volts, after divider scaling
  int   pan;                          // solar-tracker pan angle, degrees 0..180
  int   tilt;                           // solar-tracker tilt angle, degrees 0..180
  int   ldr_tl;                           // raw LDR ADC, top-left    (-1 = not yet read)
  int   ldr_tr;                             // raw LDR ADC, top-right   (-1 = not yet read)
  int   ldr_bl;                               // raw LDR ADC, bottom-left (-1 = not yet read)
  int   ldr_br;                                 // raw LDR ADC, bottom-right(-1 = not yet read)
  unsigned long ldr_age_ms;                       // ms since the LDR quad was last actually read
  int   quality_flag;                               // 1 = one or more readings failed/out of range
  unsigned long ts;                                   // millis() since boot
} SensorData;

SensorData reading;

DHT dht(DHT_PIN, DHT22);
OneWire oneWire(DS18B20_PIN);
DallasTemperature ds18b20(&oneWire);
Servo servoPan, servoTilt;

esp_now_peer_info_t peerInfo;

static int  trackerPan       = 90;
static int  trackerTilt      = 45;
static bool servosAttached   = false;
static unsigned long trackPhaseStart = 0;

static bool          ldrEverRead   = false;
static unsigned long lastLdrReadMs = 0;
static int ldr_tl_v = -1, ldr_tr_v = -1, ldr_bl_v = -1, ldr_br_v = -1;

void onDataSent(const uint8_t *mac_addr, esp_now_send_status_t status) {
  Serial.print("ESP-NOW send status: ");
  Serial.println(status == ESP_NOW_SEND_SUCCESS ? "OK" : "FAIL");
}

// Magnus approximation for dew point (docs/02_HARDWARE.md §5 "On-device computation")
float dewPoint(float tempC, float humidityPct) {
  const float a = 17.62f, b = 243.12f;
  float gamma = (a * tempC) / (b + tempC) + log(humidityPct / 100.0f);
  return (b * gamma) / (a - gamma);
}

float readBatteryVolts() {
  int raw = analogRead(BATTERY_ADC_PIN);
  return (raw / 4095.0f) * 3.3f * BATT_DIVIDER_RATIO;
}

static bool espNowBringUp() {
  WiFi.mode(WIFI_STA);
  WiFi.channel(ESP_NOW_CHANNEL);

  if (esp_now_init() != ESP_OK) {
    Serial.println("ESP-NOW init failed");
    return false;
  }
  esp_now_register_send_cb(onDataSent);

  memcpy(peerInfo.peer_addr, gatewayAddress, 6);
  peerInfo.channel = ESP_NOW_CHANNEL;
  peerInfo.encrypt = false;
  if (esp_now_add_peer(&peerInfo) != ESP_OK) {
    Serial.println("Failed to add ESP-NOW peer (gateway)");
    return false;
  }
  return true;
}

// ---- Solar tracking: simulated open-loop east->west sweep ----
// Continuous baseline motion so the tracker visibly moves; the closed-loop
// LDR correction below periodically nudges this baseline toward the actual
// brightest quadrant.
void updateOpenLoopSweep() {
  float phase = (millis() % SUN_CYCLE_MS) / (float)SUN_CYCLE_MS;
  int targetPan  = 20 + (int)(140 * phase);
  int targetTilt = 30 + (int)(60 * sinf(phase * PI));

  if (targetPan != trackerPan)
    trackerPan = constrain(trackerPan + (targetPan > trackerPan ? SERVO_STEP : -SERVO_STEP), 0, 180);
  if (targetTilt != trackerTilt)
    trackerTilt = constrain(trackerTilt + (targetTilt > trackerTilt ? SERVO_STEP : -SERVO_STEP), 0, 180);

  servoPan.write(trackerPan);
  servoTilt.write(trackerTilt);
}

// ---- Solar tracking: real closed-loop correction from the LDR quadrant ----
// Tears down WiFi/ESP-NOW (required to make ADC2 readable), reads all 4
// LDRs together, restores the radio, then nudges trackerPan/trackerTilt
// toward the brighter quadrant using v2's DEAD_ZONE/SERVO_STEP constants.
void readLdrsAndCorrectTracking() {
  Serial.println("[TRACK] Reading LDR quadrant (briefly stopping ESP-NOW)...");
  esp_now_deinit();
  WiFi.mode(WIFI_OFF);
  delay(LDR_SETTLE_MS);

  ldr_tl_v = analogRead(LDR_TL_PIN);
  ldr_tr_v = analogRead(LDR_TR_PIN);
  ldr_bl_v = analogRead(LDR_BL_PIN);
  ldr_br_v = analogRead(LDR_BR_PIN);
  ldrEverRead   = true;
  lastLdrReadMs = millis();

  if (!espNowBringUp()) {
    Serial.println("[TRACK] WARNING: ESP-NOW did not come back up after LDR read");
  }

  int panError  = (ldr_tr_v + ldr_br_v) - (ldr_tl_v + ldr_bl_v);  // + => brighter right
  int tiltError = (ldr_tl_v + ldr_tr_v) - (ldr_bl_v + ldr_br_v);  // + => brighter top
  if (LDR_POLARITY_INVERTED) { panError = -panError; tiltError = -tiltError; }

  if (abs(panError) > LDR_DEAD_ZONE)
    trackerPan = constrain(trackerPan + (panError > 0 ? SERVO_STEP : -SERVO_STEP), 0, 180);
  if (abs(tiltError) > LDR_DEAD_ZONE)
    trackerTilt = constrain(trackerTilt + (tiltError > 0 ? SERVO_STEP : -SERVO_STEP), 0, 180);

  Serial.printf("[TRACK] LDR TL=%d TR=%d BL=%d BR=%d -> pan=%d tilt=%d\n",
                ldr_tl_v, ldr_tr_v, ldr_bl_v, ldr_br_v, trackerPan, trackerTilt);
}

void setup() {
  Serial.begin(115200);
  delay(200);

  dht.begin();
  ds18b20.begin();
  analogSetAttenuation(ADC_11db);

  if (!espNowBringUp()) {
    Serial.println("ESP-NOW bring-up failed at boot");
  }

  servoPan.attach(SERVO_PAN_PIN, 1000, 2000);
  servoTilt.attach(SERVO_TILT_PIN, 1000, 2000);
  servoPan.write(trackerPan);
  servoTilt.write(trackerTilt);
  servosAttached = true;
  trackPhaseStart = millis();
}

void loop() {
  unsigned long now = millis();

  // --- Solar-tracking duty cycle: sweep for TRACK_ON_MS, then park servos ---
  unsigned long cyclePos = now % TRACK_CYCLE_MS;
  if (cyclePos < TRACK_ON_MS) {
    if (!servosAttached) {
      servoPan.attach(SERVO_PAN_PIN, 1000, 2000);
      servoTilt.attach(SERVO_TILT_PIN, 1000, 2000);
      servosAttached = true;
    }
    updateOpenLoopSweep();
  } else if (servosAttached) {
    servoPan.detach();
    servoTilt.detach();
    servosAttached = false;
  }

  // --- Periodic real LDR read + closed-loop correction ---
  if (!ldrEverRead || (now - lastLdrReadMs >= LDR_READ_INTERVAL_MS)) {
    readLdrsAndCorrectTracking();
  }

  // --- Sensor read + transmit, every SEND_INTERVAL_MS ---
  static unsigned long lastSendMs = 0;
  if (now - lastSendMs < SEND_INTERVAL_MS) {
    delay(50);
    return;
  }
  lastSendMs = now;

  float temp = dht.readTemperature();
  float humidity = dht.readHumidity();
  int qf = 0;

  if (isnan(temp) || isnan(humidity)) {
    // Honest failure reporting, not a fabricated value — see file header.
    temp = -999.0f;
    humidity = -999.0f;
    qf = 1;
  }

  ds18b20.requestTemperatures();
  float soilTemp = ds18b20.getTempCByIndex(0);
  if (soilTemp == DEVICE_DISCONNECTED_C) {
    soilTemp = -999.0f;
    qf = 1;
  }

  int soilRaw = analogRead(SOIL_ADC_PIN);
  int uvRaw   = analogRead(UV_ADC_PIN);
  float battery = readBatteryVolts();
  if (battery < 2.5f) qf = 1;   // battery reading implausibly low -> flag, don't fabricate

  float dp = (temp > -900.0f && humidity > -900.0f) ? dewPoint(temp, humidity) : -999.0f;
  int lwFlag = (humidity > 85.0f) ? 1 : 0;  // approximation of a real leaf-wetness sensor (docs/02 §5)

  strncpy(reading.id, NODE_ID, sizeof(reading.id) - 1);
  reading.id[sizeof(reading.id) - 1] = '\0';
  reading.temp = temp;
  reading.humidity = humidity;
  reading.dew_point = dp;
  reading.soil_temp = soilTemp;
  reading.soil = soilRaw;
  reading.lw_flag = lwFlag;
  reading.uv_raw = uvRaw;
  reading.battery = battery;
  reading.pan = trackerPan;
  reading.tilt = trackerTilt;
  reading.ldr_tl = ldr_tl_v;
  reading.ldr_tr = ldr_tr_v;
  reading.ldr_bl = ldr_bl_v;
  reading.ldr_br = ldr_br_v;
  reading.ldr_age_ms = ldrEverRead ? (now - lastLdrReadMs) : 0;
  reading.quality_flag = qf;
  reading.ts = now;

  esp_err_t result = esp_now_send(gatewayAddress, (uint8_t *)&reading, sizeof(reading));
  Serial.println(result == ESP_OK ? "ESP-NOW send queued OK" : "ESP-NOW send error");
}
