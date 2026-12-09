# Overheat Score

Type a stock ticker and see how stretched its price is compared with its own history. The answer is a score from 0 to 100, the evidence behind it, and how similar past readings turned out.

Overheat Score ranks how unusual and one-sided a stock's recent behavior is. It is not a crash predictor and not investment advice.

## Status: read this first

- The code and tests were built and run against **synthetic data only**. The build environment could not reach Yahoo Finance, so a model trained on real prices, a live fetch, and real out-of-sample numbers have **not** been produced.
- Expect the real out-of-sample check (`python -m overheat.train`) to show weak or no predictive power for drawdowns. The score measures unusualness, not crash risk. Read the printed calibration table and AUC before you describe the score to anyone as predictive.
- `yfinance` is an unofficial scraper. Yahoo's terms restrict commercial redistribution. Switch to a licensed data vendor before you charge for this or expose it to the public at scale.

## Quickstart (demo, no internet needed)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m overheat.train --synthetic
OVERHEAT_PROVIDER=synthetic uvicorn overheat.api:create_app --factory
```

Open http://127.0.0.1:8000 and try `BUBL`, `CRSH` or `CALM`. A model trained on synthetic data is refused when the live provider is selected.

## Real data

```bash
python -m overheat.train          # ~60 tickers, 12 years; takes several minutes
uvicorn overheat.api:create_app --factory
```

Train in the same environment (same scikit-learn minor version) that will serve the model. A mismatch makes the server refuse to start rather than load a model that could behave differently. The trainer writes `models/overheat_model.joblib` plus a `.json` sidecar with its SHA-256; set `OVERHEAT_MODEL_SHA256` to pin it. The file is a pickle, so load only files you produced.

## Docker

```bash
docker build -t overheat .
docker run --rm -p 8000:8000 -v "$PWD/models:/app/models" overheat
```

The container is healthy only after a model is mounted and loads.

## Configuration

See `.env.example`. All variables start with `OVERHEAT_`: `PROVIDER`, `MODEL_PATH`, `MODEL_SHA256`, `TICKERS_CSV`, `CACHE_TTL`, `CACHE_MAX`, `RATE_LIMIT`, `TRUST_PROXY`, `CORS_ORIGINS`.

The cache and rate limiter live in each worker's memory. With N workers a client can make up to N times the configured rate. Use a shared limiter (Redis, or your reverse proxy) before scaling out.

## API

| Route | Purpose |
|---|---|
| `GET /api/health` | 200 when the model is loaded, 503 otherwise |
| `GET /api/model` | Training date, universe, calibration, out-of-sample result |
| `GET /api/search?q=` | Ticker and company-name search |
| `GET /api/analyze/{ticker}?years=1..5` | Full analysis payload |

Errors always look like `{"error": {"code": "...", "message": "..."}}`.

## How the score works

1. Five features are computed from daily prices: RSI (Wilder), price relative to the 200-day average, 90-day volatility, momentum acceleration, and 1-year max drawdown.
2. An Isolation Forest measures how rare the combination is.
3. Three features have a direction (RSI, distance above the 200-day average, acceleration). Their percentile ranks give a heat value.
4. Rarity and heat are combined, then converted to a percentile among reference snapshots, so 80 means "hotter than about 80% of the history this model saw."
5. Gate: if fewer than two directional features are above their median, the score is capped at 15. This stops a rare but cold stock (for example, a crash) from reading as overheated.

Bands: Cool, Warm, Hot, Very hot, Extreme. The calibration table shows what happened in the 126 trading days after past readings in each band.

## What changed from v1

- Streamlit removed. FastAPI backend with a plain JavaScript front end and WebGL visuals; no public retrain button.
- RSI edge cases (flat or one-way prices) fixed; features vectorized and shared by training and scoring.
- The `contamination` setting had no effect on `score_samples`; the score no longer depends on it.
- Rare-but-cold stocks no longer score as overheated (the gate).
- Scores are percentile ranks with calibration and a time-split out-of-sample check, not a fixed rescaling.
- The incomplete intraday bar is dropped; data-quality warnings are shown.
- Directive "reduce your position" advice replaced with neutral, educational considerations.
- Input validation, rate limiting, security headers, uniform errors, caching with stale-on-error, model checksum and version checks.
- Band names changed from HEALTHY...CRITICAL to Cool...Extreme.

## Known limitations

- Survivorship bias: the default universe is today's large companies.
- Calibration is in-sample; the out-of-sample check helps but is one split.
- Snapshots are 21 days apart but outcomes span 126 days, so neighbors overlap and effective sample size is smaller than the row count.
- Adjusted prices come from the data vendor and can be revised.

## Tests

```bash
python -m pytest -q
```

## License

See `LICENSE`.
