"""FastAPI application entry point.

The app keeps no business state in memory: everything lives in Postgres or
Redis, so any replica can serve any request.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.api import events, health, holds, metrics, orders, queue
from app.config import settings
from app.db.session import engine
from app.metrics import DEPENDENCY_ERRORS
from app.middleware import LoadShedMiddleware
from app.orders import saga
from app.redis.client import redis_client


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    # uvicorn stops accepting connections and waits for in-flight requests
    # (--timeout-graceful-shutdown) before this runs.
    await saga.payment_client.aclose()
    await redis_client.aclose()
    await engine.dispose()


app = FastAPI(title="SeatRush", lifespan=lifespan)
app.add_middleware(LoadShedMiddleware, max_concurrency=settings.max_concurrency)

for module in (health, events, holds, orders, queue, metrics):
    app.include_router(module.router)


def _unavailable(dependency: str, detail: str) -> JSONResponse:
    DEPENDENCY_ERRORS.labels(dependency).inc()
    return JSONResponse({"detail": detail}, status_code=503, headers={"Retry-After": "1"})


@app.exception_handler(PoolTimeoutError)
async def pool_exhausted(_: Request, __: PoolTimeoutError) -> JSONResponse:
    """No database connection became free within db_pool_timeout."""
    return _unavailable("db_pool", "db_pool_exhausted")


@app.exception_handler(DBAPIError)
async def database_error(_: Request, exc: DBAPIError) -> JSONResponse:
    if exc.connection_invalidated or type(exc).__name__ in ("OperationalError", "InterfaceError"):
        return _unavailable("postgres", "database_unavailable")
    raise exc


@app.exception_handler(TimeoutError)
async def timed_out(_: Request, __: TimeoutError) -> JSONResponse:
    """A statement exceeded db_command_timeout (for example, Postgres is paused)."""
    return _unavailable("postgres", "database_timeout")


@app.exception_handler(RedisError)
async def redis_error(_: Request, __: RedisError) -> JSONResponse:
    return _unavailable("redis", "redis_unavailable")
