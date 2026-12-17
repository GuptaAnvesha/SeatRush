"""The payment saga, driven directly with a fake provider.

The strategy is set to "conditional" because the saga only uses `confirm` and
`release`, which every strict strategy inherits from BookingStrategy. Holds
are arranged with direct inserts, so these tests do not depend on any
YOU-WRITE file.
"""

import uuid

import pytest
from sqlalchemy import func, select, update

from app.config import settings
from app.db.models import Outbox, Payment, PaymentStatus, Seat, SeatStatus
from app.db.session import SessionLocal
from app.orders.saga import pay_hold
from app.payments.client import ChargeResult, ChargeStatus
from tests.helpers import make_event, make_hold, order_status, seat_status
from worker.payments import recover_payments


@pytest.fixture(autouse=True)
def _strict_strategy(monkeypatch):
    monkeypatch.setattr(settings, "booking_strategy", "conditional")


async def _payment_statuses(session) -> list[str]:
    return list(await session.scalars(select(Payment.status).order_by(Payment.created_at)))


def _sell_to_someone_else(seat_id: int):
    """A hook for FakePayments: while the charge is in flight, the seat is sold."""

    async def hook() -> None:
        async with SessionLocal() as other, other.begin():
            await other.execute(
                update(Seat)
                .where(Seat.id == seat_id)
                .values(status=SeatStatus.SOLD, held_by="other")
            )

    return hook


async def _pay(session, hold_id, user="u1", key=None):
    """Pay like one HTTP request does: with a fresh session of its own.

    The test's `session` is used for status reads between payments, and those
    reads leave a transaction open on it. `pay_hold` manages its own
    transactions, so it must not be handed that session.
    """
    async with SessionLocal() as request_session:
        return await pay_hold(
            request_session,
            hold_id=hold_id,
            user_id=user,
            idempotency_key=key or str(uuid.uuid4()),
        )


async def test_successful_payment_confirms_everything(session, payments):
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id)

    result = await _pay(session, hold_id)

    assert result.status_code == 200
    assert result.body["status"] == "CONFIRMED"
    assert await order_status(session, hold_id) == "CONFIRMED"
    assert await seat_status(session, seat_id) == SeatStatus.SOLD
    assert await _payment_statuses(session) == [PaymentStatus.SUCCEEDED]
    outbox = (await session.execute(select(Outbox.type, Outbox.payload))).all()
    assert len(outbox) == 1
    assert outbox[0].type == "order.confirmed"
    assert outbox[0].payload["order_id"] == str(hold_id)


async def test_declined_payment_keeps_the_hold(session, payments):
    payments.mode = ChargeStatus.FAILED
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id)

    result = await _pay(session, hold_id)

    assert result.status_code == 402
    assert await order_status(session, hold_id) == "PENDING"
    assert await seat_status(session, seat_id) == SeatStatus.HELD
    assert await _payment_statuses(session) == [PaymentStatus.FAILED]

    # The user can try again with a new key while the hold lasts.
    payments.mode = ChargeStatus.SUCCEEDED
    assert (await _pay(session, hold_id)).status_code == 200
    assert await _payment_statuses(session) == [PaymentStatus.FAILED, PaymentStatus.SUCCEEDED]


async def test_charge_succeeds_but_seat_is_gone_refunds(session, payments):
    """Saga compensation: money was taken, the seat cannot be sold, so refund."""
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id)

    payments.during_charge = _sell_to_someone_else(seat_id)
    result = await _pay(session, hold_id)

    assert result.status_code == 409
    assert result.body["detail"] == "seat_lost_refunded"
    assert len(payments.refunds) == 1
    assert await _payment_statuses(session) == [PaymentStatus.REFUNDED]
    assert await order_status(session, hold_id) == "CANCELLED"
    assert await seat_status(session, seat_id) == SeatStatus.SOLD  # the other buyer keeps it


async def test_unknown_outcome_is_resolved_by_the_worker(session, payments):
    """A timeout we could not resolve: the payment stays INITIATED for recovery."""
    payments.mode = ChargeStatus.UNKNOWN
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id)

    result = await _pay(session, hold_id)
    assert result.status_code == 503
    assert await _payment_statuses(session) == [PaymentStatus.INITIATED]
    assert await order_status(session, hold_id) == "PENDING"

    # Later the provider turns out to have charged the card.
    payment_id = (await session.execute(select(Payment.id))).scalar_one()
    payments.charges[str(payment_id)] = ChargeResult(ChargeStatus.SUCCEEDED, "late_ref")
    assert await recover_payments(min_age_seconds=0) == 1

    assert await _payment_statuses(session) == [PaymentStatus.SUCCEEDED]
    assert await order_status(session, hold_id) == "CONFIRMED"
    assert await seat_status(session, seat_id) == SeatStatus.SOLD


async def test_recovery_marks_a_never_charged_payment_failed(session, payments):
    payments.mode = ChargeStatus.UNKNOWN
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id)
    await _pay(session, hold_id)

    # The provider has no record of it (the fake's lookup default).
    payments.charges.clear()
    await recover_payments(min_age_seconds=0)

    assert await _payment_statuses(session) == [PaymentStatus.FAILED]
    assert await order_status(session, hold_id) == "PENDING"


async def test_failed_refund_leaves_payment_for_the_worker(session, payments):
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id)

    payments.during_charge = _sell_to_someone_else(seat_id)
    payments.refund_ok = False
    result = await _pay(session, hold_id)
    assert result.status_code == 503
    assert await _payment_statuses(session) == [PaymentStatus.INITIATED]

    payments.during_charge = None
    payments.refund_ok = True
    await recover_payments(min_age_seconds=0)
    assert await _payment_statuses(session) == [PaymentStatus.REFUNDED]
    assert await order_status(session, hold_id) == "CANCELLED"


async def test_paying_twice_with_different_keys_charges_once_net(session, payments):
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id)

    assert (await _pay(session, hold_id)).status_code == 200
    second = await _pay(session, hold_id)

    assert second.status_code == 409
    assert second.body["detail"] == "already_paid"
    assert await _payment_statuses(session) == [PaymentStatus.SUCCEEDED]


async def test_expired_hold_is_rejected_before_charging(session, payments):
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id, ttl_seconds=-1)

    result = await _pay(session, hold_id)

    assert result.status_code == 410
    assert payments.charges == {}
    assert (await session.execute(select(func.count()).select_from(Payment))).scalar_one() == 0


async def test_someone_elses_hold_is_not_found(session, payments):
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id, "alice")

    assert (await _pay(session, hold_id, user="mallory")).status_code == 404
    assert (await _pay(session, uuid.uuid4())).status_code == 404
