"""Shared request dependencies: session, user identity, rate limiting."""

import logging
import math
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.session import get_session
from app.metrics import RATE_LIMITED
from app.ratelimit import limiter

log = logging.getLogger(__name__)

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def current_user(x_user_id: Annotated[str | None, Header()] = None) -> str:
    """The only "auth" in this project: a user id header (PLAN.md, rule 6)."""
    if not x_user_id:
        raise HTTPException(status_code=401, detail="x_user_id_required")
    return x_user_id


User = Annotated[str, Depends(current_user)]


def client_ip(request: Request) -> str:
    if settings.trust_forwarded_for:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def limited_user(request: Request, user: User) -> str:
    """Identify the user and apply the per-user and per-IP token buckets."""
    if not settings.rate_limit_enabled:
        return user

    buckets = (
        (
            "user",
            f"rl:user:{user}",
            settings.rate_limit_user_capacity,
            settings.rate_limit_user_refill_per_second,
        ),
        (
            "ip",
            f"rl:ip:{client_ip(request)}",
            settings.rate_limit_ip_capacity,
            settings.rate_limit_ip_refill_per_second,
        ),
    )
    for scope, key, capacity, refill in buckets:
        try:
            allowed, retry_after_ms = await limiter.take(
                key, capacity=capacity, refill_per_second=refill
            )
        except RedisError:
            # Fail open: a broken limiter must not take the whole sale down.
            # This also covers token_bucket.lua not being written yet.
            log.warning("rate limiter unavailable, letting the request through", exc_info=True)
            return user
        if not allowed:
            RATE_LIMITED.labels(scope).inc()
            raise HTTPException(
                status_code=429,
                detail="rate_limited",
                headers={"Retry-After": str(max(1, math.ceil(retry_after_ms / 1000)))},
            )
    return user


LimitedUser = Annotated[str, Depends(limited_user)]
