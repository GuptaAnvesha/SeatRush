"""V1: read, check in Python, then write. No locks, no versioning.

This strategy is wrong on purpose. Two requests can both read AVAILABLE before
either writes, and both then believe they hold the seat. Keep it runnable: the
measured difference from V2 and V3 is the point of the project.
"""

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.booking.base import BookingStrategy, SeatUnavailable
from app.db.models import Seat, SeatStatus


class NaiveStrategy(BookingStrategy):
    name = "naive"
    strict = False

    async def reserve(
        self,
        session: AsyncSession,
        *,
        event_id: int,
        seat_id: int | None,
        user_id: str,
        expires_at: datetime,
    ) -> int:
        query = select(Seat.id, Seat.status).where(Seat.event_id == event_id)
        if seat_id is not None:
            query = query.where(Seat.id == seat_id)
        else:
            query = query.where(Seat.status == SeatStatus.AVAILABLE).order_by(Seat.id).limit(1)

        row = (await session.execute(query)).first()
        if row is None or row.status != SeatStatus.AVAILABLE:
            raise SeatUnavailable()

        # The check above and the write below are separate statements. Anything
        # can happen in between.
        await session.execute(
            update(Seat)
            .where(Seat.id == row.id)
            .values(status=SeatStatus.HELD, held_by=user_id, hold_expires_at=expires_at)
        )
        return row.id

    async def confirm(self, session: AsyncSession, *, seat_id: int, user_id: str) -> bool:
        # No ownership check: "the order is pending, so sell the seat".
        await session.execute(
            update(Seat)
            .where(Seat.id == seat_id)
            .values(status=SeatStatus.SOLD, held_by=user_id, hold_expires_at=None)
        )
        return True
