"""Python wrapper around token_bucket.lua."""

from pathlib import Path

from app.redis.client import redis_client

_script = redis_client.register_script(
    (Path(__file__).resolve().parent / "token_bucket.lua").read_text(encoding="utf-8")
)


async def take(
    key: str, *, capacity: int, refill_per_second: float, cost: int = 1
) -> tuple[bool, int]:
    """Try to take `cost` tokens. Returns (allowed, retry_after_ms)."""
    allowed, retry_after_ms = await _script(keys=[key], args=[capacity, refill_per_second, cost])
    return bool(allowed), int(retry_after_ms)
