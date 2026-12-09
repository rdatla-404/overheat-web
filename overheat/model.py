"""The Overheat Score.

What the score means
--------------------
An Isolation Forest measures *rarity*: how unusual the combination of five
features is compared with a reference history of snapshots. Rarity alone is not
overheating (a crash is rare too), so it is combined with *direction*: how far
RSI, price-vs-200-day-average and acceleration sit above their historical
medians. Only the upside counts; weakness never offsets strength.

    rarity     0-100  share of reference snapshots that look MORE ordinary
    direction  0-100  mean upside of RSI / MA-ratio / acceleration (0 at the
                      median, 100 at or above the 95th percentile)
    combined   sqrt(rarity * direction)   (both must be high to be high)
    score      percentile of `combined` within the reference history

So a score of 94 literally means "hotter than 94% of the reference snapshots".
It is a ranking, not a probability of a crash. The calibration table in the
model bundle (built at training time) shows what historically followed each band.

A directional gate caps the score at GATE_CAP unless at least two of the three
directional features are above their own median.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from .features import FEATURE_NAMES

log = logging.getLogger(__name__)

SCHEMA_VERSION = 2

DIRECTIONAL = ("rsi", "ma_ratio", "accel")
GATE_MIN_ELEVATED = 2
GATE_CAP = 15.0
HEAT_ZERO_PCT = 50.0   # percentile at which a directional feature starts to count
HEAT_FULL_PCT = 95.0   # percentile at which it counts fully
QUANTILE_GRID = np.linspace(0.0, 100.0, 201)

HORIZON_DAYS = 126          # ~6 months of trading days, for calibration
DRAWDOWN_EVENT = -0.15      # "fell at least 15% from entry at some point"

# id, label, lower bound (inclusive), upper bound (exclusive; last one inclusive)
BANDS: list[tuple[str, str, float, float]] = [
    ("cool", "Cool", 0.0, 50.0),
    ("warm", "Warm", 50.0, 75.0),
    ("hot", "Hot", 75.0, 90.0),
    ("very_hot", "Very hot", 90.0, 97.0),
    ("extreme", "Extreme", 97.0, 100.0),
]


class ModelError(RuntimeError):
    """The model file is missing, unreadable, or incompatible with this environment."""


def band_for(score: float) -> dict[str, Any]:
    for band_id, label, lo, hi in BANDS:
        if lo <= score < hi or (band_id == BANDS[-1][0] and score >= lo):
            return {"id": band_id, "label": label, "min": lo, "max": hi}
    return {"id": BANDS[0][0], "label": BANDS[0][1], "min": BANDS[0][2], "max": BANDS[0][3]}


def band_series(scores: pd.Series) -> pd.Series:
    out = pd.Series(index=scores.index, dtype="object")
    for band_id, _label, lo, hi in BANDS:
        mask = (scores >= lo) & ((scores < hi) if band_id != BANDS[-1][0] else True)
        out[mask] = band_id
    return out


def model_matrix(feats: pd.DataFrame) -> np.ndarray:
    """Feature matrix in model space. The MA ratio is log-transformed so +30% and -30% are symmetric."""
    return np.column_stack(
        [
            feats["rsi"].to_numpy(float),
            np.log(feats["ma_ratio"].to_numpy(float)),
            feats["volatility"].to_numpy(float),
            feats["accel"].to_numpy(float),
            feats["max_drawdown"].to_numpy(float),
        ]
    )


def _midrank_pct(sorted_ref: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Percent of reference values <= x, counting ties as half."""
    lo = np.searchsorted(sorted_ref, x, side="left")
    hi = np.searchsorted(sorted_ref, x, side="right")
    return 100.0 * (lo + hi) / (2.0 * len(sorted_ref))


@dataclass
class _Core:
    """Everything needed to score; produced by `fit_core`."""

    model: IsolationForest
    scaler: StandardScaler
    ref_quantiles: dict[str, np.ndarray]
    ref_if_scores: np.ndarray
    ref_combined: np.ndarray


