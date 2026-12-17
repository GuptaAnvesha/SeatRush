"""V2b: optimistic locking with a version column and retry on conflict.

YOU-WRITE (PLAN.md, Phase 2). Implement `reserve`. Tests: tests/test_strategies.py.

Spec
----
Repeat up to `settings.optimistic_max_retries` times:
  1. SELECT a candidate seat's id, status and version. No lock.
     - Specific seat: by id and event_id.
     - Any seat: one AVAILABLE seat of the event.
  2. If there is no row, or the status is not AVAILABLE, raise SeatUnavailable.
  3. UPDATE that seat to HELD (held_by, hold_expires_at, version + 1)
     WHERE id = :id AND version = :version_you_read.
  4. If exactly one row was updated, return the seat id.
  5. Otherwise someone else changed the row first. Go back to step 1.
If every attempt conflicts, raise SeatUnavailable.

Rules
-----
- Do not commit or roll back. The caller owns the transaction.
- `confirm` and `release` are inherited from BookingStrategy. Leave them.

Hints (read only when stuck)
----------------------------
- `result.rowcount`, or `.returning(Seat.id)`, tells you whether the UPDATE
  matched a row.
- For the any-seat case, think about which seat each of 1,000 concurrent
  requests picks in step 1 if you always ORDER BY id LIMIT 1. How could you
  spread them out so they do not all conflict on the same row?
- On a retry inside the same READ COMMITTED transaction, does the new SELECT
  see the other request's committed change?
"""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.booking.base import BookingStrategy


class OptimisticStrategy(BookingStrategy):
    name = "optimistic"

    async def reserve(
        self,
        session: AsyncSession,
        *,
        event_id: int,
        seat_id: int | None,
        user_id: str,
        expires_at: datetime,
    ) -> int:
        raise NotImplementedError("YOU-WRITE: app/booking/optimistic.py")
