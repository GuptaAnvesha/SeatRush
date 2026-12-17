"""Outbox publisher.

The saga writes an outbox row in the same transaction that confirms an order,
so "the order is confirmed" and "an event about it exists" are one atomic fact.
This loop delivers those rows to a Redis stream afterwards.

Delivery is at-least-once: if the worker dies after XADD but before the commit
that sets published_at, the row is published again. Consumers must deduplicate
on the outbox id, which is included in every message.
"""

import json
import logging
from datetime import UTC, datetime

from sqlalchemy import select

from app.db.models import Outbox
from app.db.session import SessionLocal
from app.redis.client import redis_client

log = logging.getLogger(__name__)

STREAM = "stream:orders"
BATCH = 100


async def publish_outbox() -> int:
    async with SessionLocal() as session, session.begin():
        rows = (
            await session.scalars(
                select(Outbox)
                .where(Outbox.published_at.is_(None))
                .order_by(Outbox.id)
                .limit(BATCH)
                # SKIP LOCKED lets several publishers run without blocking
                # each other or sending the same row twice at the same time.
                .with_for_update(skip_locked=True)
            )
        ).all()
        for row in rows:
            await redis_client.xadd(
                STREAM,
                {"outbox_id": str(row.id), "type": row.type, "payload": json.dumps(row.payload)},
                maxlen=100_000,
                approximate=True,
            )
            row.published_at = datetime.now(UTC)
    if rows:
        log.info("outbox: published %d events", len(rows))
    return len(rows)
