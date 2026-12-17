"""The BookingStrategy interface.

A strategy answers one question: how do we move a seat from AVAILABLE to HELD
when many requests want it at the same moment?

The caller (app/booking/service.py) opens the transaction, calls `reserve`,
inserts the PENDING order, and commits. A strategy never commits.
"""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import ClassVar

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Seat, SeatStatus


class SeatUnavailable(Exception):
    """The requested seat (or any seat) could not be reserved."""


class BookingStrategy(ABC):
    name: ClassVar[str]
    # False only for the naive strategy: the payment flow then skips its
    # ownership checks and row locks, so V1 stays honestly naive end to end.
    strict: ClassVar[bool] = True

    @abstractmethod
    async def reserve(
        self,
        session: AsyncSession,
        *,
        event_id: int,
        seat_id: int | None,
        user_id: str,
        expires_at: datetime,
    ) -> int:
        """Move one seat of `event_id` from AVAILABLE to HELD and return its id.

        seat_id is a specific seat, or None for "any available seat".
        On success the seat row has status=HELD, held_by=user_id and
        hold_expires_at=expires_at. Raise SeatUnavailable otherwise.
        Runs inside the caller's open transaction and must not commit.
        """

    async def confirm(self, session: AsyncSession, *, seat_id: int, user_id: str) -> bool:
        """HELD -> SOLD, only if this user still holds the seat. True on success."""
        result = await session.execute(
            update(Seat)
            .where(
                Seat.id == seat_id,
                Seat.status == SeatStatus.HELD,
                Seat.held_by == user_id,
            )
            .values(status=SeatStatus.SOLD, hold_expires_at=None, version=Seat.version + 1)
            .returning(Seat.id)
        )
        return result.scalar_one_or_none() is not None

    async def release(self, session: AsyncSession, *, seat_id: int, user_id: str) -> bool:
        """HELD -> AVAILABLE, only if this user still holds the seat. True on success."""
        result = await session.execute(
            update(Seat)
            .where(
                Seat.id == seat_id,
                Seat.status == SeatStatus.HELD,
                Seat.held_by == user_id,
            )
            .values(
                status=SeatStatus.AVAILABLE,
                held_by=None,
                hold_expires_at=None,
                version=Seat.version + 1,
            )
            .returning(Seat.id)
        )
        return result.scalar_one_or_none() is not None
