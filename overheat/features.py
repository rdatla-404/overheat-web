"""Price-derived features.

Every function here is vectorized and returns a value for *every* day in the
input, not just the last one. That is what lets the app plot a score history,
and it guarantees training and inference use identical code.

Feature definitions (all computed from adjusted daily closes):

    rsi           14-day Wilder RSI, 0-100
    ma_ratio      close / 200-day simple moving average
    volatility    annualised std-dev of daily log returns over 90 days, in %
    accel         (return over last 30 days) - (return over the 30 days before), in % points
    max_drawdown  worst peak-to-trough decline inside the trailing 252 days, in % (<= 0)
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

FEATURE_NAMES = ["rsi", "ma_ratio", "volatility", "accel", "max_drawdown"]

RSI_PERIOD = 14
MA_LONG = 200
MA_SHORT = 50
VOL_WINDOW = 90
ACCEL_WINDOW = 30
DD_WINDOW = 252
TRADING_DAYS = 252

# First row at which every feature is defined (the drawdown window is the longest).
MIN_HISTORY = DD_WINDOW


def rsi(close: pd.Series, period: int = RSI_PERIOD) -> pd.Series:
    """Wilder's RSI. Handles flat and one-directional series exactly (no epsilon hacks)."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()

    out = pd.Series(np.nan, index=close.index, dtype="float64")
    valid = avg_gain.notna() & avg_loss.notna()
    both_zero = valid & (avg_gain == 0) & (avg_loss == 0)
    only_gain = valid & (avg_loss == 0) & (avg_gain > 0)
    normal = valid & (avg_loss > 0)

    out[normal] = 100.0 - 100.0 / (1.0 + avg_gain[normal] / avg_loss[normal])
    out[only_gain] = 100.0
    out[both_zero] = 50.0
    return out


def rolling_max_drawdown(prices: np.ndarray, window: int = DD_WINDOW) -> np.ndarray:
    """Worst peak-to-trough decline (in %) inside each trailing `window` of prices."""
    n = len(prices)
    out = np.full(n, np.nan)
    if n < window:
        return out
    windows = sliding_window_view(prices, window)
    running_peak = np.maximum.accumulate(windows, axis=1)
    out[window - 1:] = (windows / running_peak - 1.0).min(axis=1) * 100.0
    return out


def compute_feature_frame(close: pd.Series) -> pd.DataFrame:
    """All five model features for every day. Early rows are NaN (warm-up)."""
    close = close.astype("float64")
    log_ret = np.log(close).diff()

    ma200 = close.rolling(MA_LONG).mean()
    ret_recent = close / close.shift(ACCEL_WINDOW) - 1.0
    ret_prior = close.shift(ACCEL_WINDOW) / close.shift(2 * ACCEL_WINDOW) - 1.0

    return pd.DataFrame(
        {
            "rsi": rsi(close),
            "ma_ratio": close / ma200,
            "volatility": log_ret.rolling(VOL_WINDOW).std() * np.sqrt(TRADING_DAYS) * 100.0,
            "accel": (ret_recent - ret_prior) * 100.0,
            "max_drawdown": pd.Series(rolling_max_drawdown(close.to_numpy()), index=close.index),
        },
        index=close.index,
    )


def moving_averages(close: pd.Series) -> pd.DataFrame:
    return pd.DataFrame(
        {"ma50": close.rolling(MA_SHORT).mean(), "ma200": close.rolling(MA_LONG).mean()},
        index=close.index,
    )


def forward_outcomes(close: pd.Series, horizon: int) -> pd.DataFrame:
    """What happened over the next `horizon` trading days, from each day's close.

    fwd_return : close[t+h] / close[t] - 1
    fwd_worst  : lowest close in t+1..t+h relative to close[t] - 1  (worst point for a holder)
    Rows without a full forward window are NaN.
    """
    close = close.astype("float64")
    fwd_return = close.shift(-horizon) / close - 1.0
    future_low = close[::-1].rolling(horizon, min_periods=horizon).min()[::-1].shift(-1)
    return pd.DataFrame({"fwd_return": fwd_return, "fwd_worst": future_low / close - 1.0}, index=close.index)
