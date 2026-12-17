"""Worker process: every background loop in one place.

Run: python -m worker.main

Each loop is independent. An exception in one tick is logged and the loop
carries on, so a Redis restart or a paused Postgres only delays the work.
"""

import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable

from app.config import settings
from app.db.session import engine
from app.orders import saga
from app.redis.client import redis_client
from worker.admission import admit_waiting_users
from worker.outbox import publish_outbox
from worker.payments import recover_payments
from worker.reaper import reap_database_holds, reap_redis_holds
from worker.reconcile import rebuild_missing

log = logging.getLogger("worker")


async def _every(
    name: str, interval: float, job: Callable[[], Awaitable[object]], stop: asyncio.Event
) -> None:
    while not stop.is_set():
        try:
            await job()
        except Exception:
            log.exception("%s failed; retrying in %.1fs", name, interval)
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows event loops; the container is Linux
            pass

    jobs: list[tuple[str, float, Callable[[], Awaitable[object]]]] = [
        ("reconcile", 2.0, rebuild_missing),
        ("reaper-db", settings.reaper_interval_seconds, reap_database_holds),
        ("reaper-redis", settings.reaper_interval_seconds, reap_redis_holds),
        ("outbox", settings.outbox_interval_seconds, publish_outbox),
        ("payments", settings.payment_recovery_interval_seconds, recover_payments),
        ("admission", 1.0, admit_waiting_users),
    ]
    log.info("worker started (strategy=%s)", settings.booking_strategy)
    tasks = [asyncio.create_task(_every(name, interval, job, stop)) for name, interval, job in jobs]
    await stop.wait()
    log.info("worker stopping")
    await asyncio.gather(*tasks)

    await saga.payment_client.aclose()
    await redis_client.aclose()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
