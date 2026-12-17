from sqlalchemy import select

from app.db.models import Outbox, Seat, SeatStatus
from app.redis.client import redis_client
from tests.helpers import make_event, make_hold, order_status, seat_status
from worker.outbox import STREAM, publish_outbox
from worker.reaper import reap_database_holds


async def test_reaper_releases_expired_holds_and_expires_their_orders(session):
    _, (expired_seat, live_seat) = await make_event(session, 2)
    expired_hold = await make_hold(session, expired_seat, "a", ttl_seconds=-5)
    live_hold = await make_hold(session, live_seat, "b", ttl_seconds=120)

    assert await reap_database_holds() == 1

    assert await seat_status(session, expired_seat) == SeatStatus.AVAILABLE
    assert await order_status(session, expired_hold) == "EXPIRED"
    held_by = (
        await session.execute(select(Seat.held_by).where(Seat.id == expired_seat))
    ).scalar_one()
    assert held_by is None

    assert await seat_status(session, live_seat) == SeatStatus.HELD
    assert await order_status(session, live_hold) == "PENDING"


async def test_reaper_is_idempotent(session):
    _, (seat_id,) = await make_event(session, 1)
    await make_hold(session, seat_id, ttl_seconds=-5)

    assert await reap_database_holds() == 1
    assert await reap_database_holds() == 0


async def test_outbox_rows_are_published_once_and_in_order(session):
    session.add_all([Outbox(type="order.confirmed", payload={"n": n}) for n in range(3)])
    await session.commit()

    assert await publish_outbox() == 3
    assert await publish_outbox() == 0

    messages = await redis_client.xrange(STREAM)
    assert [fields["payload"] for _, fields in messages] == ['{"n": 0}', '{"n": 1}', '{"n": 2}']
    unpublished = list(
        await session.scalars(select(Outbox.id).where(Outbox.published_at.is_(None)))
    )
    assert unpublished == []
