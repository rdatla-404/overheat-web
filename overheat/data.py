"""Market-data access: validation, quality checks, caching.

The scoring code never talks to a data vendor directly; it asks a provider for
daily bars. Swap `YahooProvider` for a licensed vendor by implementing `fetch`.

NOTE: yfinance is an unofficial scraper of Yahoo's public pages. It is fine for
research and a personal project, but Yahoo's terms do not permit redistributing
that data in a commercial product, and it can break or rate-limit without notice.
Use a licensed vendor (Polygon, Tiingo, IEX Cloud, etc.) before charging anyone.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import pandas as pd

from .features import MIN_HISTORY
from .synthetic import synthetic_ohlcv

log = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")
TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,11}$")
STALE_AFTER_DAYS = 5
BIG_MOVE = 0.40


class DataError(Exception):
    status_code = 502


class InvalidTicker(DataError):
    status_code = 422


class TickerNotFound(DataError):
    status_code = 404


class InsufficientHistory(DataError):
    status_code = 422


class DataUnavailable(DataError):
    status_code = 503


def normalize_ticker(raw: str) -> str:
    ticker = (raw or "").strip().upper()
    if not TICKER_RE.match(ticker):
        raise InvalidTicker("Tickers use letters, digits, '.' and '-' only (up to 12 characters).")
    return ticker


class Provider(Protocol):
    name: str
    is_live: bool

    def fetch(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame: ...


class YahooProvider:
    name = "Yahoo Finance"
    is_live = True

    def __init__(self, retries: int = 3, backoff: float = 1.5):
        self.retries = retries
        self.backoff = backoff

    def fetch(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        import yfinance as yf  # imported lazily so the module loads without the dependency

        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                df = yf.Ticker(ticker).history(start=start, end=end, auto_adjust=True, actions=False, timeout=15)
                if df is None or df.empty:
                    raise TickerNotFound(f"No price history found for '{ticker}'.")
                return df
            except TickerNotFound:
                raise
            except Exception as exc:  # noqa: BLE001 - vendor errors are varied
                last_error = exc
                if attempt < self.retries:
                    time.sleep(self.backoff * 2 ** (attempt - 1))
        raise DataUnavailable(f"The data provider failed after {self.retries} attempts ({last_error}).")


class SyntheticProvider:
    name = "Synthetic demo data"
    is_live = False

    def fetch(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        df = synthetic_ohlcv(ticker, n_days=1800)
        return df[(df.index >= pd.Timestamp(start)) & (df.index <= pd.Timestamp(end))]


def clean_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Normalise a vendor frame: tz-naive dates, sorted, unique, positive finite closes."""
    df = df.copy()
    if isinstance(df.index, pd.DatetimeIndex) and df.index.tz is not None:
        df.index = df.index.tz_localize(None)
    df.index = pd.DatetimeIndex(df.index).normalize()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[pd.to_numeric(df["Close"], errors="coerce").notna()]
    df["Close"] = df["Close"].astype(float)
    df = df[(df["Close"] > 0) & df["Close"].map(lambda v: v == v and abs(v) != float("inf"))]
    return df


def drop_provisional_bar(df: pd.DataFrame, now: datetime | None = None) -> tuple[pd.DataFrame, bool]:
    """Drop today's bar while the US market is open: it is not a final close."""
    now = now or datetime.now(NY)
    if len(df) and df.index[-1].date() == now.date() and now.weekday() < 5 and now.time() < dtime(16, 15):
        return df.iloc[:-1], True
    return df, False


def quality_report(df: pd.DataFrame, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(NY)
    warnings: list[str] = []
    age_days = (now.date() - df.index[-1].date()).days
    stale = age_days > STALE_AFTER_DAYS
    if stale:
        warnings.append(f"Latest price is {age_days} days old. The ticker may be halted, delisted, or the feed is behind.")
    moves = df["Close"].pct_change().abs()
    for day, move in moves[moves > BIG_MOVE].items():
        warnings.append(f"One-day move of {move:.0%} on {day.date()}. Check for a data error or corporate action.")
    gaps = df.index.to_series().diff().dt.days
    if gaps.max() and gaps.max() > 10:
        warnings.append(f"Price history has a gap of {int(gaps.max())} days.")
    return {
        "bars": int(len(df)),
        "first_date": str(df.index[0].date()),
        "last_date": str(df.index[-1].date()),
        "age_days": int(age_days),
        "stale": bool(stale),
        "adjusted": True,
        "warnings": warnings[:5],
    }


@dataclass
class PriceHistory:
    ticker: str
    frame: pd.DataFrame
    quality: dict[str, Any]
    source: str
    live: bool


class _TTLCache:
    def __init__(self, ttl: int, max_entries: int):
        self.ttl, self.max = ttl, max_entries
        self._data: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Any, allow_stale: bool = False) -> Any | None:
        with self._lock:
            item = self._data.get(key)
            if not item:
                return None
            stamp, value = item
            if allow_stale or time.monotonic() - stamp <= self.ttl:
                self._data.move_to_end(key)
                return value
            return None

    def set(self, key: Any, value: Any) -> None:
        with self._lock:
            self._data[key] = (time.monotonic(), value)
            self._data.move_to_end(key)
            while len(self._data) > self.max:
                self._data.popitem(last=False)


class DataService:
    """Fetch -> clean -> validate -> cache. One in-flight request per ticker."""

    def __init__(self, provider: Provider, ttl: int = 900, max_entries: int = 256):
        self.provider = provider
        self._cache = _TTLCache(ttl, max_entries)
        self._locks: dict[Any, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _lock_for(self, key: Any) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    def get(self, raw_ticker: str, years: int) -> PriceHistory:
        ticker = normalize_ticker(raw_ticker)
        key = (ticker, years)
        hit = self._cache.get(key)
        if hit is not None:
            return hit

        with self._lock_for(key):
            hit = self._cache.get(key)
            if hit is not None:
                return hit
            try:
                history = self._load(ticker, years)
            except DataUnavailable:
                stale = self._cache.get(key, allow_stale=True)
                if stale is None:
                    raise
                log.warning("Serving stale data for %s after provider failure", ticker)
                stale.quality["warnings"] = ["Live refresh failed; showing the last successful download."] + stale.quality["warnings"]
                return stale
            self._cache.set(key, history)
            return history

    def _load(self, ticker: str, years: int) -> PriceHistory:
        # Extra year+ of history is the warm-up the 252-day features need.
        start = datetime.now() - timedelta(days=int(365.25 * (years + 1.3)))
        end = datetime.now() + timedelta(days=1)
        raw = self.provider.fetch(ticker, start, end)
        df = clean_ohlcv(raw)
        if df.empty:
            raise TickerNotFound(f"No price history found for '{ticker}'.")
        provisional = False
        if self.provider.is_live:
            df, provisional = drop_provisional_bar(df)
        if len(df) <= MIN_HISTORY:
            raise InsufficientHistory(
                f"'{ticker}' has {len(df)} trading days of history; at least {MIN_HISTORY + 1} are needed for every indicator."
            )
        quality = quality_report(df)
        if provisional:
            quality["warnings"].insert(0, "Today's session is still open, so the latest bar was excluded. Scores use the last completed close.")
        return PriceHistory(ticker, df, quality, self.provider.name, self.provider.is_live)


def make_provider(name: str) -> Provider:
    if name == "synthetic":
        return SyntheticProvider()
    if name == "yahoo":
        return YahooProvider()
    raise ValueError(f"Unknown OVERHEAT_PROVIDER '{name}'. Use 'yahoo' or 'synthetic'.")
