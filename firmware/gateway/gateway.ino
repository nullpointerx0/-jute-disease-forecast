/*
 * gateway.ino — jute field ESP-NOW gateway node, WiFi + HTTPS bridge variant
 * (master branch; docs/01_ARCHITECTURE.md, docs/02_HARDWARE.md, docs/03_PROTOCOL.md)
 *
 * Receives SensorData packets from sensor.ino over ESP-NOW (this project's
 * radio is ESP-NOW exclusively; see README "Locked decisions" — never label
 * it with the long-range sub-GHz module's name), converts each packet to JSON,
 * and POSTs it over HTTPS
 * (with an API key header) to the `services/bridge/` FastAPI service, which
 * republishes to MQTT. No USB tether is required at the field site — only
 * WiFi with internet access.
 *
 * On the `local` branch, the gateway instead prints sentinel-prefixed JSON
 * over USB serial for `scripts/serial_bridge/serial_bridge.py` to pick up
 * (see that branch's firmware/gateway/gateway.ino) — the two branches'
 * gateway firmware are intentionally different files; do not merge them.
 *
 * ESP-NOW and HTTP cannot use the radio simultaneously, so a received packet
 * is queued (flag + single-slot buffer) and POSTed from loop(). At one
 * packet per 15 minutes this is more than sufficient headroom.
 *
 * Requires `config.h` in this same folder (copy from `config.example.h` and
 * fill in your real WiFi/bridge/API-key values — config.h is git-ignored,
 * never commit it).
 */

#include <esp_now.h>
#include <WiFi.h>
#include <esp_wifi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <time.h>
#include <string.h>

#include "config.h"

// ---- Byte-identical struct with sensor.ino — DO NOT let these drift apart ----
typedef struct SensorData {
  char  id[20];
  float temp;
  float humidity;
  float dew_point;
  float soil_temp;
  int   soil;
  int   lw_flag;
  int   uv_raw;
  float battery;
  int   pan;
  int   tilt;
  int   ldr_tl;
  int   ldr_tr;
  int   ldr_bl;
  int   ldr_br;
  unsigned long ldr_age_ms;
  int   quality_flag;
  unsigned long ts;
} SensorData;

// ---- Receive queue (flag + single-slot buffer) ----
static volatile bool s_pkt_ready = false;
static SensorData    s_pkt_buf;

// ---- ESP-NOW receive callback (called from wifi task — no network I/O here) ----
static void on_recv(const esp_now_recv_info_t *info, const uint8_t *data, int len) {
  if (len != sizeof(SensorData)) {
    Serial.printf("[GW] Unexpected packet size %d (expected %d) — dropped\n",
                  len, (int)sizeof(SensorData));
    return;
  }
  if (s_pkt_ready) {
    Serial.println("[GW] WARN: previous packet not yet posted — overwritten");
  }
  memcpy(&s_pkt_buf, data, sizeof(SensorData));
  Serial.printf("[GW] ESP-NOW RX: node=%s\n", s_pkt_buf.id);
  s_pkt_ready = true;
}

// ---- Build the ingest JSON body from a SensorData packet ----
static String build_json(const SensorData &pkt) {
  JsonDocument doc;
  doc["node_id"] = pkt.id;

  uint32_t ts = pkt.ts;
  if (ts < 1577836800UL) {   // looks like millis()/1000, not a real epoch — use gateway NTP time
    struct timeval tv;
    gettimeofday(&tv, nullptr);
    ts = (uint32_t)tv.tv_sec;
  }
  doc["timestamp"] = ts;
  doc["temp"] = pkt.temp;
  doc["humidity"] = pkt.humidity;
  doc["dew_point"] = pkt.dew_point;
  doc["soil_temp"] = pkt.soil_temp;
  doc["soil"] = pkt.soil;
  doc["lw_flag"] = pkt.lw_flag;
  doc["uv_raw"] = pkt.uv_raw;
  doc["battery"] = pkt.battery;
  doc["pan"] = pkt.pan;
  doc["tilt"] = pkt.tilt;
  doc["ldr_tl"] = pkt.ldr_tl;
  doc["ldr_tr"] = pkt.ldr_tr;
  doc["ldr_bl"] = pkt.ldr_bl;
  doc["ldr_br"] = pkt.ldr_br;
  doc["ldr_age_ms"] = pkt.ldr_age_ms;
  doc["quality_flag"] = pkt.quality_flag;

  String out;
  serializeJson(doc, out);
  return out;
}

