"""FastAPI application: JSON API plus the static web app.

Run:  uvicorn overheat.api:create_app --factory --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .analysis import build_analysis
from .config import Settings, get_settings
from .data import DataError, DataService, Provider, make_provider, normalize_ticker
from .directory import Directory
from .model import ModelError, OverheatModel, load_model

log = logging.getLogger("overheat.api")
WEB_DIR = Path(__file__).resolve().parent / "web"

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


class RateLimiter:
    """Sliding-window limiter, per client and bucket. In-memory: use an edge/Redis limiter for multi-worker deploys."""

    def __init__(self, per_minute: int):
        self.limit = per_minute
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, client: str, bucket: str, limit: int | None = None) -> bool:
        limit = limit or self.limit
        now = time.monotonic()
        with self._lock:
            hits = self._hits[(client, bucket)]
            while hits and now - hits[0] > 60:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            if len(self._hits) > 20_000:  # bound memory under address churn
                for key in [k for k, v in self._hits.items() if not v or now - v[-1] > 60]:
                    self._hits.pop(key, None)
            return True


def _client_ip(request: Request, trust_proxy: bool) -> str:
    if trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def create_app(
    settings: Settings | None = None,
    provider: Provider | None = None,
    model: OverheatModel | None = None,
    directory: Directory | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    provider = provider or make_provider(settings.provider)
    directory = directory or Directory(settings.tickers_csv)
    service = DataService(provider, ttl=settings.cache_ttl_seconds, max_entries=settings.cache_max_entries)
    limiter = RateLimiter(settings.rate_limit_per_minute)

    model_error: str | None = None
    if model is None:
        try:
            model = load_model(settings.model_path, settings.model_sha256)
        except ModelError as exc:
            model_error = str(exc)
            log.error("Model unavailable: %s", exc)

    # A model fitted to generated prices must never score real tickers.
    if model is not None and model.synthetic and provider.is_live:
        model_error = "The loaded model was trained on synthetic data and cannot score live market data. Train a real model."
        model = None

    app = FastAPI(title="Overheat Score", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.model = model
    app.state.model_error = model_error

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_methods=["GET"], allow_headers=[])

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(DataError)
    async def data_error_handler(_: Request, exc: DataError) -> JSONResponse:
        return JSONResponse({"error": {"code": type(exc).__name__, "message": str(exc)}}, status_code=exc.status_code)

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": f"HTTP{exc.status_code}", "message": str(exc.detail)}},
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        field = str(first.get("loc", ["request"])[-1])
        return JSONResponse({"error": {"code": "InvalidRequest", "message": f"{field}: {first.get('msg', 'invalid value')}"}}, status_code=422)

    def throttle(request: Request, bucket: str, limit: int | None = None) -> None:
        if not limiter.allow(_client_ip(request, settings.trust_proxy), bucket, limit):
            raise HTTPException(status_code=429, detail="Too many requests. Wait a minute and try again.", headers={"Retry-After": "60"})

    # ----------------------------------------------------------------- API
    @app.get("/api/health")
    def health() -> JSONResponse:
        ok = app.state.model is not None
        body = {
            "status": "ok" if ok else "degraded",
            "version": __version__,
            "model_loaded": ok,
            "model_error": app.state.model_error,
            "data_source": provider.name,
            "live_data": provider.is_live,
        }
        return JSONResponse(body, status_code=200 if ok else 503)

    @app.get("/api/model")
    def model_info() -> dict[str, Any]:
        if app.state.model is None:
            raise HTTPException(status_code=503, detail=app.state.model_error or "Model not loaded.")
        info = app.state.model.public_info()
        info["data_source"] = provider.name
        info["live_data"] = provider.is_live
        return info

    @app.get("/api/search")
    def search(request: Request, q: str = Query("", max_length=40)) -> dict[str, Any]:
        throttle(request, "search", limit=120)
        return {"results": directory.search(q)}

    @app.get("/api/analyze/{ticker}")
    def analyze(request: Request, ticker: str, years: int = Query(2, ge=1, le=5)) -> JSONResponse:
        throttle(request, "analyze")
        if app.state.model is None:
            raise HTTPException(status_code=503, detail=app.state.model_error or "Model not loaded.")
        symbol = normalize_ticker(ticker)
        started = time.perf_counter()
        history = service.get(symbol, years)
        payload = build_analysis(history, app.state.model, years, name=directory.name_of(symbol))
        log.info("analyze %s years=%d score=%s %.0fms", symbol, years, payload["score"]["value"], (time.perf_counter() - started) * 1000)
        return JSONResponse(payload, headers={"Cache-Control": "private, max-age=60"})

    # ----------------------------------------------------------------- web app
    index = WEB_DIR / "index.html"

    @app.get("/", include_in_schema=False)
    @app.get("/stock/{ticker}", include_in_schema=False)
    def spa(ticker: str | None = None) -> FileResponse:
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon() -> FileResponse:
        return FileResponse(WEB_DIR / "favicon.svg", media_type="image/svg+xml")

    app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")
    return app
