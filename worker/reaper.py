"""Hold reaper: gives expired holds back.

Database strategies keep holds as seat rows in HELD; the Redis strategy keeps
them in a sorted set. Both reapers are safe to run at any time and from more
than one process: each release is a single conditional statement or script.
"""

import logging

from sqlalchemy import select, text

from app.booking.redis_strategy import redis_booking
from app.config import settings
from app.db.models import Event
from app.db.session import SessionLocal

log = logging.getLogger(__name__)

# One statement: release the seats, then expire their pending orders.
# Locks are taken seat first, order second (see app/orders/saga.py).
# PENDING -> EXPIRED is legal by construction, so this bypasses the Python
# state machine on purpose: doing it row by row would be far slower.
_RELEASE_EXPIRED = text(
    """
    WITH released AS (
        UPDATE seats
           SET status = 'AVAILABLE', held_by = NULL, hold_expires_at = NULL,
               version = version + 1
         WHERE status = 'HELD' AND hold_expires_at < now()
     RETURNING id
    )
    UPDATE orders
       SET status = 'EXPIRED'
     WHERE status = 'PENDING' AND seat_id IN (SELECT id FROM released)
    RETURNING id
    """
)

# Pending orders with no live hold and no payment in flight. In Redis mode an
# order is created at payment time, so a failed payment leaves one behind.
_EXPIRE_ORPHANS = text(
    """
    UPDATE orders o
       SET status = 'EXPIRED'
     WHERE o.status = 'PENDING'
       AND o.created_at < now() - make_interval(secs => :age)
       AND NOT EXISTS (SELECT 1 FROM payments p
                        WHERE p.order_id = o.id AND p.status = 'INITIATED')
       AND NOT EXISTS (SELECT 1 FROM seats s
                        WHERE s.id = o.seat_id AND s.status = 'HELD'
                          AND s.held_by = o.user_id)
    RETURNING o.id
    """
)


async def reap_database_holds() -> int:
    async with SessionLocal() as session, session.begin():
        expired = (await session.execute(_RELEASE_EXPIRED)).all()
        orphans = (
            await session.execute(_EXPIRE_ORPHANS, {"age": float(settings.hold_ttl_seconds * 2)})
        ).all()
    count = len(expired) + len(orphans)
    if count:
        log.info("reaper: expired %d orders", count)
    return count


async def reap_redis_holds() -> int:
    if settings.booking_strategy != "redis":
        return 0
    async with SessionLocal() as session:
        event_ids = (await session.scalars(select(Event.id))).all()
    released = 0
    for event_id in event_ids:
        released += await redis_booking.expire_due(event_id)
    if released:
        log.info("reaper: released %d redis holds", released)
    return released
