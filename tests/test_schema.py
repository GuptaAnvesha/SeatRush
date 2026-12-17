import uuid
from datetime import UTC, datetime

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

from app.db.models import Base, Event, Order, OrderStatus, Seat
from app.db.session import engine
from tests.helpers import make_event


async def test_migrations_match_models():
    """The migrated schema and the SQLAlchemy models must not drift apart."""

    def diff(sync_conn):
        return compare_metadata(MigrationContext.configure(sync_conn), Base.metadata)

    async with engine.connect() as conn:
        assert await conn.run_sync(diff) == []


async def test_seat_status_check_rejects_unknown_value(session):
    event = Event(name="e", capacity=1, sale_starts_at=datetime.now(UTC))
    session.add(event)
    await session.flush()

    session.add(Seat(event_id=event.id, label="S1", status="BOGUS"))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_seat_label_is_unique_per_event(session):
    event = Event(name="e", capacity=2, sale_starts_at=datetime.now(UTC))
    session.add(event)
    await session.flush()

    session.add_all([Seat(event_id=event.id, label="S1"), Seat(event_id=event.id, label="S1")])
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_safety_net_refuses_second_confirmed_order(session):
    """The partial unique index is the last line of defence against overselling."""
    _, (seat_id,) = await make_event(session, 1)

    session.add(Order(id=uuid.uuid4(), user_id="a", seat_id=seat_id, status=OrderStatus.CONFIRMED))
    await session.commit()

    session.add(Order(id=uuid.uuid4(), user_id="b", seat_id=seat_id, status=OrderStatus.CONFIRMED))
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()


async def test_safety_net_allows_many_non_confirmed_orders(session):
    _, (seat_id,) = await make_event(session, 1)
    for status in (OrderStatus.PENDING, OrderStatus.EXPIRED, OrderStatus.CANCELLED):
        session.add(Order(id=uuid.uuid4(), user_id="a", seat_id=seat_id, status=status))
        session.add(Order(id=uuid.uuid4(), user_id="b", seat_id=seat_id, status=status))
    await session.commit()
