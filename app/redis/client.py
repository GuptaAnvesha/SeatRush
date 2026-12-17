"""Shared async Redis client. Connections are opened lazily on first use."""

import redis.asyncio as aioredis

from app.config import settings

redis_client: aioredis.Redis = aioredis.from_url(settings.redis_url, decode_responses=True)
