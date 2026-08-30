# 07 — Validation Plan (public data only)

The sharpest question anyone will ask is *"how do you know it works?"* This plan answers it
without live plants, using only public data — and states exactly what may and may not be
claimed from the result.

## 1. Real historical weather seed (replaces synthetic data)

Fetch a real hourly weather series for **Barrackpore, West Bengal (~22.76 N, 88.37 E)** across
at least one full **monsoon jute season** (e.g. April–September of a recent year), and load it
into `sensor_readings` as the seed.

- **Open-Meteo Archive API** (free, no key):
  `https://archive-api.open-meteo.com/v1/archive?latitude=22.76&longitude=88.37`
  `&start_date=YYYY-04-01&end_date=YYYY-09-30`
  `&hourly=temperature_2m,relative_humidity_2m,soil_temperature_7_to_28cm,soil_moisture_7_to_28cm,dew_point_2m,precipitation`
  — note it even provides **soil temperature and soil moisture** at depth, which map directly to
  the DS18B20 and calibrated-moisture fields. This is a gift for the stem-rot model.
  `surface_pressure` is also available from this API, but this hardware generation has no
  barometer (DHT22, not BME280 — see `docs/02_HARDWARE.md`), so it is deliberately **not**
  fetched or seeded — seed data must mirror what the real sensors can actually produce.
  `uv_index` is **not** available from this API at all (confirmed against Open-Meteo's own
  documentation), so UV stays live-hardware-only and is never present in seeded/historical data.
- Alternative: **NASA POWER** hourly/daily agroclimatology.

Map API fields → schema: `temperature_2m→temperature`, `relative_humidity_2m→humidity`,
`soil_temperature_7_to_28cm→soil_temp`, `soil_moisture_7_to_28cm→soil_moisture_pct` (scale to
0–100), `dew_point_2m→dew_point`, derive `lw_flag`/`leaf_wetness_hours` from humidity &
precipitation. `pressure` and `pressure_drop_rate` are seeded as `NULL` — see above.

A `seed_weather` one-shot service/script does this fetch once and populates the DB. After that
the stack runs offline.

## 2. What "validation" means here

You are validating that **the pipeline correctly identifies the documented favourable windows**
for each disease on real weather — not that it predicts confirmed field outbreaks (you have no
field labels). Concretely:

1. Drive the risk engine over the seeded real season.
2. For each disease, record when risk crossed `RISK_ALERT_THRESHOLD`.
3. Compare against the **literature-defined favourable condition windows** computed independently
   from the same weather (e.g. contiguous stretches of soil-temp 28–35 °C + soil-moisture <60 %
   for stem rot; temp 20–30 °C + RH>90 % for anthracnose).
4. Report: detection lead time (how far ahead of the favourable peak the alert fired),
   precision/recall of alert-windows vs. favourable-windows, and false-alarm rate.

This yields **real numbers on real weather** that you can defend, because both the alerts and
the reference windows come from cited thresholds applied to a public dataset.

## 3. Optional cross-check against documented outbreaks

If you can find any public jute disease-incidence record or extension advisory tied to a
season/region (ICAR-CRIJAF bulletins, state advisories, papers), overlay your risk timeline on
those dates as a qualitative sanity check. Treat matches as supportive, not as a trained
accuracy metric.

## 4. Metrics to report

| Metric | Meaning |
|--------|---------|
| Detection lead time | hours between alert and onset of the favourable window |
| Window precision / recall | overlap of alert windows vs. literature favourable windows |
| False-alarm rate | alerts with no following favourable window |
| Rules-only vs rules+ML | effect of the ML correction on the above (from `06`) |
| Forecast error | MAE/RMSE of the LSTM on held-out real weather (temp/humidity/soil-temp — no pressure output in this build) |

## 5. Honesty checklist (put this in the report)

- [ ] Data is real historical weather, not synthetic.
- [ ] Thresholds cite published sources; cross-host provenance noted for *M. phaseolina*.
- [ ] "Validation" = agreement with literature favourable windows on real weather, **not**
      confirmed field-outbreak prediction.
- [ ] ML feedback labels (for the demo) are derived from historical data / transparent proxy,
      and this is stated; in deployment they come from the grower.
- [ ] Radio is ESP-NOW, described honestly (range tens–hundreds of metres) — never labelled as
      the long-range sub-GHz module it is not.
- [ ] Confidence bands are real MC-Dropout, or omitted — never cosmetic ×1.1/×0.9.

## Sources for weather/agronomy

- Open-Meteo Archive API: https://open-meteo.com/en/docs/historical-weather-api
- NASA POWER: https://power.larc.nasa.gov/
- Jute cultivation conditions: https://www.yourarticlelibrary.com/cultivation/jute-cultivation-in-india-conditions-method-production-and-distribution/20931 ,
  https://en.wikipedia.org/wiki/Jute_cultivation
