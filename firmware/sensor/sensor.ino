/*
 * sensor.ino — jute field sensor node (docs/02_HARDWARE.md, docs/03_PROTOCOL.md)
 *
 * Hardware (fixed, do not substitute — see README "Locked decisions"):
 *   - ESP32 dev board
 *   - BME280 (I2C, addr 0x76 default; some breakouts are 0x77 — see BME280_ADDR below)
 *   - Capacitive soil-moisture sensor -> ADC on GPIO 33 (raw 0..4095, calibrated
 *     host-side in services/common/calibration.py — this firmware sends RAW ADC only)
 *   - DS18B20 waterproof soil-temperature probe -> 1-Wire on GPIO 32
 *       *** WIRING: a 4.7 kOhm pull-up resistor from DATA to 3.3V is MANDATORY.
 *       *** Without it the 1-Wire bus floats and reads garbage / the DS18B20's
 *       *** 85 degC power-on default. Insert probe at ~5-10 cm root-zone depth.
 *   - Battery voltage divider -> ADC on GPIO 35
 *
 * Radio: ESP-NOW (Espressif 2.4 GHz peer-to-peer) exclusively — this is a
 * different radio family from long-range sub-GHz modules (e.g. RFM95/SX127x),
 * which are explicitly out of scope for this build (README "Locked decisions").
 * Realistic ESP-NOW range is tens of metres to ~200 m line-of-sight.
 *
 * Transmits one SensorData struct to the gateway node every 15 minutes.
 */

#include <esp_now.h>
#include <WiFi.h>
#include <Wire.h>
#include <Adafruit_Sensor.h>
#include <Adafruit_BME280.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <math.h>

// ---- Config ----
#define NODE_ID           "JUTE_NODE_1"
#define BME280_ADDR       0x76          // some breakouts are 0x77 — check yours
#define SOIL_ADC_PIN      33
#define DS18B20_PIN       32            // 1-Wire data; needs 4.7k pull-up to 3.3V (see header comment)
#define BATTERY_ADC_PIN   35
#define ESP_NOW_CHANNEL   1             // must match gateway.ino exactly
#define SEND_INTERVAL_MS  900000UL      // 15 min (docs/03_PROTOCOL.md)

// Gateway node's MAC address — replace with your actual gateway's MAC
// (print it from gateway.ino's WiFi.macAddress() on first boot).
uint8_t gatewayAddress[] = {0xAA, 0xBB, 0xCC, 0x11, 0x22, 0x33};

// ---- Byte-identical struct with gateway.ino — DO NOT let these drift apart ----
typedef struct SensorData {
  char  id[20];
  float temp;
  float humidity;
  float pressure;
  float dew_point;
  float soil_temp;      // NEW: DS18B20 root-zone temperature, degC
  int   soil;            // raw capacitive soil-moisture ADC, 0..4095
  int   lw_flag;          // leaf-wetness flag: humidity > 85% ? 1 : 0
  float battery;
  unsigned long ts;       // millis() since boot
} SensorData;

SensorData reading;

Adafruit_BME280 bme;
OneWire oneWire(DS18B20_PIN);
DallasTemperature ds18b20(&oneWire);

esp_now_peer_info_t peerInfo;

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
  // 12-bit ADC (0..4095) -> 0..4.2V; adjust divider ratio to your hardware.
  return (raw / 4095.0f) * 4.2f;
}

void setup() {
  Serial.begin(115200);
  delay(200);

  Wire.begin();
  if (!bme.begin(BME280_ADDR)) {
    Serial.println("BME280 not found — check wiring/address (0x76 vs 0x77)");
  }
  ds18b20.begin();

  WiFi.mode(WIFI_STA);
  WiFi.channel(ESP_NOW_CHANNEL);

  if (esp_now_init() != ESP_OK) {
    Serial.println("ESP-NOW init failed");
    return;
  }
  esp_now_register_send_cb(onDataSent);

  memcpy(peerInfo.peer_addr, gatewayAddress, 6);
  peerInfo.channel = ESP_NOW_CHANNEL;
  peerInfo.encrypt = false;
  if (esp_now_add_peer(&peerInfo) != ESP_OK) {
    Serial.println("Failed to add ESP-NOW peer (gateway)");
  }
}

void loop() {
  float temp = bme.readTemperature();
  float humidity = bme.readHumidity();
  float pressure = bme.readPressure() / 100.0f;  // Pa -> hPa

  ds18b20.requestTemperatures();
  float soilTemp = ds18b20.getTempCByIndex(0);

  int soilRaw = analogRead(SOIL_ADC_PIN);
  float battery = readBatteryVolts();
  float dp = dewPoint(temp, humidity);
  int lwFlag = (humidity > 85.0f) ? 1 : 0;  // approximation of a real leaf-wetness sensor (docs/02 §5)

  strncpy(reading.id, NODE_ID, sizeof(reading.id) - 1);
  reading.id[sizeof(reading.id) - 1] = '\0';
  reading.temp = temp;
  reading.humidity = humidity;
  reading.pressure = pressure;
  reading.dew_point = dp;
  reading.soil_temp = soilTemp;
  reading.soil = soilRaw;
  reading.lw_flag = lwFlag;
  reading.battery = battery;
  reading.ts = millis();

  esp_err_t result = esp_now_send(gatewayAddress, (uint8_t *)&reading, sizeof(reading));
  Serial.println(result == ESP_OK ? "ESP-NOW send queued OK" : "ESP-NOW send error");

  delay(SEND_INTERVAL_MS);
}
