"""Event creation, shared by POST /events and tools/seed.py."""

from datetime import UTC, datetime

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Event, Seat

CHUNK = 10_000


async def create_event(
    session: AsyncSession,
    name: str,
    seats: int,
    sale_starts_at: datetime | None = None,
) -> int:
    """Insert one event and `seats` AVAILABLE seats in a single transaction."""
    if seats <= 0:
        raise ValueError("seats must be positive")

    event = Event(name=name, capacity=seats, sale_starts_at=sale_starts_at or datetime.now(UTC))
    session.add(event)
    await session.flush()

    width = max(4, len(str(seats)))
    for start in range(1, seats + 1, CHUNK):
        stop = min(start + CHUNK, seats + 1)
        rows = [{"event_id": event.id, "label": f"S{n:0{width}d}"} for n in range(start, stop)]
        await session.execute(insert(Seat), rows)

    await session.commit()
    return event.id
