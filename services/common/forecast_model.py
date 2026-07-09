"""
Model 1 — Environmental Forecaster (docs/06_FORECASTING_AND_ML.md).

Pure time-series LSTM forecaster of microclimate (temperature, humidity,
soil temperature). Knows nothing about disease — that split is
architectural (docs/01_ARCHITECTURE.md §4) and must stay that way.

No barometric pressure in this hardware generation (DHT22, not BME280) —
`pressure`/`pressure_drop_rate` are intentionally absent from both
FEATURE_COLUMNS and TARGET_COLUMNS. UV (uv_raw/uv_index) is also intentionally
excluded here: it's live-hardware-only telemetry (Open-Meteo's Archive API has
no historical uv_index variable, so the seed data can't backfill it), and it
is not used anywhere in risk scoring — including it as an LSTM feature would
mean training against a mostly-NULL/zero-filled column, which is exactly the
kind of "looks like signal, isn't" input this project's honesty rules exist
to avoid.

Shared by services/forecaster/forecaster.py (the running service) and
validation/validate.py (backtest/metrics), so there is exactly one model
definition and one training routine.

Design notes / deviations called out explicitly (none contradict the spec):
- docs/06 suggests LOOKBACK=48 timesteps "(12h @ 15min)" for a purely live
  15-min-cadence deployment. This project also seeds real HOURLY historical
  weather (docs/07_VALIDATION.md), and live sensor readings arrive every
  15 min. To train one consistent model on both, all sensor_readings are
  resampled to hourly means before windowing, so LOOKBACK/FORECAST_HORIZON
  below are both expressed in hourly steps (48 = 48 hours, not 12 hours).
  This is a resampling-cadence decision, not a change to any constraint.
- Confidence bands are real MC-Dropout (dropout kept active at inference,
  ~50 stochastic passes, mean +/- 1.96*std) or omitted entirely when the
  model could not be trained (insufficient history) and a persistence
  fallback is used instead. Never a cosmetic +/-10% band.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass

import numpy as np
import pandas as pd
import torch
import torch.nn as nn

FEATURE_COLUMNS = [
    "temperature",
    "humidity",
    "soil_temp",
    "soil_moisture_pct",
    "dew_point",
    "leaf_wetness_hours",
    "hour_sin",
    "hour_cos",
    "doy_sin",
    "doy_cos",
]
TARGET_COLUMNS = ["temperature", "humidity", "soil_temp"]

LOOKBACK = int(os.environ.get("LOOKBACK_HOURS", 48))
FORECAST_HORIZON = int(os.environ.get("FORECAST_HOURS", os.environ.get("FORECAST_HORIZON_HOURS", 48)))
MC_SAMPLES = int(os.environ.get("MC_SAMPLES", 50))


# --------------------------------------------------------------------------- #
# Feature engineering
# --------------------------------------------------------------------------- #

def resample_hourly(readings_df: pd.DataFrame) -> pd.DataFrame:
    """readings_df must have an epoch-seconds 'timestamp' column plus the raw
    sensor_readings columns. Returns an hourly-mean-resampled, time-indexed
    frame with short gaps (<=3h) forward/back-filled. This is where the
    15-min-live vs hourly-seed cadence mismatch gets reconciled (see module
    docstring)."""
    df = readings_df.copy()
    df["ts"] = pd.to_datetime(df["timestamp"], unit="s", utc=True)
    df = df.set_index("ts").sort_index()
    numeric_cols = [
        "temperature", "humidity", "dew_point", "soil_temp",
        "soil_moisture_pct", "leaf_wetness_hours",
    ]
    numeric_cols = [c for c in numeric_cols if c in df.columns]
    hourly = df[numeric_cols].resample("1h").mean()
    hourly = hourly.interpolate(limit=3, limit_direction="both")
    return hourly


def add_time_features(hourly: pd.DataFrame) -> pd.DataFrame:
    out = hourly.copy()
    hour = out.index.hour + out.index.minute / 60.0
    doy = out.index.dayofyear
    out["hour_sin"] = np.sin(2 * math.pi * hour / 24.0)
    out["hour_cos"] = np.cos(2 * math.pi * hour / 24.0)
    out["doy_sin"] = np.sin(2 * math.pi * doy / 365.25)
    out["doy_cos"] = np.cos(2 * math.pi * doy / 365.25)
    return out


def build_feature_frame(readings_df: pd.DataFrame) -> pd.DataFrame:
    hourly = resample_hourly(readings_df)
    hourly = add_time_features(hourly)
    for col in FEATURE_COLUMNS:
        if col not in hourly.columns:
            hourly[col] = 0.0
    return hourly[FEATURE_COLUMNS + [c for c in TARGET_COLUMNS if c not in FEATURE_COLUMNS]]


def make_windows(frame: pd.DataFrame, lookback: int, horizon: int):
    """Sliding-window supervised set. Rows with any NaN in the window are
    dropped (keeps this robust to short real-world gaps)."""
    feats = frame[FEATURE_COLUMNS].to_numpy(dtype=np.float32)
    targets = frame[TARGET_COLUMNS].to_numpy(dtype=np.float32)
    n = len(frame)
    X, y = [], []
    for start in range(0, n - lookback - horizon + 1):
        x_win = feats[start:start + lookback]
        y_win = targets[start + lookback:start + lookback + horizon]
        if np.isnan(x_win).any() or np.isnan(y_win).any():
            continue
        X.append(x_win)
        y.append(y_win)
    if not X:
        return np.empty((0, lookback, len(FEATURE_COLUMNS)), dtype=np.float32), \
               np.empty((0, horizon, len(TARGET_COLUMNS)), dtype=np.float32)
    return np.stack(X), np.stack(y)


# --------------------------------------------------------------------------- #
# Normalization (min-max, persisted alongside the model)
# --------------------------------------------------------------------------- #

@dataclass
class Normalizer:
    feat_min: np.ndarray
    feat_max: np.ndarray
    targ_min: np.ndarray
    targ_max: np.ndarray

    @classmethod
    def fit(cls, X: np.ndarray, y: np.ndarray) -> "Normalizer":
        feat_min = X.reshape(-1, X.shape[-1]).min(axis=0)
        feat_max = X.reshape(-1, X.shape[-1]).max(axis=0)
        targ_min = y.reshape(-1, y.shape[-1]).min(axis=0)
        targ_max = y.reshape(-1, y.shape[-1]).max(axis=0)
        # avoid divide-by-zero for constant columns
        feat_max = np.where(feat_max - feat_min < 1e-6, feat_min + 1.0, feat_max)
        targ_max = np.where(targ_max - targ_min < 1e-6, targ_min + 1.0, targ_max)
        return cls(feat_min, feat_max, targ_min, targ_max)

    def transform_x(self, X):
        return (X - self.feat_min) / (self.feat_max - self.feat_min)

    def transform_y(self, y):
        return (y - self.targ_min) / (self.targ_max - self.targ_min)

    def inverse_y(self, y_norm):
        return y_norm * (self.targ_max - self.targ_min) + self.targ_min

    def to_dict(self):
        return {
            "feat_min": self.feat_min.tolist(), "feat_max": self.feat_max.tolist(),
            "targ_min": self.targ_min.tolist(), "targ_max": self.targ_max.tolist(),
        }

    @classmethod
    def from_dict(cls, d):
        return cls(
            np.array(d["feat_min"]), np.array(d["feat_max"]),
            np.array(d["targ_min"]), np.array(d["targ_max"]),
        )


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #

class MicroclimateLSTM(nn.Module):
    """2-layer LSTM encoder + 4-head self-attention + linear decoder that
    emits the full forecast horizon in one shot (docs/06_FORECASTING_AND_ML.md
    "Suggested architecture"). Dropout is present in both the LSTM stack and
    the decoder specifically so it can be kept active at inference for
    MC-Dropout uncertainty estimation."""

    def __init__(self, n_features=len(FEATURE_COLUMNS), n_outputs=len(TARGET_COLUMNS),
                 hidden=64, horizon=FORECAST_HORIZON, dropout=0.1):
        super().__init__()
        self.horizon = horizon
        self.n_outputs = n_outputs
        self.encoder = nn.LSTM(
            input_size=n_features, hidden_size=hidden, num_layers=2,
            batch_first=True, dropout=dropout,
        )
        self.attn = nn.MultiheadAttention(embed_dim=hidden, num_heads=4, batch_first=True)
        self.decoder = nn.Sequential(
            nn.Linear(hidden, hidden * 2),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden * 2, horizon * n_outputs),
        )

    def forward(self, x):
        enc_out, _ = self.encoder(x)                       # (B, T, H)
        attn_out, _ = self.attn(enc_out, enc_out, enc_out)  # self-attention
        context = attn_out[:, -1, :]                        # last timestep, attended
        out = self.decoder(context)                         # (B, horizon*n_outputs)
        return out.view(-1, self.horizon, self.n_outputs)


# --------------------------------------------------------------------------- #
# Train / predict / persist
# --------------------------------------------------------------------------- #

@dataclass
class TrainResult:
    model: MicroclimateLSTM
    normalizer: Normalizer
    val_loss: float
    n_train_windows: int
    n_val_windows: int


def train_model(frame: pd.DataFrame, lookback=LOOKBACK, horizon=FORECAST_HORIZON,
                 max_epochs=60, patience=8, lr=1e-3, seed=42) -> "TrainResult | None":
    """Trains on real historical (or accumulated live) data only — never on
    synthetic sine waves. Returns None if there isn't enough history to form
    even one train and one validation window; caller should fall back to
    persistence forecasting in that case (see forecaster.py)."""
    torch.manual_seed(seed)
    X, y = make_windows(frame, lookback, horizon)
    if len(X) < 10:
        return None

    split = max(1, int(len(X) * 0.85))
    if split >= len(X):
        split = len(X) - 1
    X_train, y_train = X[:split], y[:split]
    X_val, y_val = X[split:], y[split:]
    if len(X_val) == 0:
        X_val, y_val = X_train[-1:], y_train[-1:]

    norm = Normalizer.fit(X_train, y_train)
    Xt = torch.tensor(norm.transform_x(X_train), dtype=torch.float32)
    yt = torch.tensor(norm.transform_y(y_train), dtype=torch.float32)
    Xv = torch.tensor(norm.transform_x(X_val), dtype=torch.float32)
    yv = torch.tensor(norm.transform_y(y_val), dtype=torch.float32)

    model = MicroclimateLSTM(horizon=horizon)
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    loss_fn = nn.MSELoss()

    best_val = float("inf")
    best_state = None
    epochs_no_improve = 0
    batch_size = min(32, max(1, len(Xt)))

    for epoch in range(max_epochs):
        model.train()
        perm = torch.randperm(len(Xt))
        for i in range(0, len(Xt), batch_size):
            idx = perm[i:i + batch_size]
            opt.zero_grad()
            pred = model(Xt[idx])
            loss = loss_fn(pred, yt[idx])
            loss.backward()
            opt.step()

        model.eval()
        with torch.no_grad():
            val_pred = model(Xv)
            val_loss = loss_fn(val_pred, yv).item()

        if val_loss < best_val - 1e-5:
            best_val = val_loss
            best_state = {k: v.clone() for k, v in model.state_dict().items()}
            epochs_no_improve = 0
        else:
            epochs_no_improve += 1
            if epochs_no_improve >= patience:
                break

    if best_state is not None:
        model.load_state_dict(best_state)

    return TrainResult(model=model, normalizer=norm, val_loss=best_val,
                        n_train_windows=len(X_train), n_val_windows=len(X_val))


def mc_dropout_predict(model: MicroclimateLSTM, x_window: np.ndarray, normalizer: Normalizer,
                        mc_samples: int = MC_SAMPLES):
    """Real MC-Dropout: dropout stays active for `mc_samples` stochastic
    forward passes; report mean +/- 1.96*std as the 95% band. This is the
    ONLY confidence-band mechanism used anywhere in this project — never a
    cosmetic +/-10% multiplier (docs/06_FORECASTING_AND_ML.md, honesty note)."""
    model.train()  # keep dropout active deliberately (this is not a bug)
    x = torch.tensor(normalizer.transform_x(x_window[None, ...]), dtype=torch.float32)
    samples = []
    with torch.no_grad():
        for _ in range(mc_samples):
            pred_norm = model(x).numpy()[0]           # (horizon, n_outputs)
            pred = normalizer.inverse_y(pred_norm)
            samples.append(pred)
    samples = np.stack(samples)                        # (mc_samples, horizon, n_outputs)
    mean = samples.mean(axis=0)
    std = samples.std(axis=0)
    return mean, std


def persistence_forecast(frame: pd.DataFrame, horizon: int = FORECAST_HORIZON):
    """Fallback used only when there isn't enough history to train the LSTM
    (e.g. very first boot before seed_weather has run). Naive persistence:
    repeat the last known values. No confidence band is fabricated — callers
    must store NULL confidence_low/high and log that this is an untrained
    fallback, per the honesty guardrail."""
    last = frame[TARGET_COLUMNS].dropna().iloc[-1]
    mean = np.tile(last.to_numpy(dtype=np.float32), (horizon, 1))
    return mean


# --------------------------------------------------------------------------- #
# Persistence to disk
# --------------------------------------------------------------------------- #

def save_model(path: str, model: MicroclimateLSTM, normalizer: Normalizer, meta: dict | None = None):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    torch.save({
        "state_dict": model.state_dict(),
        "normalizer": normalizer.to_dict(),
        "horizon": model.horizon,
        "meta": meta or {},
    }, path)


def load_model(path: str):
    if not os.path.exists(path):
        return None, None, {}
    ckpt = torch.load(path, map_location="cpu", weights_only=False)
    model = MicroclimateLSTM(horizon=ckpt["horizon"])
    model.load_state_dict(ckpt["state_dict"])
    normalizer = Normalizer.from_dict(ckpt["normalizer"])
    return model, normalizer, ckpt.get("meta", {})
