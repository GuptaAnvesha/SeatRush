"""Virtual waiting room.

Users join a per-event queue in Redis. The worker admits a fixed number per
second, first come first served. An admitted user who polls /queue/status gets
a signed token, and POST /holds requires that token.

The crowd waits in a cheap Redis sorted set, and only the admitted trickle
reaches the booking path and the database.
"""

from pathlib import Path

from app.config import settings
from app.queue.token import issue_token
from app.redis.client import redis_client

_DIR = Path(__file__).resolve().parent
_join = redis_client.register_script((_DIR / "join.lua").read_text(encoding="utf-8"))
_admit = redis_client.register_script((_DIR / "admit.lua").read_text(encoding="utf-8"))

QUEUES_KEY = "queues"
QUEUE_LENGTH_KEY = "stats:queue_length"


def queue_key(event_id: int) -> str:
    return f"queue:{event_id}"


def admitted_prefix(event_id: int) -> str:
    return f"admitted:{event_id}:"


async def join(event_id: int, user_id: str) -> int:
    """Join the queue (or keep the existing place). Returns the 1-based position."""
    key = queue_key(event_id)
    rank = await _join(keys=[key, f"{key}:seq", QUEUES_KEY], args=[user_id, event_id])
    return int(rank) + 1


async def status(event_id: int, user_id: str) -> dict:
    if await redis_client.exists(admitted_prefix(event_id) + user_id):
        return {
            "state": "admitted",
            "token": issue_token(user_id, event_id),
            "expires_in": settings.admission_token_ttl_seconds,
        }
    rank = await redis_client.zrank(queue_key(event_id), user_id)
    if rank is None:
        return {"state": "not_in_queue"}
    return {"state": "waiting", "position": int(rank) + 1}


async def admit(event_id: int, count: int) -> list[str]:
    """Admit the next `count` users. Returns them in the order they joined."""
    if count <= 0:
        return []
    return await _admit(
        keys=[queue_key(event_id)],
        args=[count, settings.admission_window_seconds, admitted_prefix(event_id)],
    )


async def length(event_id: int) -> int:
    return int(await redis_client.zcard(queue_key(event_id)))


async def events_with_queues() -> list[int]:
    return [int(e) for e in await redis_client.smembers(QUEUES_KEY)]
