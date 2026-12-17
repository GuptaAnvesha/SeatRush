"""V2c: one atomic conditional UPDATE.

YOU-WRITE (PLAN.md, Phase 2). Implement `reserve`. Tests: tests/test_strategies.py.

Spec
----
Specific seat (seat_id is not None), in a single statement:

    UPDATE seats
       SET status = 'HELD', held_by = :user, hold_expires_at = :expires,
           version = version + 1
     WHERE id = :id AND event_id = :event AND status = 'AVAILABLE'
 RETURNING id

  If no row comes back, raise SeatUnavailable. Otherwise return the id.

Any seat (seat_id is None), still a single statement: the same UPDATE, but the
id comes from a subquery that picks one AVAILABLE seat of the event with
FOR UPDATE SKIP LOCKED and LIMIT 1.

Rules
-----
- No SELECT followed by a separate UPDATE. The check and the write must be the
  same statement; that is the whole idea.
- Do not commit or roll back. The caller owns the transaction.
- `confirm` and `release` are inherited from BookingStrategy. Leave them.

Hints (read only when stuck)
----------------------------
- `update(Seat).where(...).values(...).returning(Seat.id)`.
- For the subquery: `select(Seat.id).where(...).limit(1)
  .with_for_update(skip_locked=True).scalar_subquery()`, used as
  `Seat.id == subquery`.
- Two of these UPDATEs hit the same row. The second one blocks on the row lock.
  When it wakes up, Postgres re-evaluates its WHERE clause against the newest
  committed row. What does `status = 'AVAILABLE'` evaluate to then?
"""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.booking.base import BookingStrategy


class ConditionalStrategy(BookingStrategy):
    name = "conditional"

    async def reserve(
        self,
        session: AsyncSession,
        *,
        event_id: int,
        seat_id: int | None,
        user_id: str,
        expires_at: datetime,
    ) -> int:
        raise NotImplementedError("YOU-WRITE: app/booking/conditional.py")