class OverheatModel:
    def __init__(self, bundle: dict[str, Any]):
        self.bundle = bundle
        self._core = _Core(
            model=bundle["model"],
            scaler=bundle["scaler"],
            ref_quantiles=bundle["ref_quantiles"],
            ref_if_scores=bundle["ref_if_scores"],
            ref_combined=bundle["ref_combined"],
        )

    # ------------------------------------------------------------------ scoring
    def score(self, feats: pd.DataFrame) -> pd.DataFrame:
        """Score every row of a feature frame. Rows with any NaN feature stay NaN."""
        return _score_with_core(self._core, feats)

    # --------------------------------------------------------------- public info
    @property
    def meta(self) -> dict[str, Any]:
        return self.bundle["meta"]

    @property
    def synthetic(self) -> bool:
        return bool(self.meta.get("synthetic", False))

    def calibration_for(self, band_id: str) -> dict[str, Any] | None:
        cal = self.bundle.get("calibration")
        if not cal:
            return None
        row = next((r for r in cal["bands"] if r["band"] == band_id), None)
        return {
            "horizon_days": cal["horizon_days"],
            "drawdown_event": cal["drawdown_event"],
            "band": row,
            "baseline": cal["baseline"],
            "bands": cal["bands"],
        }

    def public_info(self) -> dict[str, Any]:
        return {
            "meta": self.meta,
            "oos": self.bundle.get("oos"),
            "calibration": self.bundle.get("calibration"),
            "bands": [{"id": b, "label": l, "min": lo, "max": hi} for b, l, lo, hi in BANDS],
            "cloud": self.bundle.get("cloud", []),
        }


def _score_with_core(core: _Core, feats: pd.DataFrame) -> pd.DataFrame:
    cols = ["score", "rarity", "direction", "elevated", "gate", "if_raw"] + [f"pct_{n}" for n in FEATURE_NAMES]
    out = pd.DataFrame(np.nan, index=feats.index, columns=cols, dtype="float64")
    valid = feats[FEATURE_NAMES].notna().all(axis=1)
    if not valid.any():
        return out

    f = feats.loc[valid]
    raw = core.model.score_samples(core.scaler.transform(model_matrix(f)))  # higher = more ordinary
    rarity = 100.0 - _midrank_pct(core.ref_if_scores, raw)

    pcts = {n: np.interp(f[n].to_numpy(float), core.ref_quantiles[n], QUANTILE_GRID) for n in FEATURE_NAMES}
    heat = [np.clip((pcts[n] - HEAT_ZERO_PCT) / (HEAT_FULL_PCT - HEAT_ZERO_PCT), 0.0, 1.0) for n in DIRECTIONAL]
    direction = np.mean(heat, axis=0) * 100.0

    combined = np.sqrt(rarity * direction)
    score = _midrank_pct(core.ref_combined, combined)

    elevated = np.sum([pcts[n] > 50.0 for n in DIRECTIONAL], axis=0)
    gate = elevated >= GATE_MIN_ELEVATED
    score = np.where(gate, score, np.minimum(score, GATE_CAP))

    out.loc[valid, "score"] = score
    out.loc[valid, "rarity"] = rarity
    out.loc[valid, "direction"] = direction
    out.loc[valid, "elevated"] = elevated
    out.loc[valid, "gate"] = gate.astype(float)
    out.loc[valid, "if_raw"] = raw
    for n in FEATURE_NAMES:
        out.loc[valid, f"pct_{n}"] = pcts[n]
    return out


