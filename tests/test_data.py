from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from overheat import data as D
from overheat.synthetic import synthetic_ohlcv


class FakeProvider:
    name, is_live = "Fake", False

    def __init__(self, frame=None, error=None):
        self.frame, self.error, self.calls = frame, error, 0

    def fetch(self, ticker, start, end):
        self.calls += 1
        if self.error:
            raise self.error
        return self.frame if self.frame is not None else synthetic_ohlcv(ticker, 900)


def test_ticker_validation():
    assert D.normalize_ticker(" brk-b ") == "BRK-B"
    for bad in ["", "A" * 13, "NV DA", "$AAPL", "../etc", "AAPL;DROP", "<script>"]:
        with pytest.raises(D.InvalidTicker):
            D.normalize_ticker(bad)


def test_clean_ohlcv_normalises_timezone_duplicates_and_bad_prices():
    idx = pd.DatetimeIndex(["2024-01-03 09:30", "2024-01-02 09:30", "2024-01-02 15:00", "2024-01-04 09:30", "2024-01-05 09:30"], tz="America/New_York")
    df = pd.DataFrame({"Close": [10, 9, 9.5, -1, float("nan")]}, index=idx)
    out = D.clean_ohlcv(df)
    assert out.index.tz is None and out.index.is_monotonic_increasing and out.index.is_unique
    assert list(out["Close"]) == [9.5, 10.0]


def test_provisional_bar_dropped_only_while_market_open():
    ny = D.NY
    df = pd.DataFrame({"Close": [1.0, 2.0]}, index=pd.to_datetime(["2026-12-03", "2026-12-04"]))  # Fri 4 Dec 2026
    open_, flag = D.drop_provisional_bar(df, datetime(2026, 12, 4, 11, 0, tzinfo=ny))
    assert flag and len(open_) == 1
    closed, flag = D.drop_provisional_bar(df, datetime(2026, 12, 4, 17, 0, tzinfo=ny))
    assert not flag and len(closed) == 2
    weekend, flag = D.drop_provisional_bar(df, datetime(2026, 12, 5, 11, 0, tzinfo=ny))
    assert not flag and len(weekend) == 2


def test_quality_report_flags_staleness_and_suspicious_moves():
    idx = pd.bdate_range("2026-01-01", periods=30)
    close = np.full(30, 100.0)
    close[15:] = 200.0  # +100% in a day
    rep = D.quality_report(pd.DataFrame({"Close": close}, index=idx), now=datetime(2026, 6, 1, tzinfo=D.NY))
    assert rep["stale"] and rep["age_days"] > 5
    assert any("One-day move" in w for w in rep["warnings"]) and any("old" in w for w in rep["warnings"])


def test_service_caches_and_single_fetches():
    p = FakeProvider()
    svc = D.DataService(p, ttl=60)
    a, b = svc.get("abc", 2), svc.get("ABC", 2)
    assert a is b and p.calls == 1


def test_service_serves_stale_data_when_refresh_fails():
    p = FakeProvider()
    svc = D.DataService(p, ttl=0)  # always expired
    svc.get("ABC", 2)
    p.error = D.DataUnavailable("boom")
    stale = svc.get("ABC", 2)
    assert "Live refresh failed" in stale.quality["warnings"][0]


def test_service_errors():
    with pytest.raises(D.TickerNotFound):
        D.DataService(FakeProvider(frame=pd.DataFrame({"Close": []}, index=pd.DatetimeIndex([])))).get("ZZZ", 2)
    with pytest.raises(D.InsufficientHistory):
        D.DataService(FakeProvider(frame=synthetic_ohlcv("NEW", 100))).get("NEW", 2)
    with pytest.raises(D.DataUnavailable):
        D.DataService(FakeProvider(error=D.DataUnavailable("down"))).get("ABC", 2)


class _FakeYF:
    """Stands in for yfinance.Ticker so the retry/empty-result logic runs without a network."""

    def __init__(self, outcomes):
        self.outcomes, self.calls = list(outcomes), 0

    def __call__(self, ticker):
        outer = self

        class T:
            def history(self, **kwargs):
                # Reject any keyword the real yfinance would not accept, so vendor API drift fails here.
                import inspect
                from yfinance.scrapers.history import PriceHistory

                inspect.signature(PriceHistory.history).bind(None, **kwargs)
                outer.calls += 1
                result = outer.outcomes.pop(0)
                if isinstance(result, Exception):
                    raise result
                return result

        return T()


def test_yahoo_provider_retries_then_succeeds(monkeypatch):
    import yfinance

    fake = _FakeYF([RuntimeError("429"), RuntimeError("timeout"), synthetic_ohlcv("ABC", 300)])
    monkeypatch.setattr(yfinance, "Ticker", fake)
    df = D.YahooProvider(retries=3, backoff=0).fetch("ABC", datetime(2024, 1, 1), datetime(2026, 1, 1))
    assert fake.calls == 3 and len(df) == 300


def test_yahoo_provider_gives_up_and_reports_unavailable(monkeypatch):
    import yfinance

    fake = _FakeYF([RuntimeError("down")] * 3)
    monkeypatch.setattr(yfinance, "Ticker", fake)
    with pytest.raises(D.DataUnavailable):
        D.YahooProvider(retries=3, backoff=0).fetch("ABC", datetime(2024, 1, 1), datetime(2026, 1, 1))
    assert fake.calls == 3


def test_yahoo_provider_empty_frame_means_unknown_ticker_without_retrying(monkeypatch):
    import yfinance

    fake = _FakeYF([pd.DataFrame()])
    monkeypatch.setattr(yfinance, "Ticker", fake)
    with pytest.raises(D.TickerNotFound):
        D.YahooProvider(retries=3, backoff=0).fetch("NOPE", datetime(2024, 1, 1), datetime(2026, 1, 1))
    assert fake.calls == 1
