"""V2a: pessimistic locking with SELECT ... FOR UPDATE.

YOU-WRITE (PLAN.md, Phase 2). Implement `reserve`. Tests: tests/test_strategies.py.

Spec
----
Specific seat (seat_id is not None):
  1. SELECT the seat row FOR UPDATE, filtered by id and event_id.
  2. If there is no row, or its status is not AVAILABLE, raise SeatUnavailable.
  3. UPDATE it to HELD with held_by, hold_expires_at, and version + 1.
  4. Return the seat id.

Any seat (seat_id is None):
  1. SELECT one AVAILABLE seat of the event FOR UPDATE SKIP LOCKED, LIMIT 1.
  2. If there is no row, raise SeatUnavailable.
  3. UPDATE and return as above.

Rules
-----
- Do not commit or roll back. The caller owns the transaction.
- `confirm` and `release` are inherited from BookingStrategy. Leave them.

Hints (read only when stuck)
----------------------------
- SQLAlchemy: `select(Seat).where(...).with_for_update()`, and
  `.with_for_update(skip_locked=True)` for the any-seat case.
- Ask yourself what the second of two concurrent requests sees after it stops
  waiting for the lock. Does it see the status from before or after the first
  request committed? Why?
- Without SKIP LOCKED, what do 1,000 "any seat" requests all queue up behind?
"""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.booking.base import BookingStrategy


class PessimisticStrategy(BookingStrategy):
    name = "pessimistic"

    async def reserve(
        self,
        session: AsyncSession,
        *,
        event_id: int,
        seat_id: int | None,
        user_id: str,
        expires_at: datetime,
    ) -> int:
        raise NotImplementedError("YOU-WRITE: app/booking/pessimistic.py")
