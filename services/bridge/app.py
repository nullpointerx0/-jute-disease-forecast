#!/usr/bin/env python3
"""
services/bridge/app.py — HTTP ingest bridge (master branch only)

Receives HTTPS POST from the WiFi-connected ESP32 gateway (see
firmware/gateway/gateway.ino on this branch), validates X-API-Key, and
republishes the payload as MQTT to `jute/sensors/<node_id>` — the exact same
topic `services/collector/collector.py` already subscribes to
(`jute/sensors/#`), so the collector does not need to know or care whether a
reading arrived via this bridge or via the `local` branch's
scripts/serial_bridge/serial_bridge.py. Both are network-transport-specific
front doors onto the same MQTT contract.

Port: 8443 (bound to 0.0.0.0 inside the container; host binds 127.0.0.1:8443
via docker-compose.yml). Exposed to the public internet ONLY via Tailscale
Funnel (`tailscale funnel --bg 8443`) so the field-deployed gateway — which
cannot join your tailnet itself — can reach it; this is different from
`tailscale serve`, which is tailnet-only and already used for the dashboards.
The API key is the only thing standing between this endpoint and the public
internet — do not deploy without a real, random SMARTAGRI_API_KEY.

Ingest payload (from gateway.ino's build_json(), docs/03_PROTOCOL.md):
{
    "node_id": "JUTE_NODE_1",
    "timestamp": 1720000000,            # optional; server fills in if absent
    "temp": 31.4, "humidity": 88.2, "dew_point": 29.1, "soil_temp": 30.2,
    "soil": 2450, "lw_flag": 1, "uv_raw": 1840, "battery": 3.97,
    "pan": 92, "tilt": 47, "ldr_tl": 2100, "ldr_tr": 1950, "ldr_bl": 2200,
    "ldr_br": 2080, "ldr_age_ms": 41000, "quality_flag": 0
}

No barometric pressure field — this build uses a DHT22, not a BME280 (see
docs/02_HARDWARE.md). No LDR/pan/tilt fields feed disease scoring; they're
solar-tracking telemetry only, same as `battery`.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Optional

import paho.mqtt.client as mqtt
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

API_KEY     = os.environ["SMARTAGRI_API_KEY"]          # required — fail loud on missing
MQTT_BROKER = os.getenv("MQTT_BROKER", "mosquitto")
MQTT_PORT   = int(os.getenv("MQTT_PORT", "1883"))
TOPIC_PREFIX = os.getenv("MQTT_PUBLISH_TOPIC_PREFIX", "jute/sensors")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [bridge] %(levelname)s %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# MQTT client (background thread, auto-reconnect with backoff)
# ---------------------------------------------------------------------------

_mqtt_connected = False
_mqtt_lock = threading.Lock()


def _on_connect(client, userdata, flags, rc, properties=None):
    global _mqtt_connected
    with _mqtt_lock:
        _mqtt_connected = rc == 0
    if rc == 0:
        log.info("MQTT connected to %s:%s", MQTT_BROKER, MQTT_PORT)
    else:
        log.warning("MQTT connection failed rc=%s", rc)


def _on_disconnect(client, userdata, rc, properties=None):
    global _mqtt_connected
    with _mqtt_lock:
        _mqtt_connected = False
    if rc != 0:
        log.warning("MQTT unexpected disconnect rc=%s", rc)


_mqtt = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
_mqtt.on_connect = _on_connect
_mqtt.on_disconnect = _on_disconnect


def _mqtt_connect_loop():
    """Background thread: keep trying to connect/reconnect with backoff."""
    delay = 2
    while True:
        try:
            log.info("MQTT connecting to %s:%s ...", MQTT_BROKER, MQTT_PORT)
            _mqtt.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
            _mqtt.loop_start()
            return
        except Exception as exc:
            log.warning("MQTT connect failed: %s - retry in %ss", exc, delay)
            time.sleep(delay)
            delay = min(delay * 2, 60)


threading.Thread(target=_mqtt_connect_loop, daemon=True).start()

# ---------------------------------------------------------------------------
# Pydantic model — mirrors gateway.ino's build_json() field-for-field
# ---------------------------------------------------------------------------


class IngestPayload(BaseModel):
    node_id: str
    timestamp: Optional[int] = None
    temp: float
    humidity: float
    dew_point: Optional[float] = None
    soil_temp: Optional[float] = None
    soil: Optional[int] = None
    lw_flag: Optional[int] = None
    uv_raw: Optional[int] = None
    battery: Optional[float] = None
    pan: Optional[int] = None
    tilt: Optional[int] = None
    ldr_tl: Optional[int] = None
    ldr_tr: Optional[int] = None
    ldr_bl: Optional[int] = None
    ldr_br: Optional[int] = None
    ldr_age_ms: Optional[int] = None
    quality_flag: int = 0

    class Config:
        extra = "forbid"    # reject unknown fields — force firmware to send clean payloads


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI(title="Jute IoT Ingest Bridge", version="1.0.0", docs_url=None, redoc_url=None)


def _check_api_key(x_api_key: Optional[str]) -> None:
    """Raise 401 if key is missing or wrong. Constant-time comparison."""
    if x_api_key is None or not hmac.compare_digest(x_api_key, API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


@app.get("/health")
def health():
    with _mqtt_lock:
        connected = _mqtt_connected
    return {
        "status": "ok",
        "mqtt_connected": connected,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/ingest", status_code=202)
def ingest(payload: IngestPayload, x_api_key: Optional[str] = Header(default=None)):
    _check_api_key(x_api_key)

    with _mqtt_lock:
        connected = _mqtt_connected
    if not connected:
        raise HTTPException(status_code=503, detail="MQTT broker not reachable")

    ts = payload.timestamp or int(time.time())
    topic = f"{TOPIC_PREFIX}/{payload.node_id}"

    message = payload.model_dump()
    message["timestamp"] = ts

    result = _mqtt.publish(topic, json.dumps(message), qos=1)
    if result.rc != mqtt.MQTT_ERR_SUCCESS:
        log.error("MQTT publish failed rc=%s node=%s", result.rc, payload.node_id)
        raise HTTPException(status_code=500, detail="MQTT publish failed")

    log.info("ingested node=%s topic=%s", payload.node_id, topic)
    return {"status": "accepted", "topic": topic}
