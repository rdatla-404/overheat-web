import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from overheat.model import build_bundle, OverheatModel  # noqa: E402
from overheat.synthetic import synthetic_ohlcv  # noqa: E402
from overheat.train import ticker_panel  # noqa: E402


@pytest.fixture(scope="session")
def panel() -> pd.DataFrame:
    frames = [ticker_panel(f"T{i:02d}", synthetic_ohlcv(f"T{i:02d}", 8 * 252)["Close"], 21) for i in range(25)]
    return pd.concat(frames, ignore_index=True)


@pytest.fixture(scope="session")
def bundle(panel):
    meta = {"trained_on": "2026-01-01", "n_rows": len(panel), "n_tickers": 25, "synthetic": True}
    return build_bundle(panel, meta, seed=7)


@pytest.fixture(scope="session")
def model(bundle) -> OverheatModel:
    return OverheatModel(bundle)
