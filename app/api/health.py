"""Liveness and readiness endpoints.

/healthz answers "is the process up?" and touches no dependency.
/readyz answers "can this replica serve traffic?" and checks Postgres and Redis.
"""

import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Response
from sqlalchemy import text

from app.db.session import engine
from app.redis.client import redis_client

router = APIRouter(tags=["health"])

CHECK_TIMEOUT_SECONDS = 2.0


async def _check_postgres() -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def _check_redis() -> None:
    await redis_client.ping()


CHECKS: dict[str, Callable[[], Awaitable[None]]] = {
    "postgres": _check_postgres,
    "redis": _check_redis,
}


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(response: Response) -> dict[str, object]:
    results: dict[str, str] = {}
    for name, check in CHECKS.items():
        try:
            await asyncio.wait_for(check(), timeout=CHECK_TIMEOUT_SECONDS)
            results[name] = "ok"
        except Exception as exc:  # any failure means "not ready"
            results[name] = f"error: {type(exc).__name__}"

    ready = all(value == "ok" for value in results.values())
    if not ready:
        response.status_code = 503
    return {"status": "ok" if ready else "unavailable", "checks": results}
