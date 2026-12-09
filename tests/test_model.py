import json

import numpy as np
import pandas as pd
import pytest

from overheat import model as M
from overheat.features import FEATURE_NAMES, compute_feature_frame
from overheat.synthetic import synthetic_ohlcv


def row_at_percentiles(model, **pcts):
    """Build a one-row feature frame whose directional features sit at the given reference percentiles."""
    q = model.bundle["ref_quantiles"]
    base = {n: float(np.interp(50, M.QUANTILE_GRID, q[n])) for n in FEATURE_NAMES}
    for name, p in pcts.items():
        base[name] = float(np.interp(p, M.QUANTILE_GRID, q[name]))
    return pd.DataFrame([base])


def test_bubble_scores_high_and_crash_is_gated_low(model):
    bubble = model.score(compute_feature_frame(synthetic_ohlcv("BUBL", 1500)["Close"])).iloc[-1]
    crash = model.score(compute_feature_frame(synthetic_ohlcv("CRSH", 1500)["Close"])).iloc[-1]
    assert bubble["score"] >= 90 and bool(bubble["gate"])
    assert crash["rarity"] >= 90          # a crash IS unusual ...
    assert crash["score"] <= M.GATE_CAP    # ... but it is not overheating
    assert not bool(crash["gate"])


def test_gate_needs_two_of_three_features_not_a_sum(model):
    # Only acceleration is extreme; RSI and MA-ratio are below median. A sum-of-z gate would let this through.
    one = model.score(row_at_percentiles(model, rsi=30, ma_ratio=30, accel=99)).iloc[0]
    assert one["elevated"] == 1 and not bool(one["gate"]) and one["score"] <= M.GATE_CAP
    two = model.score(row_at_percentiles(model, rsi=80, ma_ratio=80, accel=30)).iloc[0]
    assert two["elevated"] == 2 and bool(two["gate"])


def test_hotter_inputs_never_score_lower(model):
    scores = [model.score(row_at_percentiles(model, rsi=p, ma_ratio=p, accel=p)).iloc[0]["score"] for p in (55, 70, 85, 95, 99)]
    assert scores == sorted(scores)


def test_outputs_are_bounded_and_nan_rows_stay_nan(model):
    f = compute_feature_frame(synthetic_ohlcv("ANY", 1200)["Close"])
    s = model.score(f)
    valid = s.dropna(subset=["score"])
    assert valid["score"].between(0, 100).all()
    assert valid["rarity"].between(0, 100).all() and valid["direction"].between(0, 100).all()
    assert s["score"].iloc[:200].isna().all()


def test_scoring_is_deterministic_and_row_independent(model):
    f = compute_feature_frame(synthetic_ohlcv("DET", 1200)["Close"])
    full = model.score(f)["score"]
    tail_only = model.score(f.tail(5))["score"]
    pd.testing.assert_series_equal(full.tail(5), tail_only)


def test_band_boundaries():
    assert M.band_for(0)["id"] == "cool" and M.band_for(49.99)["id"] == "cool"
    assert M.band_for(50)["id"] == "warm" and M.band_for(75)["id"] == "hot"
    assert M.band_for(90)["id"] == "very_hot" and M.band_for(97)["id"] == "extreme"
    assert M.band_for(100)["id"] == "extreme"


def test_calibration_bands_partition_the_sample(bundle):
    cal = bundle["calibration"]
    assert sum(r["n"] for r in cal["bands"]) == cal["baseline"]["n"]
    assert cal["horizon_days"] == M.HORIZON_DAYS


def test_out_of_sample_check_reports_embargoed_split(bundle):
    oos = bundle["oos"]
    assert oos is not None
    assert oos["train_until"] < oos["test_from"]
    assert 0.0 <= oos["share_ge_90"] <= 1.0


def test_save_and_load_roundtrip(bundle, model, tmp_path):
    path = tmp_path / "m.joblib"
    M.save_bundle(bundle, path)
    again = M.load_model(path)
    f = compute_feature_frame(synthetic_ohlcv("RT", 1200)["Close"])
    pd.testing.assert_series_equal(model.score(f)["score"], again.score(f)["score"])
    side = json.loads(path.with_suffix(".json").read_text())
    assert len(side["sha256"]) == 64


def test_tampered_or_missing_model_is_refused(bundle, tmp_path):
    path = tmp_path / "m.joblib"
    M.save_bundle(bundle, path)
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(M.ModelError, match="checksum"):
        M.load_model(path)
    with pytest.raises(M.ModelError, match="No trained model"):
        M.load_model(tmp_path / "absent.joblib")


def test_sklearn_version_mismatch_is_refused(bundle, tmp_path):
    path = tmp_path / "m.joblib"
    M.save_bundle({**bundle, "sklearn_version": "0.1.0"}, path)
    with pytest.raises(M.ModelError, match="scikit-learn"):
        M.load_model(path)


def test_too_little_training_data_is_rejected():
    tiny = pd.DataFrame(np.random.default_rng(0).normal(size=(50, 5)), columns=FEATURE_NAMES)
    tiny["ma_ratio"] = 1.0
    with pytest.raises(M.ModelError):
        M.fit_core(tiny)