// ---- POST to bridge with retry + primary/backup fallover ----
static bool post_to_bridge(const String &body) {
  struct { const char *host; int port; } endpoints[] = {
    { BRIDGE_HOST,     BRIDGE_PORT     },   // primary: Tailscale Funnel
    { BRIDGE_HOST_BCK, BRIDGE_PORT_BCK },   // backup:  direct Tailscale IP
  };

  for (int ep = 0; ep < 2; ep++) {
    for (int attempt = 1; attempt <= POST_MAX_RETRIES; attempt++) {
      WiFiClientSecure client;
      client.setInsecure();   // Funnel serves a valid public cert; kept permissive
                               // here to also allow the direct-IP backup endpoint,
                               // which has no cert of its own. Auth is via X-API-Key.
      client.setTimeout(POST_TIMEOUT_MS / 1000);

      HTTPClient http;
      String url = String("https://") + endpoints[ep].host + ":" + endpoints[ep].port + BRIDGE_PATH;
      http.begin(client, url);
      http.addHeader("Content-Type", "application/json");
      http.addHeader("X-API-Key", BRIDGE_API_KEY);
      http.setTimeout(POST_TIMEOUT_MS);

      Serial.printf("[HTTP] POST %s (ep=%d attempt=%d/%d)\n", url.c_str(), ep, attempt, POST_MAX_RETRIES);

      int code = http.POST(body);
      http.end();

      if (code == 202) {
        Serial.println("[HTTP] 202 Accepted");
        return true;
      }
      Serial.printf("[HTTP] code=%d — retrying\n", code);
      delay(500 * attempt);   // 0.5s, 1s, 1.5s back-off
    }
    Serial.printf("[HTTP] All retries failed for endpoint %d, trying backup\n", ep);
  }
  Serial.println("[HTTP] Both endpoints exhausted — packet dropped");
  return false;
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("\n[GW] Starting jute gateway (WiFi + HTTPS bridge variant)");

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.printf("[WiFi] Connecting to %s ...", WIFI_SSID);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500);
    Serial.print('.');
  }
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("\n[ERROR] WiFi failed — halting");
    while (true) delay(1000);
  }
  Serial.printf("\n[WiFi] Connected: IP=%s  channel=%d\n",
                WiFi.localIP().toString().c_str(), WiFi.channel());

  uint8_t mac[6];
  WiFi.macAddress(mac);
  Serial.printf("[GW] MAC: {0x%02X, 0x%02X, 0x%02X, 0x%02X, 0x%02X, 0x%02X}\n",
                mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
  Serial.println("[GW] ^^^ Copy the MAC above into sensor.ino's gatewayAddress[]");

  configTime(19800, 0, "pool.ntp.org", "time.google.com");   // IST = UTC+5:30
  struct tm t;
  if (getLocalTime(&t, 6000))
    Serial.printf("[NTP] Synced: %02d:%02d:%02d\n", t.tm_hour, t.tm_min, t.tm_sec);
  else
    Serial.println("[NTP] Sync failed — will use sensor timestamp");

  if (esp_now_init() != ESP_OK) {
    Serial.println("[ERROR] esp_now_init failed — halting");
    while (true) delay(1000);
  }
  esp_now_register_recv_cb(on_recv);
  Serial.printf("[GW] ESP-NOW ready on channel %d\n", WiFi.channel());
  Serial.printf("[GW] Bridge: https://%s:%d%s\n", BRIDGE_HOST, BRIDGE_PORT, BRIDGE_PATH);
  Serial.println("[GW] Waiting for ESP-NOW packets...");
}

void loop() {
  if (!s_pkt_ready) {
    static unsigned long last_hb = 0;
    if (millis() - last_hb > 30000) {
      Serial.printf("[GW] Alive | WiFi=%s | heap=%lu\n",
                    WiFi.isConnected() ? "OK" : "DOWN", (unsigned long)ESP.getFreeHeap());
      last_hb = millis();
    }
    if (!WiFi.isConnected()) {
      Serial.println("[WiFi] Reconnecting...");
      WiFi.reconnect();
      delay(5000);
    }
    delay(50);
    return;
  }

  SensorData pkt;
  memcpy(&pkt, &s_pkt_buf, sizeof(SensorData));
  s_pkt_ready = false;

  String body = build_json(pkt);
  Serial.printf("[GW] JSON: %s\n", body.c_str());

  post_to_bridge(body);
}
