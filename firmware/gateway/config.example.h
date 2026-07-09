/*
 * config.example.h — Gateway Node compile-time configuration TEMPLATE
 * (master branch: WiFi + HTTPS bridge variant)
 *
 * Copy this file to `config.h` in the same folder and fill in your real
 * values there. `config.h` is git-ignored (see .gitignore) — never commit it,
 * never paste its contents into a commit message, issue, or chat. This
 * mirrors how `stellar.md` and `.env` are treated elsewhere in this repo.
 *
 * On the `local` branch, none of this is needed — that branch's gateway.ino
 * has no WiFi/secrets at all (USB serial only).
 */
#pragma once

// ── WiFi (gateway needs internet access at the field site for HTTPS POST) ────
#define WIFI_SSID  "YOUR_WIFI_SSID"
#define WIFI_PASS  "YOUR_WIFI_PASSWORD"

// ── Bridge service (services/bridge/, see docs/01_ARCHITECTURE.md) ───────────
// Primary: your stellar host's Tailscale Funnel hostname (reachable from
// anywhere on the internet — Funnel is different from `tailscale serve`,
// which is tailnet-only and used for the dashboards).
#define BRIDGE_HOST     "YOUR-STELLAR-HOST.YOUR-TAILNET.ts.net"
#define BRIDGE_PORT     8443
#define BRIDGE_PATH     "/ingest"
// Backup: direct Tailscale IP (reachable only from devices on your tailnet;
// use this if the gateway itself is ever joined to the tailnet, otherwise
// leave it equal to the primary so the retry loop just tries twice).
#define BRIDGE_HOST_BCK "YOUR-STELLAR-HOST.YOUR-TAILNET.ts.net"
#define BRIDGE_PORT_BCK 8443

// API key — must match SMARTAGRI_API_KEY in the bridge service's .env on
// stellar. Generate a real random value (e.g. `openssl rand -base64 32`);
// do not ship the placeholder below.
#define BRIDGE_API_KEY  "CHANGE_ME_GENERATE_A_REAL_RANDOM_KEY"

// ── Timing ────────────────────────────────────────────────────────────────────
#define ESPNOW_CHANNEL   1         // must match sensor node
#define POST_TIMEOUT_MS  8000      // HTTPS POST timeout
#define POST_MAX_RETRIES 3         // attempts before giving up on this packet
