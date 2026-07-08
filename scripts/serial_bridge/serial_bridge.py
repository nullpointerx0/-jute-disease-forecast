"""
serial_bridge.py — host bridge: gateway USB serial -> enrich -> MQTT publish
(docs/01_ARCHITECTURE.md, docs/03_PROTOCOL.md §3).

Runs directly on the host (NOT in a container — it needs the physical serial
device the ESP32 gateway is plugged into), publishing to the containerised
Mosquitto broker.

Adds the temporal-context fields the MCU can't cheaply maintain:
  - leaf_wetness_hours: rolling count, over the last 12h of readings, of
    hours where lw_flag == 1.
  - pressure_drop_rate: pressure_now - pressure_3h_ago (hPa).

Deliberately does NOT compute soil_moisture_pct here — that calibration
conversion lives in exactly one place, the collector (see
docs/04_DATA_MODEL.md "Notes for the builder" and
services/common/calibration.py), so raw ADC values are passed through as-is.

Usage:
    python serial_bridge.py [--port /dev/ttyUSB0] [--baud 115200]
                            [--mqtt-host localhost] [--mqtt-port 1883]
"""

import argparse
import json
import logging
import time
from collections import deque

import paho.mqtt.client as mqtt
import serial

logging.basicConfig(level=logging.INFO, format="%(asctime)s serial_bridge %(levelname)s %(message)s")
log = logging.getLogger("serial_bridge")

SENTINEL = "#DATA#"
READINGS_PER_HOUR = 4          # 15-min cadence (docs/03_PROTOCOL.md)
LOOKBACK_READINGS_12H = 12 * READINGS_PER_HOUR
LOOKBACK_READINGS_3H = 3 * READINGS_PER_HOUR


class EnrichmentState:
    """Small in-memory ring buffer per node (docs/03_PROTOCOL.md §3)."""

    def __init__(self):
        self.by_node = {}

    def _hist(self, node_id):
        return self.by_node.setdefault(node_id, deque(maxlen=LOOKBACK_READINGS_12H))

    def enrich(self, node_id, payload: dict) -> dict:
        hist = self._hist(node_id)

        lw_flag = int(payload.get("lw_flag", 0))
        hist.append({"lw_flag": lw_flag, "pressure": payload.get("pressure")})

        # Each buffered reading is one 15-min sample; count of lw_flag==1
        # samples / READINGS_PER_HOUR converts sample-count to hours.
        leaf_wetness_hours = sum(1 for h in hist if h["lw_flag"] == 1) / READINGS_PER_HOUR

        pressure_drop_rate = None
        if len(hist) > LOOKBACK_READINGS_3H:
            past = hist[-(LOOKBACK_READINGS_3H + 1)]["pressure"]
            now_p = payload.get("pressure")
            if past is not None and now_p is not None:
                pressure_drop_rate = now_p - past

        enriched = dict(payload)
        enriched["leaf_wetness_hours"] = leaf_wetness_hours
        enriched["pressure_drop_rate"] = pressure_drop_rate
        return enriched


def parse_line(line: str):
    if not line.startswith(SENTINEL):
        return None
    raw = line[len(SENTINEL):].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        log.warning("dropping malformed JSON after sentinel: %r", raw)
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--mqtt-host", default="localhost")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--topic-prefix", default="jute/sensors")
    args = ap.parse_args()

    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
    client.connect(args.mqtt_host, args.mqtt_port, keepalive=60)
    client.loop_start()

    state = EnrichmentState()

    log.info("opening serial port %s @ %d baud", args.port, args.baud)
    with serial.Serial(args.port, args.baud, timeout=2) as ser:
        log.info("listening for '%s' lines; publishing to %s/<node_id>", SENTINEL, args.topic_prefix)
        while True:
            try:
                raw_line = ser.readline().decode("utf-8", errors="ignore").strip()
            except serial.SerialException:
                log.exception("serial read error; retrying in 2s")
                time.sleep(2)
                continue

            if not raw_line:
                continue

            payload = parse_line(raw_line)
            if payload is None:
                continue

            node_id = payload.get("node_id", "UNKNOWN_NODE")
            enriched = state.enrich(node_id, payload)

            topic = f"{args.topic_prefix}/{node_id}"
            client.publish(topic, json.dumps(enriched))
            log.info("published %s: temp=%s humidity=%s soil_temp=%s lw_hours=%.2f",
                      topic, enriched.get("temp"), enriched.get("humidity"),
                      enriched.get("soil_temp"), enriched["leaf_wetness_hours"])


if __name__ == "__main__":
    main()
