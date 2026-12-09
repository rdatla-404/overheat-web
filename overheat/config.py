"""Runtime configuration, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None else raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    model_path: Path = field(default_factory=lambda: Path(os.getenv("OVERHEAT_MODEL_PATH", ROOT / "models" / "overheat_model.joblib")))
    model_sha256: str | None = field(default_factory=lambda: os.getenv("OVERHEAT_MODEL_SHA256") or None)
    tickers_csv: Path = field(default_factory=lambda: Path(os.getenv("OVERHEAT_TICKERS_CSV", ROOT / "data" / "all_tickers.csv")))
    # "yahoo" for live data, "synthetic" for an offline demo with generated prices.
    provider: str = field(default_factory=lambda: os.getenv("OVERHEAT_PROVIDER", "yahoo").lower())
    cache_ttl_seconds: int = field(default_factory=lambda: int(os.getenv("OVERHEAT_CACHE_TTL", "900")))
    cache_max_entries: int = field(default_factory=lambda: int(os.getenv("OVERHEAT_CACHE_MAX", "256")))
    rate_limit_per_minute: int = field(default_factory=lambda: int(os.getenv("OVERHEAT_RATE_LIMIT", "30")))
    # Only trust X-Forwarded-For when running behind a proxy you control.
    trust_proxy: bool = field(default_factory=lambda: _bool("OVERHEAT_TRUST_PROXY", False))
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(o.strip() for o in os.getenv("OVERHEAT_CORS_ORIGINS", "").split(",") if o.strip())
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