# --------------------------------------------------------------------- training
def fit_core(panel: pd.DataFrame, seed: int = 42, n_estimators: int = 400) -> _Core:
    """Fit scaler + Isolation Forest and the reference distributions used for percentiles."""
    clean = panel.dropna(subset=FEATURE_NAMES)
    if len(clean) < 500:
        raise ModelError(f"Only {len(clean)} usable training rows; need at least 500 for stable percentiles.")

    x = model_matrix(clean)
    scaler = StandardScaler().fit(x)
    forest = IsolationForest(
        n_estimators=n_estimators,
        max_samples=min(512, len(clean)),
        random_state=seed,
        n_jobs=1,
    ).fit(scaler.transform(x))

    ref_if = np.sort(forest.score_samples(scaler.transform(x)))
    ref_quantiles = {n: np.percentile(clean[n].to_numpy(float), QUANTILE_GRID) for n in FEATURE_NAMES}

    core = _Core(forest, scaler, ref_quantiles, ref_if, np.array([0.0]))

    # Reference distribution of the combined heat, computed exactly as at inference (before the gate).
    raw = forest.score_samples(scaler.transform(x))
    rarity = 100.0 - _midrank_pct(ref_if, raw)
    pcts = {n: np.interp(clean[n].to_numpy(float), ref_quantiles[n], QUANTILE_GRID) for n in FEATURE_NAMES}
    heat = [np.clip((pcts[n] - HEAT_ZERO_PCT) / (HEAT_FULL_PCT - HEAT_ZERO_PCT), 0.0, 1.0) for n in DIRECTIONAL]
    combined = np.sqrt(rarity * np.mean(heat, axis=0) * 100.0)
    core.ref_combined = np.sort(combined)
    return core


def _bundle_from_core(core: _Core, meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "sklearn_version": sklearn.__version__,
        "model": core.model,
        "scaler": core.scaler,
        "ref_quantiles": core.ref_quantiles,
        "ref_if_scores": core.ref_if_scores,
        "ref_combined": core.ref_combined,
        "feature_names": FEATURE_NAMES,
        "meta": meta,
    }


def calibration_table(scores: pd.Series, outcomes: pd.DataFrame) -> dict[str, Any] | None:
    """What followed each score band: forward return and how often a >=15% drop occurred."""
    df = pd.concat([scores.rename("score"), outcomes], axis=1).dropna()
    if len(df) < 200:
        return None

    def summarise(sub: pd.DataFrame) -> dict[str, Any]:
        if sub.empty:
            return {"n": 0}
        return {
            "n": int(len(sub)),
            "median_return": round(float(sub["fwd_return"].median()), 4),
            "p10_return": round(float(sub["fwd_return"].quantile(0.10)), 4),
            "p90_return": round(float(sub["fwd_return"].quantile(0.90)), 4),
            "p_drawdown": round(float((sub["fwd_worst"] <= DRAWDOWN_EVENT).mean()), 4),
        }

    rows = []
    for band_id, label, lo, hi in BANDS:
        mask = (df["score"] >= lo) & ((df["score"] < hi) if band_id != BANDS[-1][0] else True)
        rows.append({"band": band_id, "label": label, **summarise(df[mask])})
    return {
        "horizon_days": HORIZON_DAYS,
        "drawdown_event": DRAWDOWN_EVENT,
        "baseline": summarise(df),
        "bands": rows,
        "note": (
            "Snapshots from the same date and neighbouring dates overlap heavily, so the effective "
            "sample is much smaller than n. Treat differences between bands as suggestive, not proven."
        ),
    }


def out_of_sample_check(panel: pd.DataFrame, seed: int = 42, split_quantile: float = 0.7) -> dict[str, Any] | None:
    """Train on the early part of the history, score the later part, and report how it held up.

    An embargo equal to the forward window removes training rows whose outcomes would leak
    into the test period.
    """
    if "date" not in panel:
        return None
    dates = pd.to_datetime(panel["date"])
    if (dates.max() - dates.min()).days < 4 * 365:
        return None
    split = dates.quantile(split_quantile)
    embargo = pd.Timedelta(days=int(HORIZON_DAYS * 1.5))
    train, test = panel[dates < split - embargo], panel[dates >= split]
    if len(train) < 1000 or len(test) < 300:
        return None

    core = fit_core(train, seed=seed)
    scored = _score_with_core(core, test)
    s = scored["score"]
    result: dict[str, Any] = {
        "train_rows": int(len(train)),
        "test_rows": int(len(test)),
        "train_until": str((split - embargo).date()),
        "test_from": str(split.date()),
        "share_ge_90": round(float((s >= 90).mean()), 4),
        "share_ge_97": round(float((s >= 97).mean()), 4),
    }
    if {"fwd_return", "fwd_worst"} <= set(test.columns):
        eval_df = pd.concat([s, test[["fwd_return", "fwd_worst"]]], axis=1).dropna()
        event = (eval_df["fwd_worst"] <= DRAWDOWN_EVENT).astype(int)
        result["n_with_outcomes"] = int(len(eval_df))
        result["base_rate_drawdown"] = round(float(event.mean()), 4)
        if event.nunique() == 2:
            result["auc_drawdown"] = round(float(roc_auc_score(event, eval_df["score"])), 4)
        result["spearman_forward_return"] = round(float(eval_df["score"].corr(eval_df["fwd_return"], method="spearman")), 4)
    return result


