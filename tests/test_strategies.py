"""Concurrency tests for the three YOU-WRITE strategies (PLAN.md, Phase 2).

These fail with NotImplementedError until you write:
    app/booking/pessimistic.py
    app/booking/optimistic.py
    app/booking/conditional.py

Run one strategy at a time while you work on it:
    docker compose run --rm api pytest tests/test_strategies.py -k conditional
"""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from app.booking import SeatUnavailable
from app.booking.service import create_hold
from app.config import settings
from app.db.models import Order, Seat, SeatStatus
from app.db.session import SessionLocal
from tests.helpers import make_event

pytestmark = pytest.mark.you_write

STRATEGIES = ["pessimistic", "optimistic", "conditional"]


@pytest.fixture(params=STRATEGIES)
def strategy(request, monkeypatch) -> str:
    monkeypatch.setattr(settings, "booking_strategy", request.param)
    return request.param


async def _attempt(event_id: int, seat_id: int | None, user_id: str):
    """One buyer with their own session, like one HTTP request."""
    async with SessionLocal() as session:
        try:
            return await create_hold(session, event_id=event_id, seat_id=seat_id, user_id=user_id)
        except SeatUnavailable:
            return None


async def test_single_hold_marks_the_seat(strategy, session):
    event_id, (seat_id,) = await make_event(session, 1)

    hold = await _attempt(event_id, seat_id, "alice")

    assert hold is not None and hold.seat_id == seat_id
    seat = (await session.execute(select(Seat).where(Seat.id == seat_id))).scalar_one()
    assert seat.status == SeatStatus.HELD
    assert seat.held_by == "alice"
    assert seat.hold_expires_at > datetime.now(UTC)
    assert seat.version == 1


async def test_200_requests_for_one_seat_exactly_one_wins(strategy, session):
    event_id, (seat_id,) = await make_event(session, 1)

    results = await asyncio.gather(*(_attempt(event_id, seat_id, f"u{i}") for i in range(200)))

    winners = [hold for hold in results if hold is not None]
    assert len(winners) == 1
    orders = (
        await session.execute(
            select(func.count()).select_from(Order).where(Order.seat_id == seat_id)
        )
    ).scalar_one()
    assert orders == 1
    held_by = (await session.execute(select(Seat.held_by).where(Seat.id == seat_id))).scalar_one()
    assert held_by == winners[0].user_id


async def test_200_requests_for_any_of_50_seats_sell_each_seat_once(strategy, session):
    event_id, seat_ids = await make_event(session, 50)

    results = await asyncio.gather(*(_attempt(event_id, None, f"u{i}") for i in range(200)))

    won = [hold.seat_id for hold in results if hold is not None]
    assert len(won) == len(set(won)), "a seat was handed to two buyers"
    assert set(won) <= set(seat_ids)
    # Pessimistic and conditional must fill every seat. Optimistic may give up
    # on a few buyers after its retries, but must never double-book.
    if strategy != "optimistic":
        assert len(won) == 50


async def test_held_seat_is_unavailable(strategy, session):
    event_id, (seat_id,) = await make_event(session, 1)
    assert await _attempt(event_id, seat_id, "alice") is not None

    assert await _attempt(event_id, seat_id, "bob") is None
    assert await _attempt(event_id, None, "bob") is None


async def test_seat_of_another_event_is_unavailable(strategy, session):
    event_a, _ = await make_event(session, 1)
    _, (seat_b,) = await make_event(session, 1)

    assert await _attempt(event_a, seat_b, "alice") is None
