"""Tests for the Redis fast path (PLAN.md, Phase 4).

These fail until you write app/redis/reserve.lua and app/redis/release.lua.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.booking import SeatUnavailable
from app.booking.redis_strategy import (
    StoreNotReady,
    owner_token,
    redis_booking,
    sync_event_from_db,
)
from app.booking.service import create_hold
from app.config import settings
from app.db.models import Seat, SeatStatus
from app.db.session import SessionLocal
from app.orders.saga import pay_hold
from app.redis.client import redis_client
from tests.helpers import make_event, order_status, seat_status

pytestmark = pytest.mark.you_write


@pytest.fixture(autouse=True)
def _redis_strategy(monkeypatch):
    monkeypatch.setattr(settings, "booking_strategy", "redis")


async def _event(session, seats: int) -> tuple[int, list[int]]:
    event_id, seat_ids = await make_event(session, seats)
    await sync_event_from_db(session, event_id)
    return event_id, seat_ids


async def _reserve(event_id, seat_id=None, user="u1", ttl=120.0):
    hold_id = uuid.uuid4()
    try:
        seat = await redis_booking.reserve(
            event_id=event_id,
            seat_id=seat_id,
            user_id=user,
            hold_id=hold_id,
            expires_at=datetime.now(UTC) + timedelta(seconds=ttl),
        )
    except SeatUnavailable:
        return None
    return hold_id, seat


async def test_reserve_moves_a_seat_from_available_to_held(session):
    event_id, seat_ids = await _event(session, 3)

    hold_id, seat = await _reserve(event_id, seat_ids[0], "alice")

    assert seat == seat_ids[0]
    assert await redis_booking.counts(event_id) == {"available": 2, "held": 1, "sold": 0}
    hold = await redis_booking.get_hold(hold_id)
    assert hold.user_id == "alice" and hold.seat_id == seat and hold.event_id == event_id
    owner = await redis_client.hget(redis_booking.keys(event_id)[2], str(seat))
    assert owner == owner_token("alice", hold_id)


async def test_a_held_seat_cannot_be_reserved_again(session):
    event_id, (seat_id,) = await _event(session, 1)
    assert await _reserve(event_id, seat_id, "alice") is not None

    assert await _reserve(event_id, seat_id, "bob") is None
    assert await _reserve(event_id, None, "bob") is None
    assert await redis_booking.counts(event_id) == {"available": 0, "held": 1, "sold": 0}


async def test_200_concurrent_reserves_of_one_seat_exactly_one_wins(session):
    event_id, (seat_id,) = await _event(session, 1)

    results = await asyncio.gather(*(_reserve(event_id, seat_id, f"u{i}") for i in range(200)))

    assert sum(result is not None for result in results) == 1


async def test_200_concurrent_any_seat_reserves_fill_50_seats_once_each(session):
    event_id, seat_ids = await _event(session, 50)

    results = await asyncio.gather(*(_reserve(event_id, None, f"u{i}") for i in range(200)))

    seats = [result[1] for result in results if result is not None]
    assert sorted(seats) == sorted(seat_ids)


async def test_release_respects_the_owner(session):
    event_id, (seat_id,) = await _event(session, 1)
    hold_id, _ = await _reserve(event_id, seat_id, "alice")

    wrong = owner_token("bob", uuid.uuid4())
    assert not await redis_booking.release(event_id=event_id, seat_id=seat_id, owner=wrong)
    assert await redis_booking.counts(event_id) == {"available": 0, "held": 1, "sold": 0}

    right = owner_token("alice", hold_id)
    assert await redis_booking.release(event_id=event_id, seat_id=seat_id, owner=right)
    assert await redis_booking.counts(event_id) == {"available": 1, "held": 0, "sold": 0}
    assert not await redis_booking.release(event_id=event_id, seat_id=seat_id, owner=right)


async def test_reaper_releases_only_expired_holds(session):
    event_id, (seat_a, seat_b) = await _event(session, 2)
    await _reserve(event_id, seat_a, "alice", ttl=-1)
    await _reserve(event_id, seat_b, "bob", ttl=120)

    assert await redis_booking.expire_due(event_id) == 1

    assert await redis_booking.counts(event_id) == {"available": 1, "held": 1, "sold": 0}
    assert await redis_booking.sample_available(event_id) == [seat_a]


async def test_release_with_time_condition_spares_a_fresh_hold(session):
    event_id, (seat_id,) = await _event(session, 1)
    await _reserve(event_id, seat_id, "alice", ttl=120)
    now_ms = int(datetime.now(UTC).timestamp() * 1000)

    released = await redis_booking.release(
        event_id=event_id, seat_id=seat_id, expired_before_ms=now_ms
    )

    assert not released
    assert await redis_booking.counts(event_id) == {"available": 0, "held": 1, "sold": 0}


async def test_reserve_before_the_event_is_built_reports_not_ready(session):
    event_id, _ = await make_event(session, 1)  # no sync_event_from_db
    with pytest.raises(StoreNotReady):
        await redis_booking.reserve(
            event_id=event_id,
            seat_id=None,
            user_id="u1",
            hold_id=uuid.uuid4(),
            expires_at=datetime.now(UTC) + timedelta(seconds=60),
        )


async def test_hold_and_pay_writes_postgres_only_at_confirmation(session, payments):
    event_id, (seat_id,) = await _event(session, 1)

    async with SessionLocal() as s:
        hold = await create_hold(s, event_id=event_id, seat_id=None, user_id="alice")
    assert await seat_status(session, seat_id) == SeatStatus.AVAILABLE  # Postgres untouched

    async with SessionLocal() as s:
        result = await pay_hold(s, hold_id=hold.hold_id, user_id="alice", idempotency_key="k")

    assert result.status_code == 200
    assert await seat_status(session, seat_id) == SeatStatus.SOLD
    assert await order_status(session, hold.hold_id) == "CONFIRMED"
    assert await redis_booking.counts(event_id) == {"available": 0, "held": 0, "sold": 1}


async def test_flush_and_reconcile_keeps_sold_seats_sold(session, payments):
    """PLAN.md Phase 4 acceptance: lose Redis mid-sale, rebuild, stay correct."""
    event_id, seat_ids = await _event(session, 3)
    async with SessionLocal() as s:
        sold = await create_hold(s, event_id=event_id, seat_id=seat_ids[0], user_id="alice")
    async with SessionLocal() as s:
        await pay_hold(s, hold_id=sold.hold_id, user_id="alice", idempotency_key="k1")
    async with SessionLocal() as s:
        in_flight = await create_hold(s, event_id=event_id, seat_id=seat_ids[1], user_id="bob")

    await redis_client.flushdb()
    await sync_event_from_db(session, event_id)

    assert await redis_booking.counts(event_id) == {"available": 2, "held": 0, "sold": 1}
    assert await _reserve(event_id, seat_ids[0], "carol") is None

    # Bob's hold vanished with Redis. His payment attempt finds no hold.
    async with SessionLocal() as s:
        result = await pay_hold(s, hold_id=in_flight.hold_id, user_id="bob", idempotency_key="k2")
    assert result.status_code == 404
    assert len(payments.charges) == 1  # only Alice was ever charged


async def test_postgres_wins_when_redis_and_postgres_disagree(session, payments):
    """Redis thinks the seat is held by Alice; Postgres has already sold it."""
    event_id, (seat_id,) = await _event(session, 1)
    async with SessionLocal() as s:
        hold = await create_hold(s, event_id=event_id, seat_id=seat_id, user_id="alice")
    await session.execute(
        update(Seat).where(Seat.id == seat_id).values(status=SeatStatus.SOLD, held_by="other")
    )
    await session.commit()

    async with SessionLocal() as s:
        result = await pay_hold(s, hold_id=hold.hold_id, user_id="alice", idempotency_key="k")

    assert result.status_code == 409
    assert result.body["detail"] == "seat_lost_refunded"
    assert len(payments.refunds) == 1
    assert await order_status(session, hold.hold_id) == "CANCELLED"
