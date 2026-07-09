# Contributing

This project has a handful of rules that are stricter than typical "clean code"
guidance, because they exist to keep the science honest, not just the code tidy. Please
read this before sending changes.

## Non-negotiables (do not change without asking)

These were set at project inception and should not be casually altered:

- **Crop is jute, anchored to Barrackpore, West Bengal (22.76, 88.37).** Other crops are
  explicit stubs in `services/risk_engine/crop_profiles.py` (see below for how to add
  one properly) — don't repurpose the jute thresholds for another crop by editing
  numbers in place.
- **Hardware is fixed:** ESP32 (×2, sensor + gateway) + DHT22 (air temp/humidity) + capacitive soil
  moisture + DS18B20 (soil temp) + GUVA-S12SD UV sensor (log-only) + battery + pan/tilt solar-tracking
  servos + 4-LDR quadrant. Radio is **ESP-NOW** — never label it with the long-range sub-GHz radio
  module's name, including in negated form (the repo-wide `make grep-check` catches the bare substring).
  `make grep-check` enforces the absence of that term.
- **Real historical weather only**, via the Open-Meteo Archive API
  (`services/seed_weather/seed_weather.py`). No synthetic/sine-wave/randomly-generated
  environmental data anywhere in the pipeline.
- **Two diseases, opposite moisture regimes, cited thresholds:** stem rot (hot + dry
  soil) and anthracnose (warm + wet foliage). Any threshold change in
  `crop_profiles.py` needs a citation (author, year) in the same place the existing ones
  live.
- **Honesty rules around uncertainty and accuracy:**
  - MC-Dropout confidence bands must come from a real stochastic forward-pass ensemble
    (`services/common/forecast_model.py`'s `mc_dropout_predict()`), never a cosmetic
    `×1.1`/`×0.9` multiplier or similar fudge. If you can't compute a genuine band for
    some variable, omit the band — don't fake one.
  - Don't add any accuracy/precision claim to docs or dashboards that isn't backed by
    `docs/07_VALIDATION.md`. If you improve the model and want to make a stronger claim,
    update that validation doc with real numbers first.
  - The ML feedback demo (`services/risk_engine/demo_feedback.py`) bootstraps GBM
    training labels from historical data's own follow-through, since there's no real
    farmer feedback yet. This must stay clearly documented as
    historical/proxy-derived — don't let it get described as real field validation
    anywhere.
- **Secrets:** `stellar.md` and `.env` are git-ignored — never commit or echo their
  contents, including in error messages, logs, or example output pasted into a PR/commit
  message.

If a change would touch any of the above, open with a question rather than assuming —
that's the standing instruction for this repo.

## Adding a new crop

`crop_profiles.py` is designed for this. To add one properly:

1. Add a new entry to `CROP_PROFILES` with real, cited disease thresholds for that
   crop's relevant diseases — don't invent numbers. If you can't find a citable
   threshold, leave it a stub (as `tomato`/`rice` currently are) rather than guessing.
2. Implement scoring functions analogous to `score_stem_rot()`/`score_anthracnose()` for
   that crop's actual disease biology — don't just reuse jute's moisture-regime logic
   with different numbers if the underlying mechanism differs.
3. Update `docs/05_DISEASE_MODELS.md`-equivalent documentation for the new crop's
   biology and citations.
4. Run `make validate` against real seeded data for that crop's region before claiming
   it works.

## Code conventions

- Soil moisture calibration lives in exactly one module,
  `services/common/calibration.py` — don't duplicate ADC-to-percent conversion logic
  elsewhere.
- SQLite schema changes go through `services/common/db.py`'s idempotent
  `CREATE TABLE IF NOT EXISTS` + guarded `ALTER TABLE` pattern, so existing deployments
  upgrade in place without manual migration steps.
- Reuse existing service code rather than reimplementing it — e.g.
  `validation/validate.py` imports directly from `services/risk_engine` instead of
  re-deriving scoring logic, so the validated code path is the same one that actually
  runs in production.

## Before sending a change

```bash
make grep-check   # confirms no disallowed radio terminology, no cosmetic confidence multipliers
make validate     # confirms the pipeline still produces sane metrics end-to-end
```

Both should be clean before you consider a change done — not just "the code runs."

## Branch layout

- `master` (this branch) — default; targets deployment to a remote "stellar" host over
  Tailscale (`deploy/deploy.sh`, `make deploy`, `stellar.md`). See `SETUP.md`.
- `local` — variant for running the full stack on a single laptop with USB-connected
  hardware, no Tailscale/remote host involved. See that branch's `SETUP.md`.

If a fix or feature is genuinely branch-agnostic (e.g. a risk-engine bug fix), it should
land on `master` and get merged/cherry-picked into `local`, not be developed twice.
