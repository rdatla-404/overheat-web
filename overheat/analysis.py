"""Turn a price history + a trained model into the JSON the web app renders."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from .data import PriceHistory
from .features import FEATURE_NAMES, compute_feature_frame, moving_averages
from .model import DIRECTIONAL, GATE_CAP, GATE_MIN_ELEVATED, OverheatModel, band_for

TRAJECTORY_DAYS = 60

FEATURE_META: dict[str, dict[str, Any]] = {
    "rsi": {
        "label": "RSI (14-day)",
        "unit": "",
        "decimals": 1,
        "definition": "Momentum oscillator from 0 to 100. Above 70 is conventionally called overbought.",
    },
    "ma_ratio": {
        "label": "Price vs 200-day average",
        "unit": "%",
        "decimals": 1,
        "definition": "How far the latest close sits above (+) or below (-) its 200-day simple moving average.",
    },
    "accel": {
        "label": "Acceleration",
        "unit": " pts",
        "decimals": 1,
        "definition": "Return over the last 30 trading days minus the return over the 30 days before that.",
    },
    "volatility": {
        "label": "Volatility",
        "unit": "%",
        "decimals": 1,
        "definition": "Annualised standard deviation of daily returns over the last 90 trading days.",
    },
    "max_drawdown": {
        "label": "Worst drop, past year",
        "unit": "%",
        "decimals": 1,
        "definition": "Largest peak-to-trough decline inside the last 252 trading days.",
    },
}


def _num(x: Any, nd: int = 4) -> float | None:
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else round(f, nd)


def _series(values: pd.Series, nd: int) -> list[float | None]:
    return [_num(v, nd) for v in values.to_numpy()]


def _considerations(band_id: str, gate: bool, rarity: float, price: float, ma200: float | None) -> list[str]:
    ext = f"{(price / ma200 - 1) * 100:+.1f}%" if ma200 else None
    out: list[str] = []
    if not gate and rarity >= 90:
        out.append(
            "This stock's recent behaviour is unusual, but in the downward direction: weak momentum and a price below its "
            "trend. The Overheat Score measures upside heat only, so it stays low here. Rare is not the same as overheated."
        )
        return out
    if band_id == "cool":
        out.append("Momentum and extension are in an ordinary range for this stock's recent history.")
        out.append("A low score says nothing about valuation. A stock can look calm and still be expensive, or fall for reasons these five indicators cannot see.")
    elif band_id == "warm":
        out.append("Momentum or extension is above the historical median. That is common for any stock in an uptrend.")
        out.append("Nothing here is unusual enough to be a warning on its own. Watch whether the readings keep climbing.")
    else:
        out.append(
            "Momentum, extension and acceleration sit in the upper tail of the reference history"
            + (f", and the price is {ext} versus its 200-day average." if ext else ".")
        )
        out.append("Historically, readings like this were followed by a wide range of outcomes, from further gains to sharp pullbacks. The table in the history section shows the spread.")
        out.append("Position size usually matters more than any indicator. A holding that has grown to dominate a portfolio adds risk whatever its score is.")
        out.append("Investors commonly manage this with rebalancing to target weights, scaling in or out gradually, or predefined exit levels. What fits depends on your goals, taxes and time horizon.")
        if ma200:
            out.append(f"Prices do not have to return to the 200-day average (${ma200:,.2f}); strong trends can persist for months.")
    return out


def build_analysis(
    history: PriceHistory,
    model: OverheatModel,
    years: int,
    name: str | None = None,
) -> dict[str, Any]:
    close = history.frame["Close"]
    feats = compute_feature_frame(close)
    scored = model.score(feats)
    mas = moving_averages(close)

    last = feats.index[-1]
    last_feats, last_scored = feats.loc[last], scored.loc[last]
    if last_scored[["score", "rarity", "direction"]].isna().any():
        raise ValueError("Not enough clean history to score this ticker.")

    score_val = float(last_scored["score"])
    gate = bool(last_scored["gate"])
    elevated = int(last_scored["elevated"])
    band = band_for(score_val)

    features = []
    for fid in FEATURE_NAMES:
        meta = FEATURE_META[fid]
        raw = float(last_feats[fid])
        shown = (raw - 1.0) * 100.0 if fid == "ma_ratio" else raw
        pct = float(last_scored[f"pct_{fid}"])
        features.append(
            {
                "id": fid,
                "label": meta["label"],
                "value": _num(shown, 2),
                "decimals": meta["decimals"],
                "unit": meta["unit"],
                "signed": fid in ("ma_ratio", "accel"),
                "percentile": _num(pct, 1),
                "directional": fid in DIRECTIONAL,
                "above_median": bool(pct > 50.0) if fid in DIRECTIONAL else None,
                "definition": meta["definition"],
            }
        )

    window_start = last - pd.Timedelta(days=int(365.25 * years))
    view = feats.index >= window_start
    idx = feats.index[view]
    series = {
        "dates": [str(d.date()) for d in idx],
        "close": _series(close[view], 4),
        "ma50": _series(mas["ma50"][view], 4),
        "ma200": _series(mas["ma200"][view], 4),
        "rsi": _series(feats["rsi"][view], 2),
        "score": _series(scored["score"][view], 1),
    }

    tail = feats.tail(TRAJECTORY_DAYS)
    tail_scores = scored["score"].tail(TRAJECTORY_DAYS)
    trajectory = [
        {
            "date": str(d.date()),
            "rsi": _num(r.rsi, 2),
            "ext": _num((r.ma_ratio - 1.0) * 100.0, 2),
            "accel": _num(r.accel, 2),
            "score": _num(s, 1),
        }
        for (d, r), s in zip(tail.iterrows(), tail_scores)
    ]

    price = float(close.iloc[-1])
    ma200_now = _num(mas["ma200"].iloc[-1], 4)
    prev = float(close.iloc[-2]) if len(close) > 1 else price

    return {
        "ticker": history.ticker,
        "name": name,
        "years": years,
        "asof": str(last.date()),
        "price": _num(price, 2),
        "day_change_pct": _num((price / prev - 1.0) * 100.0, 2),
        "data_source": history.source,
        "live_data": history.live,
        "data_quality": history.quality,
        "score": {
            "value": _num(score_val, 1),
            "band": band,
            "rarity": _num(last_scored["rarity"], 1),
            "direction": _num(last_scored["direction"], 1),
            "gate_passed": gate,
            "elevated_count": elevated,
            "gate_needs": GATE_MIN_ELEVATED,
            "gate_cap": GATE_CAP,
            "capped": bool(not gate),
        },
        "features": features,
        "series": series,
        "trajectory": trajectory,
        "point": {
            "rsi": _num(last_feats["rsi"], 2),
            "ext": _num((last_feats["ma_ratio"] - 1.0) * 100.0, 2),
            "accel": _num(last_feats["accel"], 2),
            "score": _num(score_val, 1),
        },
        "calibration": model.calibration_for(band["id"]),
        "considerations": _considerations(band["id"], gate, float(last_scored["rarity"]), price, ma200_now),
        "model": {
            "trained_on": model.meta.get("trained_on"),
            "synthetic": model.synthetic,
            "n_rows": model.meta.get("n_rows"),
            "n_tickers": model.meta.get("n_tickers"),
        },
    }
