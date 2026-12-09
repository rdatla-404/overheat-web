"""Company-name and ticker lookup from the bundled NASDAQ/NYSE/AMEX directory."""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from .data import TICKER_RE

_CLEAN_SUFFIX = re.compile(r"\s+(Common Stock|Class [A-Z] Common Stock|Ordinary Shares?|American Depositary Shares?).*$", re.I)


class Directory:
    def __init__(self, path: Path):
        self._rows: list[dict[str, str]] = []
        if not Path(path).exists():
            return
        # keep_default_na: the real ticker "NA" must not be read as a missing value.
        df = pd.read_csv(path, keep_default_na=False, dtype=str)
        for rec in df.to_dict("records"):
            symbol = rec.get("symbol", "").strip().upper().replace("/", "-")
            if not TICKER_RE.match(symbol):  # skips preferred shares like 'ABR^D' that Yahoo spells differently
                continue
            name = _CLEAN_SUFFIX.sub("", rec.get("name", "")).strip()
            self._rows.append({"symbol": symbol, "name": name, "exchange": rec.get("exchange", ""), "sector": rec.get("sector", "")})
        self._by_symbol = {r["symbol"]: r for r in self._rows}

    def __len__(self) -> int:
        return len(self._rows)

    def name_of(self, symbol: str) -> str | None:
        row = getattr(self, "_by_symbol", {}).get(symbol.upper())
        return row["name"] if row else None

    def search(self, query: str, limit: int = 8) -> list[dict[str, str]]:
        q = query.strip().lower()
        if not q:
            return []
        exact, prefix, name_prefix, contains = [], [], [], []
        for r in self._rows:
            sym, name = r["symbol"].lower(), r["name"].lower()
            if sym == q:
                exact.append(r)
            elif sym.startswith(q):
                prefix.append(r)
            elif name.startswith(q):
                name_prefix.append(r)
            elif q in name:
                contains.append(r)
        return (exact + prefix + name_prefix + contains)[:limit]
