"""Create an event with N seats.

Usage (PowerShell):
    docker compose run --rm -T api python -m tools.seed --seats 100 --name "Demo"

Writes straight to Postgres in bulk so large seat counts stay fast. In Redis
mode it also builds the event's Redis state. Prints the new event id on stdout.
"""

import argparse
import asyncio

from app.booking.redis_strategy import sync_event_from_db
from app.config import settings
from app.db.session import SessionLocal, engine
from app.events import create_event as seed_event
from app.redis.client import redis_client

__all__ = ["seed_event"]


async def _main(name: str, seats: int) -> None:
    async with SessionLocal() as session:
        event_id = await seed_event(session, name, seats)
        if settings.booking_strategy == "redis":
            await sync_event_from_db(session, event_id)
    await redis_client.aclose()
    await engine.dispose()
    print(event_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create an event with N seats.")
    parser.add_argument("--seats", type=int, default=100)
    parser.add_argument("--name", default="Flash sale")
    args = parser.parse_args()
    asyncio.run(_main(args.name, args.seats))
