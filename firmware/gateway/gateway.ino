/*
 * gateway.ino — jute field ESP-NOW gateway node (docs/02_HARDWARE.md, docs/03_PROTOCOL.md)
 *
 * Receives SensorData packets from sensor.ino over ESP-NOW (this project's
 * radio is ESP-NOW exclusively; see README "Locked decisions") and prints
 * them as a sentinel-prefixed JSON line over USB serial for the host
 * `scripts/serial_bridge/serial_bridge.py` to pick up:
 *
 *   #DATA#{"node_id":"JUTE_NODE_1","temp":31.4,"humidity":88.2,"pressure":1004.1,
 *   "dew_point":29.1,"soil_temp":30.2,"soil":2450,"lw_flag":1,"battery":3.97,"ts":123456}
 *
 * On first boot, print this gateway's own MAC (Serial) and paste it into
 * sensor.ino's `gatewayAddress[]`.
 */

#include <esp_now.h>
#include <WiFi.h>

#define ESP_NOW_CHANNEL 1  // must match sensor.ino exactly

// ---- Byte-identical struct with sensor.ino — DO NOT let these drift apart ----
typedef struct SensorData {
  char  id[20];
  float temp;
  float humidity;
  float pressure;
  float dew_point;
  float soil_temp;
  int   soil;
  int   lw_flag;
  float battery;
  unsigned long ts;
} SensorData;

SensorData incoming;

void onDataRecv(const esp_now_recv_info_t *info, const uint8_t *data, int len) {
  if (len != sizeof(SensorData)) {
    Serial.print("Ignoring packet with unexpected size: ");
    Serial.println(len);
    return;
  }
  memcpy(&incoming, data, sizeof(incoming));

  // Manually formatted JSON (no extra library dependency) — key names and
  // order match docs/03_PROTOCOL.md exactly; keep them stable.
  char line[320];
  snprintf(line, sizeof(line),
    "#DATA#{\"node_id\":\"%s\",\"temp\":%.2f,\"humidity\":%.2f,\"pressure\":%.2f,"
    "\"dew_point\":%.2f,\"soil_temp\":%.2f,\"soil\":%d,\"lw_flag\":%d,"
    "\"battery\":%.2f,\"ts\":%lu}",
    incoming.id, incoming.temp, incoming.humidity, incoming.pressure,
    incoming.dew_point, incoming.soil_temp, incoming.soil, incoming.lw_flag,
    incoming.battery, incoming.ts);

  Serial.println(line);
}

void setup() {
  Serial.begin(115200);
  delay(200);

  WiFi.mode(WIFI_STA);
  WiFi.channel(ESP_NOW_CHANNEL);

  Serial.print("Gateway MAC address (paste into sensor.ino gatewayAddress[]): ");
  Serial.println(WiFi.macAddress());

  if (esp_now_init() != ESP_OK) {
    Serial.println("ESP-NOW init failed");
    return;
  }
  esp_now_register_recv_cb(onDataRecv);
}

void loop() {
  // Nothing to do here — onDataRecv fires asynchronously on each ESP-NOW packet.
  delay(1000);
}
