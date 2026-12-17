"""Waiting-room admission: let a fixed number of users through per tick.

Run exactly one worker. Two workers would still admit in the right order,
because each admission is one atomic script, but at twice the intended rate.
"""

import logging

from app.config import settings
from app.queue import waiting_room
from app.redis.client import redis_client

log = logging.getLogger(__name__)


async def admit_waiting_users() -> int:
    admitted = 0
    remaining = 0
    for event_id in await waiting_room.events_with_queues():
        admitted += len(await waiting_room.admit(event_id, settings.admit_per_second))
        remaining += await waiting_room.length(event_id)
    await redis_client.set(waiting_room.QUEUE_LENGTH_KEY, remaining)
    if admitted:
        log.info("admission: admitted %d, %d still waiting", admitted, remaining)
    return admitted
