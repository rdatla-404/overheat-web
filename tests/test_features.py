import numpy as np
import pandas as pd
import pytest

from overheat import features as F


def prices(values):
    return pd.Series(values, index=pd.bdate_range("2020-01-01", periods=len(values)), dtype="float64")


def test_rsi_is_100_on_monotonic_rise_even_for_tiny_prices():
    # Regression: the old epsilon floor (0.0001) returned RSI ~0.1 for sub-penny stocks.
    assert F.rsi(prices([0.0001 + 1e-7 * i for i in range(60)])).iloc[-1] == pytest.approx(100.0)
    assert F.rsi(prices([100 + i for i in range(60)])).iloc[-1] == pytest.approx(100.0)


def test_rsi_is_0_on_monotonic_fall_and_50_when_flat():
    assert F.rsi(prices([200 - i for i in range(60)])).iloc[-1] == pytest.approx(0.0, abs=1e-9)
    assert F.rsi(prices([100] * 60)).iloc[-1] == 50.0


def test_rsi_bounded_and_nan_during_warmup():
    rng = np.random.default_rng(0)
    r = F.rsi(prices(100 * np.cumprod(1 + rng.normal(0, 0.02, 300))))
    assert r.iloc[:13].isna().all()
    assert ((r.dropna() >= 0) & (r.dropna() <= 100)).all()


def test_rolling_max_drawdown_known_value_and_window():
    p = np.array([100, 120, 80, 90, 95], dtype=float)
    out = F.rolling_max_drawdown(p, window=4)
    assert np.isnan(out[:3]).all()
    assert out[3] == pytest.approx((80 / 120 - 1) * 100)
    assert out[4] == pytest.approx((80 / 120 - 1) * 100)  # 120 -> 80 still inside window [120,80,90,95]
    out2 = F.rolling_max_drawdown(np.array([100, 120, 80, 90, 95, 99], dtype=float), window=4)
    assert out2[5] == pytest.approx(0.0)  # the 120 peak and 80 trough have left the window


def test_drawdown_zero_for_monotonic_rise():
    assert np.nanmin(F.rolling_max_drawdown(np.arange(100, 400, dtype=float), 50)) == 0.0


def test_ma_ratio_flat_is_one_and_warmup_is_nan():
    f = F.compute_feature_frame(prices([100] * 300))
    assert f["ma_ratio"].iloc[:199].isna().all()
    assert f["ma_ratio"].iloc[-1] == pytest.approx(1.0)


def test_acceleration_uses_adjacent_non_overlapping_windows():
    # Flat 60 days at 100, then 30 days to 110, then 30 days to 132 (+20%).
    p = [100.0] * 60 + list(np.linspace(100, 110, 31)[1:]) + list(np.linspace(110, 132, 31)[1:])
    f = F.compute_feature_frame(prices(p))
    # recent = 132/110-1 = 20%, prior = 110/100-1 = 10% -> accel = 10 points
    assert f["accel"].iloc[-1] == pytest.approx(10.0, abs=1e-9)


def test_volatility_zero_for_flat_and_positive_otherwise():
    assert F.compute_feature_frame(prices([100] * 300))["volatility"].iloc[-1] == 0.0
    rng = np.random.default_rng(1)
    assert F.compute_feature_frame(prices(100 * np.cumprod(1 + rng.normal(0, 0.02, 300))))["volatility"].iloc[-1] > 10


def test_features_defined_from_exactly_min_history():
    f = F.compute_feature_frame(prices(100 * np.cumprod(1 + np.random.default_rng(2).normal(0, 0.01, 400))))
    valid = f.dropna().index
    assert valid[0] == f.index[F.MIN_HISTORY - 1]


def test_forward_outcomes_known_values():
    out = F.forward_outcomes(prices([100, 90, 120, 110, 130]), horizon=2)
    assert out["fwd_return"].iloc[0] == pytest.approx(0.20)       # 120/100 - 1
    assert out["fwd_worst"].iloc[0] == pytest.approx(-0.10)       # lowest of [90, 120]
    assert out["fwd_return"].iloc[2] == pytest.approx(130 / 120 - 1)
    assert out["fwd_return"].iloc[-2:].isna().all()
