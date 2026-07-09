# STATUS.md — live handoff snapshot (read CONTEXT.md first for background)

Last updated: docs pass complete on `master`. All LoRa violations cleared. Docs pass
steps 1–8 from the previous version of this file are **DONE**. Ready to commit.

## Current git state (verify with `git branch` / `git status --short` before doing anything)

- Repo: `C:\My_projects_1\Sem_4\IOT_v2`
- Checked out branch at last check: **`master`**
- All hardware-generation-2 changes are uncommitted working-tree changes (two-commit
  strategy below must still be executed).

## What's done (this hardware-generation change, master branch)

### Backend + firmware (all uncommitted)
- `firmware/sensor/sensor.ino` fully rewritten: DHT22, DS18B20 (GPIO18), capacitive soil
  (GPIO33), GUVA-S12SD UV (GPIO32, raw ADC), battery (GPIO35), pan/tilt servos (GPIO16/17)
  with open-loop sweep + real closed-loop LDR correction (GPIO34/27/25/26, WiFi-stop/restart
  strategy). No pressure/BME280. No literal "LoRa" anywhere. No synthetic-fallback for failed
  reads — uses `-999.0` sentinel + `quality_flag=1`.
- `firmware/gateway/gateway.ino` (master): WiFi + HTTPS + bridge variant.
- `firmware/gateway/config.example.h`: new, placeholder WiFi/bridge/API-key template.
- `services/bridge/{app.py,Dockerfile,requirements.txt}`: new FastAPI ingest microservice.
- `docker-compose.yml`: added `bridge` service (127.0.0.1:8443).
- `.env.example`: added UV calibration vars, `SMARTAGRI_API_KEY`, noted serial_bridge
  is secondary on this branch.
- `.gitignore`: added `firmware/gateway/config.h`.
- All backend Python services updated for new sensor set (db, calibration, collector,
  seed_weather, forecast_model, forecaster, crop_profiles, demo_feedback, risk_engine,
  both dashboards, validate.py).

### Docs pass (all complete on master)
- `docs/01_ARCHITECTURE.md`: WiFi+bridge data-flow diagram, hardware line, deployment.
- `docs/02_HARDWARE.md`: fully rewritten (BOM, wiring, calibration, solar tracking §5,
  ADC2 constraint §6 mapping table).
- `docs/03_PROTOCOL.md`: fully rewritten (new struct, both branches' ingest paths, MQTT).
- `docs/04_DATA_MODEL.md`: schema section updated with new columns + sentinel-to-NULL note.
  Retention/Notes sections checked — no stale pressure references remain.
- `docs/05_DISEASE_MODELS.md`: pressure-drop nudge writeup already removed; no LoRa.
- `docs/06_FORECASTING_AND_ML.md`: FEATURE_COLUMNS/TARGET_COLUMNS updated (pressure out,
  UV excluded with rationale). Clean.
- `docs/07_VALIDATION.md`: surface_pressure fetch removed from seed URL example; LoRa
  mention rephrased. Clean.
- `docs/08_BUILD_PLAN.md`: file tree updated to include `services/bridge/` and new firmware
  files; 2 LoRa violations fixed; `SMARTAGRI_API_KEY` added to env block.
- `docs/00_PRD.md`: DHT22 in disease table (was BME280); pressure forecast requirement
  updated; LoRa violation fixed.
- `AI_BUILD_PROMPT.md`: already clean (no LoRa; hardware bullet already correct).
- `README.md`: hardware bullet updated (BME280→DHT22+UV+servos); LoRa violation fixed;
  run description updated to mention bridge service; hardware sections updated for both
  branches.
- `SETUP.md`: hardware list updated; new §5 "Bridge service setup" (API-key generation,
  config.h copy, tailscale funnel); firmware section updated; section numbers corrected.
- `CONTRIBUTING.md`: hardware bullet updated (BME280→DHT22 generation); LoRa violation
  fixed.
- `CHANGELOG.md`: already clean (no LoRa). Existing "Hardware generation 2" entry covers
  the change summary.
- `TROUBLESHOOTING.md`: new "Bridge / API-key / Tailscale Funnel issues" section added.

### Grep-check result
- `grep -rni "lora"` across all tracked file types finds **zero hits** except in
  `STATUS.md` and `CONTEXT.md`, which are excluded from the Makefile's grep-check target.
- No `* 1.1` / `* 0.9` cosmetic confidence multipliers found in any `.py` file.

## What's NOT done yet — next steps in order

1. **Commit strategy — do this as two separate commits:**

   **Commit A (branch-agnostic — will be cherry-picked onto `local`):**
   ```
   git add firmware/sensor/sensor.ino
   git add services/common/ services/collector/ services/seed_weather/
   git add services/forecaster/ services/risk_engine/ services/dashboard/
   git add validation/validate.py
   git add docs/02_HARDWARE.md docs/03_PROTOCOL.md docs/04_DATA_MODEL.md
   git add docs/05_DISEASE_MODELS.md docs/06_FORECASTING_AND_ML.md
   git add docs/07_VALIDATION.md
   git add CONTEXT.md STATUS.md
   git commit -m "Hardware generation: DHT22 + UV + solar tracking (branch-agnostic sensor/backend/science changes)"
   ```

   **Commit B (master-only):**
   ```
   git add firmware/gateway/gateway.ino firmware/gateway/config.example.h
   git add services/bridge/
   git add docker-compose.yml .env.example .gitignore
   git add docs/01_ARCHITECTURE.md docs/00_PRD.md docs/08_BUILD_PLAN.md
   git add AI_BUILD_PROMPT.md README.md SETUP.md CONTRIBUTING.md CHANGELOG.md TROUBLESHOOTING.md
   git commit -m "master: WiFi+HTTPS ingest bridge + docs pass (hardware gen 2 master-specific)"
   ```

2. **Switch to `local` branch:**
   - `git checkout local`
   - `git cherry-pick <commit-A-hash>`
   - Rewrite `firmware/gateway/gateway.ino` for local (USB serial variant, `#DATA#`
     sentinel style, 18-field struct: id, temp, humidity, dew_point, soil_temp, soil,
     lw_flag, uv_raw, battery, pan, tilt, ldr_tl, ldr_tr, ldr_bl, ldr_br, ldr_age_ms,
     quality_flag, ts).
   - **Task #29**: update `scripts/serial_bridge/serial_bridge.py` — remove
     `pressure_drop_rate` enrichment; keep `leaf_wetness_hours`; passthrough new fields
     (uv_raw, battery, pan, tilt, ldr_tl/tr/bl/br, ldr_age_ms, quality_flag).
   - Write `docs/01_ARCHITECTURE.md` for local (USB-serial data-flow, no bridge).
   - Update `SETUP.md`, `README.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `TROUBLESHOOTING.md`
     on local for the new sensor list (no bridge/Funnel content).
   - Re-run grep-check on local.
   - Commit on local.

3. **Final verification before field deployment:**
   - `python -m py_compile` all touched `.py` files (compile check).
   - Re-read both `.ino` files for obvious syntax issues.
   - **Flag to user:** LDR WiFi-stop/restart correction strategy and LDR wiring polarity
     are NOT hardware-verified — real-hardware verification required before field deployment.
     Use `LDR_POLARITY_INVERTED` flag in firmware if LDR readings are inverted.

4. **Report to user:**
   - Both branches' final state summary.
   - Explicitly call out the two un-verified items above.

## Task-tracker cross-reference

Steps 1-8 of the previous STATUS.md (docs pass) are complete. The commit and local-branch
work above correspond to tasks #33/#34 in the original tracker.
