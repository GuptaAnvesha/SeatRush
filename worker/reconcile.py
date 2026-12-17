"""Reconciliation: rebuild Redis seat state from Postgres.

Postgres is the source of truth, so Redis can always be thrown away. The
worker calls `rebuild_missing` every couple of seconds; an event whose "ready"
marker is gone (Redis was flushed or restarted without persistence) is rebuilt.

On demand (PowerShell):
    docker compose run --rm api python -m worker.reconcile
    docker compose run --rm api python -m worker.reconcile --event 3
"""

import argparse
import asyncio
import logging

from sqlalchemy import select

from app.booking.redis_strategy import redis_booking, sync_event_from_db
from app.config import settings
from app.db.models import Event
from app.db.session import SessionLocal, engine
from app.redis.client import redis_client

log = logging.getLogger(__name__)


async def rebuild(event_id: int | None = None, only_missing: bool = False) -> int:
    async with SessionLocal() as session:
        if event_id is not None:
            event_ids = [event_id]
        else:
            event_ids = list((await session.scalars(select(Event.id))).all())
        rebuilt = 0
        for eid in event_ids:
            if only_missing and await redis_booking.is_ready(eid):
                continue
            await sync_event_from_db(session, eid)
            rebuilt += 1
    if rebuilt:
        log.info("reconcile: rebuilt redis state for %d event(s)", rebuilt)
    return rebuilt


async def rebuild_missing() -> int:
    if settings.booking_strategy != "redis":
        return 0
    return await rebuild(only_missing=True)


async def _main(event_id: int | None) -> None:
    count = await rebuild(event_id)
    await redis_client.aclose()
    await engine.dispose()
    print(f"rebuilt {count} event(s)")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="Rebuild Redis seat state from Postgres.")
    parser.add_argument("--event", type=int, default=None)
    asyncio.run(_main(parser.parse_args().event))
