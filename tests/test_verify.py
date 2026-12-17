import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app.db.models import Order, OrderStatus, Payment, PaymentStatus, Seat, SeatStatus
from app.db.session import engine
from tests.helpers import make_event
from tools.reset import set_safety_net
from tools.verify import run_checks


async def _violations(only=None, grace=10.0) -> dict[str, int]:
    async with engine.connect() as conn:
        results = await run_checks(conn, only, grace)
    return {name: len(rows) for name, rows in results.items()}


async def test_clean_database_passes_everything(session):
    await make_event(session, 3)
    assert await _violations() == {"I1": 0, "I2": 0, "I3": 0, "I4": 0, "I5": 0}


async def test_oversold_seat_is_reported_as_i1(session):
    """What V1 produces. Needs the safety-net index dropped, as tools/reset.py does."""
    _, (seat_id,) = await make_event(session, 1)
    async with engine.begin() as conn:
        await set_safety_net(conn, enabled=False)
    try:
        for user in ("a", "b"):
            session.add(
                Order(id=uuid.uuid4(), user_id=user, seat_id=seat_id, status=OrderStatus.CONFIRMED)
            )
        await session.commit()

        found = await _violations(only=["I1", "I2"])
        assert found == {"I1": 1, "I2": 1}
    finally:
        await session.execute(update(Order).values(status=OrderStatus.CANCELLED))
        await session.commit()
        async with engine.begin() as conn:
            await set_safety_net(conn, enabled=True)


async def test_payment_and_order_mismatches_are_reported_as_i3(session):
    _, (seat_a, seat_b) = await make_event(session, 2)
    paid_not_confirmed = uuid.uuid4()
    confirmed_not_paid = uuid.uuid4()
    session.add_all(
        [
            Order(id=paid_not_confirmed, user_id="a", seat_id=seat_a, status=OrderStatus.PENDING),
            Order(id=confirmed_not_paid, user_id="b", seat_id=seat_b, status=OrderStatus.CONFIRMED),
        ]
    )
    await session.flush()
    session.add(
        Payment(id=uuid.uuid4(), order_id=paid_not_confirmed, status=PaymentStatus.SUCCEEDED)
    )
    await session.commit()

    assert (await _violations(only=["I3"]))["I3"] == 2


async def test_stuck_hold_is_reported_as_i4_only_after_the_grace_period(session):
    _, (seat_id,) = await make_event(session, 1)
    await session.execute(
        update(Seat)
        .where(Seat.id == seat_id)
        .values(
            status=SeatStatus.HELD,
            held_by="a",
            hold_expires_at=datetime.now(UTC) - timedelta(seconds=30),
        )
    )
    await session.commit()

    assert (await _violations(only=["I4"], grace=60))["I4"] == 0
    assert (await _violations(only=["I4"], grace=10))["I4"] == 1


async def test_two_payments_for_one_idempotency_key_are_reported_as_i5(session):
    _, (seat_id,) = await make_event(session, 1)
    order_id = uuid.uuid4()
    session.add(Order(id=order_id, user_id="a", seat_id=seat_id, status=OrderStatus.PENDING))
    await session.flush()
    for _ in range(2):
        session.add(
            Payment(
                id=uuid.uuid4(),
                order_id=order_id,
                status=PaymentStatus.FAILED,
                idempotency_key="same-key",
            )
        )
    await session.commit()

    assert (await _violations(only=["I5"]))["I5"] == 1
