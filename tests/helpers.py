"""Helpers for arranging database state directly, without going through a strategy."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Order, OrderStatus, Seat, SeatStatus
from app.events import create_event


async def make_event(session: AsyncSession, seats: int = 1) -> tuple[int, list[int]]:
    """Create an event. Returns (event_id, seat_ids)."""
    event_id = await create_event(session, "Test event", seats)
    seat_ids = list(
        await session.scalars(select(Seat.id).where(Seat.event_id == event_id).order_by(Seat.id))
    )
    await session.commit()
    return event_id, seat_ids


async def make_hold(
    session: AsyncSession, seat_id: int, user_id: str = "u1", ttl_seconds: float = 120
) -> uuid.UUID:
    """Put a seat in HELD for `user_id` with a PENDING order. Returns the hold id."""
    hold_id = uuid.uuid4()
    await session.execute(
        update(Seat)
        .where(Seat.id == seat_id)
        .values(
            status=SeatStatus.HELD,
            held_by=user_id,
            hold_expires_at=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
        )
    )
    session.add(Order(id=hold_id, user_id=user_id, seat_id=seat_id, status=OrderStatus.PENDING))
    await session.commit()
    return hold_id


async def seat_status(session: AsyncSession, seat_id: int) -> str:
    return (await session.execute(select(Seat.status).where(Seat.id == seat_id))).scalar_one()


async def order_status(session: AsyncSession, order_id: uuid.UUID) -> str:
    return (await session.execute(select(Order.status).where(Order.id == order_id))).scalar_one()
