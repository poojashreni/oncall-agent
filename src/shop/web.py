"""What every shop service shares: health checks, request logs and calls to other services."""

import logging
import time
from collections.abc import Callable
from typing import Annotated, Any

import httpx
from fastapi import FastAPI, HTTPException, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from shop.store import DatabaseUnavailable

log = logging.getLogger("shop")

CALL_TIMEOUT_SECONDS = 2.0
MAX_ID = 2**31 - 1  # largest value of a Postgres integer column

Id = Annotated[int, Path(ge=1, le=MAX_ID)]


class NewOrder(BaseModel):
    product_id: int = Field(ge=1, le=MAX_ID)
    quantity: int = Field(ge=1, le=100)


def new_app(service: str, ready: Callable[[], None] | None = None, lifespan=None) -> FastAPI:
    app = FastAPI(title=service, lifespan=lifespan)

    @app.get("/healthz")
    def healthz():
        """Is the process alive? Must not depend on anything else."""
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz():
        """Can this service do its job right now?"""
        if ready:
            ready()
        return {"status": "ready"}

    @app.exception_handler(DatabaseUnavailable)
    def database_unavailable(request: Request, error: DatabaseUnavailable):
        log.error("database unavailable: %s", error)
        return JSONResponse({"detail": "database unavailable"}, status_code=503)

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            if request.url.path not in ("/healthz", "/readyz"):
                ms = (time.perf_counter() - start) * 1000
                log.info("%s %s -> %d in %.0f ms", request.method, request.url.path, status, ms)

    return app


def service_client(base_url: str) -> httpx.Client:
    return httpx.Client(base_url=base_url, timeout=CALL_TIMEOUT_SECONDS)


def call(client: httpx.Client, service: str, method: str, path: str, **kwargs) -> Any:
    """Call another service. 404 and 422 are passed on; any other failure becomes a 502."""
    try:
        response = client.request(method, path, **kwargs)
    except httpx.HTTPError as error:
        log.error("call to %s failed: %s: %s", service, type(error).__name__, error)
        raise HTTPException(502, f"{service} is not available") from error
    if response.status_code in (404, 422):
        raise HTTPException(response.status_code, "not found or not valid")
    if response.is_error:
        log.error("call to %s failed: it answered %d", service, response.status_code)
        raise HTTPException(502, f"{service} is not available")
    return response.json()
