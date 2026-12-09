"""Train the model.   python -m overheat.train [--synthetic]

Builds a panel of feature snapshots across a ticker universe, fits the Isolation
Forest, calibrates the score against what happened next, runs a time-split
out-of-sample check, and writes models/overheat_model.joblib (+ .json summary).
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import sklearn

from .config import get_settings
from .data import YahooProvider, clean_ohlcv
from .features import FEATURE_NAMES, MIN_HISTORY, compute_feature_frame, forward_outcomes
from .model import HORIZON_DAYS, ModelError, build_bundle, save_bundle
from .synthetic import synthetic_ohlcv, synthetic_universe

log = logging.getLogger("overheat.train")

# Large, liquid names across sectors. This is a *current* universe, so it carries survivorship
# bias: companies that were delisted or collapsed are absent. See README, "Limitations".
DEFAULT_UNIVERSE = [
    "AAPL", "MSFT", "GOOGL", "AMZN", "META", "NVDA", "TSLA", "AMD", "CRM", "ADBE",
    "ORCL", "CSCO", "INTC", "AVGO", "NFLX", "SHOP", "UBER", "PLTR", "SNOW", "NOW",
    "JPM", "BAC", "WFC", "GS", "MS", "V", "MA", "AXP", "BLK", "SCHW",
    "JNJ", "UNH", "PFE", "MRK", "ABBV", "LLY", "TMO", "ABT", "CVS", "BMY",
    "WMT", "PG", "KO", "PEP", "COST", "HD", "MCD", "NKE", "DIS", "SBUX",
    "XOM", "CVX", "CAT", "BA", "GE", "HON", "UPS", "LMT", "DE", "MMM",
    "XLU", "XLV", "XLP",
]

DEFAULT_YEARS = 12
DEFAULT_STEP_DAYS = 21
MAX_SKIP_FRACTION = 0.20


def ticker_panel(ticker: str, close: pd.Series, step_days: int) -> pd.DataFrame:
    feats = compute_feature_frame(close)
    rows = feats.join(forward_outcomes(close, HORIZON_DAYS)).dropna(subset=FEATURE_NAMES).iloc[::step_days].copy()
    rows["ticker"] = ticker
    rows["date"] = rows.index
    return rows.reset_index(drop=True)


def fetch_close(ticker: str, years: int, synthetic: bool, provider: YahooProvider | None) -> pd.Series | None:
    if synthetic:
        return synthetic_ohlcv(ticker, n_days=int(years * 252))["Close"]
    start = datetime.now() - timedelta(days=int(365.25 * years))
    try:
        df = clean_ohlcv(provider.fetch(ticker, start, datetime.now() + timedelta(days=1)))  # type: ignore[union-attr]
    except Exception as exc:  # noqa: BLE001
        log.warning("Skipping %s: %s", ticker, exc)
        return None
    return df["Close"] if len(df) > MIN_HISTORY + HORIZON_DAYS else None


def build_panel(tickers: list[str], years: int, step_days: int, synthetic: bool) -> tuple[pd.DataFrame, list[str]]:
    provider = None if synthetic else YahooProvider()
    frames, used = [], []
    for i, ticker in enumerate(tickers, 1):
        close = fetch_close(ticker, years, synthetic, provider)
        if close is None:
            continue
        frame = ticker_panel(ticker, close, step_days)
        frames.append(frame)
        used.append(ticker)
        log.info("[%d/%d] %s: %d snapshots", i, len(tickers), ticker, len(frame))
        if not synthetic:
            time.sleep(0.3)  # be polite to the vendor
    skipped = len(tickers) - len(used)
    if tickers and skipped / len(tickers) > MAX_SKIP_FRACTION:
        log.warning("%d of %d tickers were skipped; the reference universe is thinner than intended.", skipped, len(tickers))
    if not frames:
        raise ModelError("No ticker produced usable history. Check network access and the ticker list.")
    return pd.concat(frames, ignore_index=True), used


def print_report(bundle: dict) -> None:
    meta, cal, oos = bundle["meta"], bundle.get("calibration"), bundle.get("oos")
    print(f"\nTrained {meta['trained_on']}: {meta['n_rows']:,} snapshots, {meta['n_tickers']} tickers, "
          f"{meta['date_start']} to {meta['date_end']}{'  [SYNTHETIC DATA]' if meta['synthetic'] else ''}")
    if cal:
        b = cal["baseline"]
        print(f"\nWhat followed each band over {cal['horizon_days']} trading days "
              f"(baseline n={b['n']:,}, median {b['median_return']:+.1%}, P(drop>=15%)={b['p_drawdown']:.0%})")
        print(f"{'band':<10}{'n':>7}{'median':>9}{'p10':>9}{'p90':>9}{'P(-15%)':>10}")
        for r in cal["bands"]:
            if r["n"]:
                print(f"{r['label']:<10}{r['n']:>7,}{r['median_return']:>9.1%}{r['p10_return']:>9.1%}"
                      f"{r['p90_return']:>9.1%}{r['p_drawdown']:>10.0%}")
    if oos:
        print(f"\nOut-of-sample ({oos['test_from']} onward, trained to {oos['train_until']}): "
              f"{oos['share_ge_90']:.1%} of snapshots scored >= 90 (expect about 10% minus the gate)")
        if "auc_drawdown" in oos:
            print(f"  AUC for a >=15% drop within {HORIZON_DAYS} days: {oos['auc_drawdown']:.3f} "
                  f"(0.5 = no skill; base rate {oos['base_rate_drawdown']:.0%})")
            print(f"  Rank correlation with forward return: {oos['spearman_forward_return']:+.3f}")
    else:
        print("\nOut-of-sample check skipped: not enough history.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train the Overheat Score model.")
    parser.add_argument("--years", type=int, default=DEFAULT_YEARS, help="years of history per ticker")
    parser.add_argument("--step-days", type=int, default=DEFAULT_STEP_DAYS, help="trading days between snapshots")
    parser.add_argument("--tickers-file", type=Path, help="text file with one ticker per line")
    parser.add_argument("--synthetic", action="store_true", help="train on generated prices (offline demo only)")
    parser.add_argument("--out", type=Path, default=None, help="output path (default: OVERHEAT_MODEL_PATH)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--skip-oos", action="store_true", help="skip the out-of-sample check")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    out = args.out or get_settings().model_path

    if args.synthetic:
        tickers = synthetic_universe()
    elif args.tickers_file:
        tickers = [t.strip().upper() for t in args.tickers_file.read_text().split() if t.strip()]
    else:
        tickers = DEFAULT_UNIVERSE

    try:
        panel, used = build_panel(tickers, args.years, args.step_days, args.synthetic)
        meta = {
            "trained_on": datetime.now().strftime("%Y-%m-%d"),
            "n_rows": int(len(panel)),
            "n_tickers": len(used),
            "universe": used,
            "years": args.years,
            "step_days": args.step_days,
            "horizon_days": HORIZON_DAYS,
            "date_start": str(pd.to_datetime(panel["date"]).min().date()),
            "date_end": str(pd.to_datetime(panel["date"]).max().date()),
            "synthetic": bool(args.synthetic),
            "seed": args.seed,
            "sklearn_version": sklearn.__version__,
            "data_source": "synthetic" if args.synthetic else "Yahoo Finance (adjusted closes)",
        }
        bundle = build_bundle(panel, meta, seed=args.seed, run_oos=not args.skip_oos)
        save_bundle(bundle, out)
    except ModelError as exc:
        log.error("%s", exc)
        return 1

    print_report(bundle)
    print(f"\nSaved {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
