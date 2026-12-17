import pytest
from sqlalchemy import func, select

from app.db.models import Event, Seat, SeatStatus
from tools.seed import seed_event


async def test_seed_creates_event_with_n_available_seats(session):
    event_id = await seed_event(session, "Test event", 250)

    event = await session.get(Event, event_id)
    assert event.capacity == 250

    rows = await session.execute(
        select(Seat.status, func.count(), func.count(Seat.label.distinct()))
        .where(Seat.event_id == event_id)
        .group_by(Seat.status)
    )
    assert rows.all() == [(SeatStatus.AVAILABLE, 250, 250)]


async def test_seed_rejects_zero_seats(session):
    with pytest.raises(ValueError):
        await seed_event(session, "Empty", 0)
