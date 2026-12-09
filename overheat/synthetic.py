"""Generated price series for offline demos and tests.

These are NOT market data. Anything trained or displayed from them is flagged
`synthetic` end to end so it can never be mistaken for a real reading.
"""

from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd

# Hand-shaped demo tickers so the UI has an obvious hot, cold and calm example.
DEMO_MODES = {"BUBL": "bubble", "CRSH": "crash", "CALM": "calm"}


def _seed(key: str) -> int:
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big")


def last_business_day(today: pd.Timestamp | None = None) -> pd.Timestamp:
    today = (today or pd.Timestamp.today()).normalize()
    return pd.bdate_range(end=today, periods=1)[0]


def synthetic_ohlcv(key: str, n_days: int = 1500, end: pd.Timestamp | None = None) -> pd.DataFrame:
    """Deterministic OHLCV for `key`: stochastic volatility, drifting regimes, fat tails."""
    key = key.upper()
    mode = DEMO_MODES.get(key)
    rng = np.random.default_rng(_seed(key))
    n = n_days

    base_vol = 0.007 if mode == "calm" else rng.uniform(0.008, 0.019)
    log_vol = np.zeros(n)
    for t in range(1, n):
        log_vol[t] = 0.97 * log_vol[t - 1] + 0.12 * rng.normal()
    vol = base_vol * np.exp(0.5 * log_vol - 0.25 * log_vol.var())

    drift = np.zeros(n)
    t = 0
    while t < n:
        length = int(rng.integers(40, 180))
        drift[t : t + length] = rng.normal(0.0004, 0.0018)
        t += length
    if mode == "calm":
        drift[:] = 0.0003

    shocks = rng.standard_t(5, size=n) / np.sqrt(5 / 3)
    ret = drift + vol * shocks

    if mode == "bubble":
        run = 170
        ramp = np.linspace(0.003, 0.011, run)
        ret[-run:] = ramp + vol[-run:] * shocks[-run:] * 0.8
    elif mode == "crash":
        ret[-70:] = -0.012 + vol[-70:] * shocks[-70:] * 1.2

    close = 100.0 * np.exp(np.cumsum(ret))
    idx = pd.bdate_range(end=(end or last_business_day()), periods=n)
    open_ = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, 0.002, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.004, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.004, n)))
    volume = rng.lognormal(15.5, 0.4, n).astype(np.int64)
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume}, index=idx)


def synthetic_universe(n_tickers: int = 60) -> list[str]:
    return [f"SYN{i:03d}" for i in range(1, n_tickers + 1)]