def build_bundle(panel: pd.DataFrame, meta: dict[str, Any], seed: int = 42, run_oos: bool = True) -> dict[str, Any]:
    """Fit the final model on the whole panel and attach calibration + validation metrics."""
    panel = panel.dropna(subset=FEATURE_NAMES).reset_index(drop=True)
    core = fit_core(panel, seed=seed)
    bundle = _bundle_from_core(core, meta)

    scored = _score_with_core(core, panel)
    if {"fwd_return", "fwd_worst"} <= set(panel.columns):
        bundle["calibration"] = calibration_table(scored["score"], panel[["fwd_return", "fwd_worst"]])
    bundle["oos"] = out_of_sample_check(panel, seed=seed) if run_oos else None

    rng = np.random.default_rng(seed)
    pick = rng.choice(len(panel), size=min(1600, len(panel)), replace=False)
    sample = panel.iloc[pick]
    cloud_scores = scored["score"].iloc[pick]
    bundle["cloud"] = [
        [round(float(r), 2), round(float((m - 1.0) * 100.0), 2), round(float(a), 2), round(float(s), 1)]
        for r, m, a, s in zip(sample["rsi"], sample["ma_ratio"], sample["accel"], cloud_scores)
    ]
    return bundle


# ---------------------------------------------------------------- persistence
def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def save_bundle(bundle: dict[str, Any], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, path)
    sidecar = {
        "sha256": _sha256(path),
        "sklearn_version": bundle["sklearn_version"],
        "schema": bundle["schema"],
        "meta": bundle["meta"],
        "oos": bundle.get("oos"),
    }
    path.with_suffix(".json").write_text(json.dumps(sidecar, indent=2, default=str))


def load_model(path: Path, expected_sha256: str | None = None) -> OverheatModel:
    """Load a trained model. Only ever load files you trained yourself: joblib files are pickles."""
    path = Path(path)
    if not path.exists():
        raise ModelError(f"No trained model at {path}. Run `python -m overheat.train` first.")

    digest = _sha256(path)
    sidecar = path.with_suffix(".json")
    pinned = expected_sha256 or (json.loads(sidecar.read_text()).get("sha256") if sidecar.exists() else None)
    if pinned and digest != pinned:
        raise ModelError("Model file does not match its recorded checksum. Retrain or restore the original file.")

    try:
        bundle = joblib.load(path)
    except Exception as exc:  # noqa: BLE001 - surface any unpickling failure clearly
        raise ModelError(f"Could not read model file: {exc}") from exc

    if bundle.get("schema") != SCHEMA_VERSION:
        raise ModelError(f"Model schema {bundle.get('schema')} is not supported (need {SCHEMA_VERSION}). Retrain.")
    trained_with = ".".join(str(bundle.get("sklearn_version", "")).split(".")[:2])
    running = ".".join(sklearn.__version__.split(".")[:2])
    if trained_with != running:
        raise ModelError(
            f"Model was trained with scikit-learn {trained_with}.x but this environment has {running}.x. "
            "Retrain with the deployed version so scores are reproducible."
        )
    return OverheatModel(bundle)
