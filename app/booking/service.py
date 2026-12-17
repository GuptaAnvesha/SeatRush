"""Creating a hold, for whichever strategy is selected.

Database strategies: a hold is a seat row in HELD plus a PENDING order. The
hold id is the order id.

Redis strategy: a hold exists only in Redis. The hold id is a fresh UUID that
becomes the order id when the hold is paid.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.booking import get_strategy
from app.booking.redis_strategy import redis_booking
from app.config import settings
from app.db.models import Order, OrderStatus


@dataclass(frozen=True)
class HoldInfo:
    hold_id: uuid.UUID
    event_id: int
    seat_id: int
    user_id: str
    expires_at: datetime


async def create_hold(
    session: AsyncSession, *, event_id: int, seat_id: int | None, user_id: str
) -> HoldInfo:
    """Reserve a seat. Raises SeatUnavailable, or StoreNotReady in Redis mode."""
    expires_at = datetime.now(UTC) + timedelta(seconds=settings.hold_ttl_seconds)
    hold_id = uuid.uuid4()

    if settings.booking_strategy == "redis":
        reserved = await redis_booking.reserve(
            event_id=event_id,
            seat_id=seat_id,
            user_id=user_id,
            hold_id=hold_id,
            expires_at=expires_at,
        )
        return HoldInfo(hold_id, event_id, reserved, user_id, expires_at)

    strategy = get_strategy()
    async with session.begin():
        reserved = await strategy.reserve(
            session,
            event_id=event_id,
            seat_id=seat_id,
            user_id=user_id,
            expires_at=expires_at,
        )
        session.add(
            Order(id=hold_id, user_id=user_id, seat_id=reserved, status=OrderStatus.PENDING)
        )
    return HoldInfo(hold_id, event_id, reserved, user_id, expires_at)
