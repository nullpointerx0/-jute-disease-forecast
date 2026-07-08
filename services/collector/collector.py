"""
collector — MQTT -> SQLite ingest service (docs/01_ARCHITECTURE.md).

Owns schema creation/migration (via common.db.init_db, called by every
service, but the collector is the one that actually receives + stores
readings). Subscribes to jute/sensors/# and accepts BOTH old and new MQTT key
names so a firmware/bridge upgrade never causes data loss
(docs/04_DATA_MODEL.md): temp/temperature, soil/soil_moisture,
lw_flag/high_humidity_flag, plus the new soil_temp field.

Soil-moisture calibration (raw ADC -> 0-100%) happens HERE, in exactly one
place, per docs/04_DATA_MODEL.md "Notes for the builder" — the serial_bridge
does not duplicate this conversion.
"""

import json
import logging
import os
import sys
import time

import paho.mqtt.client as mqtt

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common.calibration import raw_adc_to_pct       # noqa: E402
from common.db import connection, init_db           # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s collector %(levelname)s %(message)s")
log = logging.getLogger("collector")

MQTT_BROKER = os.environ.get("MQTT_BROKER", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
MQTT_TOPIC = os.environ.get("MQTT_TOPIC", "jute/sensors/#")
SOIL_DRY_ADC = float(os.environ.get("SOIL_DRY_ADC", 3200))
SOIL_WET_ADC = float(os.environ.get("SOIL_WET_ADC", 1400))


def _first(payload: dict, *keys):
    for k in keys:
        if k in payload and payload[k] is not None:
            return payload[k]
    return None


def normalize_reading(node_id: str, payload: dict) -> dict:
    """Map an incoming MQTT JSON payload (any firmware/bridge generation) onto
    the sensor_readings column set. Missing fields become NULL rather than
    guessed values."""
    temperature = _first(payload, "temperature", "temp")
    humidity = _first(payload, "humidity")
    pressure = _first(payload, "pressure")
    dew_point = _first(payload, "dew_point")
    soil_temp = _first(payload, "soil_temp")  # new field; NULL for pre-upgrade firmware
    soil_raw = _first(payload, "soil_moisture", "soil")
    soil_pct = _first(payload, "soil_moisture_pct")
    lw_flag = _first(payload, "lw_flag", "high_humidity_flag")
    leaf_wetness_hours = _first(payload, "leaf_wetness_hours")
    pressure_drop_rate = _first(payload, "pressure_drop_rate")
    battery = _first(payload, "battery")
    ts = _first(payload, "timestamp", "ts")

    if soil_pct is None and soil_raw is not None:
        soil_pct = raw_adc_to_pct(soil_raw, SOIL_DRY_ADC, SOIL_WET_ADC)

    if ts is None:
        ts = int(time.time())
    else:
        # firmware ts is millis()-since-boot in some payloads, not epoch; if it
        # looks too small to be an epoch second, use wall-clock receipt time.
        ts = int(ts)
        if ts < 1_000_000_000:
            ts = int(time.time())

    return {
        "node_id": node_id,
        "temperature": temperature,
        "humidity": humidity,
        "pressure": pressure,
        "dew_point": dew_point,
        "soil_temp": soil_temp,
        "soil_moisture": soil_raw,
        "soil_moisture_pct": soil_pct,
        "lw_flag": int(lw_flag) if lw_flag is not None else 0,
        "leaf_wetness_hours": leaf_wetness_hours if leaf_wetness_hours is not None else 0.0,
        "pressure_drop_rate": pressure_drop_rate,
        "battery": battery,
        "quality_flag": 0,
        "timestamp": ts,
    }


def insert_reading(row: dict):
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO sensor_readings
                (node_id, temperature, humidity, pressure, dew_point, soil_temp,
                 soil_moisture, soil_moisture_pct, lw_flag, leaf_wetness_hours,
                 pressure_drop_rate, battery, quality_flag, timestamp)
            VALUES (:node_id, :temperature, :humidity, :pressure, :dew_point, :soil_temp,
                    :soil_moisture, :soil_moisture_pct, :lw_flag, :leaf_wetness_hours,
                    :pressure_drop_rate, :battery, :quality_flag, :timestamp)
            """,
            row,
        )


def on_connect(client, userdata, flags, rc, properties=None):
    if rc == 0:
        log.info("connected to MQTT broker %s:%s, subscribing to %s", MQTT_BROKER, MQTT_PORT, MQTT_TOPIC)
        client.subscribe(MQTT_TOPIC)
    else:
        log.error("MQTT connect failed rc=%s", rc)


def on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        log.warning("dropping unparseable message on %s: %s", msg.topic, e)
        return

    node_id = payload.get("node_id") or payload.get("id") or msg.topic.rsplit("/", 1)[-1]
    row = normalize_reading(node_id, payload)
    try:
        insert_reading(row)
        log.info("stored reading node=%s t=%s h=%s soil_temp=%s soil_pct=%s",
                  node_id, row["temperature"], row["humidity"], row["soil_temp"], row["soil_moisture_pct"])
    except Exception:
        log.exception("failed to insert reading")


def main():
    init_db()
    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = on_connect
    client.on_message = on_message

    while True:
        try:
            client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
            break
        except Exception as e:
            log.warning("MQTT broker not reachable yet (%s); retrying in 3s", e)
            time.sleep(3)

    client.loop_forever()


if __name__ == "__main__":
    main()
