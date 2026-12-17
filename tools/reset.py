"""Wipe all data between benchmark runs.

Usage (PowerShell):
    docker compose run --rm -T api python -m tools.reset --strategy conditional
    docker compose run --rm -T api python -m tools.reset --strategy naive

Truncates every table and flushes the Redis database.

It also sets the safety-net index (docs/adr/0002). For the naive strategy the
partial unique index on confirmed orders is DROPPED, so that V1 can show its
overselling. For every other strategy the index is (re)created.
"""

import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import settings
from app.db.models import SAFETY_NET_INDEX, Base
from app.db.session import engine
from app.redis.client import redis_client

_CREATE = (
    f"CREATE UNIQUE INDEX IF NOT EXISTS {SAFETY_NET_INDEX} "
    "ON orders (seat_id) WHERE status = 'CONFIRMED'"
)
_DROP = f"DROP INDEX IF EXISTS {SAFETY_NET_INDEX}"


async def set_safety_net(conn: AsyncConnection, enabled: bool) -> None:
    await conn.execute(text(_CREATE if enabled else _DROP))


async def reset(strategy: str, flush_redis: bool = True) -> None:
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        await set_safety_net(conn, enabled=strategy != "naive")
    if flush_redis:
        await redis_client.flushdb()


async def _main(strategy: str) -> None:
    await reset(strategy)
    await redis_client.aclose()
    await engine.dispose()
    net = "DROPPED (V1 may oversell)" if strategy == "naive" else "in place"
    print(f"reset done; strategy={strategy}; safety-net index {net}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Wipe all SeatRush data.")
    parser.add_argument("--strategy", default=settings.booking_strategy)
    asyncio.run(_main(parser.parse_args().strategy))
