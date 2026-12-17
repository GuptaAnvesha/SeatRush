"""The payment saga for POST /holds/{id}/pay.

A payment provider call and a database update cannot share one transaction,
so the flow is three separate steps, each safe to interrupt:

  1. prepare   One DB transaction: validate the hold and insert a payment row
               in INITIATED. This row is our durable note that a charge may be
               about to happen.
  2. charge    Call the provider. No DB transaction or connection is held.
  3. settle    One DB transaction: sell the seat with a conditional UPDATE,
               confirm the order, mark the payment SUCCEEDED and write an
               outbox row. If the seat cannot be sold any more, compensate:
               refund the charge, mark the payment REFUNDED, cancel the order.

If the process dies after step 2, the payment is still INITIATED. The worker
(worker/payments.py) finds it, asks the provider what happened, and calls
`settle` with the answer. `settle` is safe to run more than once.

Lock order inside `settle` is payment -> seat -> order. The reaper locks
seat -> order. Keeping seat before order in both avoids deadlocks.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.booking import get_strategy
from app.booking.redis_strategy import owner_token, redis_booking
from app.config import settings
from app.db.models import Order, OrderStatus, Outbox, Payment, PaymentStatus, Seat, SeatStatus
from app.orders.state_machine import transition
from app.payments.client import ChargeResult, ChargeStatus, PaymentClient

log = logging.getLogger(__name__)

# Module-level so tests can swap in a fake provider.
payment_client = PaymentClient()

_warned_state_machine = False


@dataclass
class PayResult:
    status_code: int
    body: dict
    headers: dict[str, str] = field(default_factory=dict)


class _SeatLost(Exception):
    """The charge succeeded but the seat can no longer be sold to this order."""


def _redis_mode() -> bool:
    return settings.booking_strategy == "redis"


def _strict() -> bool:
    """False only for the naive strategy, which takes no locks and checks nothing."""
    return settings.booking_strategy != "naive"


def _move(order: Order, target: OrderStatus) -> None:
    """Change an order's status through the state machine."""
    global _warned_state_machine
    try:
        order.status = transition(order.status, target)
    except NotImplementedError:
        if not _warned_state_machine:
            log.warning("order state machine not written yet: transitions are unchecked")
            _warned_state_machine = True
        order.status = target


def _confirmed_body(order: Order, payment: Payment) -> dict:
    return {
        "order_id": str(order.id),
        "status": str(order.status),
        "seat_id": order.seat_id,
        "payment_id": str(payment.id),
    }


def _describe(payment: Payment, order: Order) -> PayResult:
    """The result for a payment that has already been settled."""
    if payment.status == PaymentStatus.SUCCEEDED:
        return PayResult(200, _confirmed_body(order, payment))
    if payment.status == PaymentStatus.REFUNDED:
        return PayResult(409, {"detail": "seat_lost_refunded"})
    return PayResult(402, {"detail": "payment_failed"})


async def pay_hold(
    session: AsyncSession, *, hold_id: uuid.UUID, user_id: str, idempotency_key: str | None
) -> PayResult:
    prepared = await _prepare(session, hold_id, user_id, idempotency_key)
    if isinstance(prepared, PayResult):
        return prepared
    charge = await payment_client.charge(str(prepared), settings.price_cents)
    return await settle(session, prepared, charge)


async def _prepare(
    session: AsyncSession, hold_id: uuid.UUID, user_id: str, idempotency_key: str | None
) -> uuid.UUID | PayResult:
    """Step 1. Returns the new payment id, or the response to send instead."""
    now = datetime.now(UTC)
    redis_mode = _redis_mode()
    hold = await redis_booking.get_hold(hold_id) if redis_mode else None

    async with session.begin():
        order = await session.get(Order, hold_id, populate_existing=True)

        if order is None:
            # Redis mode: the order row is created here, at payment time, so
            # the hot hold path never touches Postgres.
            if hold is None or hold.user_id != user_id:
                return PayResult(404, {"detail": "hold_not_found"})
            if hold.expires_at <= now:
                return PayResult(410, {"detail": "hold_expired"})
            await session.execute(
                pg_insert(Order)
                .values(
                    id=hold_id,
                    user_id=user_id,
                    seat_id=hold.seat_id,
                    status=OrderStatus.PENDING,
                )
                .on_conflict_do_nothing()
            )
        else:
            if order.user_id != user_id:
                return PayResult(404, {"detail": "hold_not_found"})
            if order.status == OrderStatus.CONFIRMED:
                return PayResult(409, {"detail": "already_paid", "order_id": str(order.id)})
            if order.status != OrderStatus.PENDING:
                return PayResult(410, {"detail": f"hold_{str(order.status).lower()}"})
            if not redis_mode and _strict():
                # Cheap early exit so we do not charge for a hold that is
                # already gone. The real guard is the conditional UPDATE in
                # `settle`; this check alone would be a read-then-write race.
                seat = await session.get(Seat, order.seat_id, populate_existing=True)
                live = (
                    seat is not None
                    and seat.status == SeatStatus.HELD
                    and seat.held_by == user_id
                    and seat.hold_expires_at is not None
                    and seat.hold_expires_at > now
                )
                if not live:
                    return PayResult(410, {"detail": "hold_expired"})

        payment_id = uuid.uuid4()
        session.add(
            Payment(
                id=payment_id,
                order_id=hold_id,
                status=PaymentStatus.INITIATED,
                idempotency_key=idempotency_key,
            )
        )
    return payment_id


async def _sell_seat(session: AsyncSession, order: Order) -> bool:
    if _redis_mode():
        # In Redis mode Postgres never sees HELD: the seat goes straight from
        # AVAILABLE to SOLD, and this conditional UPDATE is the final arbiter.
        result = await session.execute(
            update(Seat)
            .where(Seat.id == order.seat_id, Seat.status == SeatStatus.AVAILABLE)
            .values(status=SeatStatus.SOLD, held_by=order.user_id, version=Seat.version + 1)
            .returning(Seat.id)
        )
        return result.scalar_one_or_none() is not None
    return await get_strategy().confirm(session, seat_id=order.seat_id, user_id=order.user_id)


async def settle(session: AsyncSession, payment_id: uuid.UUID, charge: ChargeResult) -> PayResult:
    """Step 3. Apply a provider outcome to our database. Safe to repeat."""
    if charge.status == ChargeStatus.UNKNOWN:
        return PayResult(
            503,
            {"detail": "payment_outcome_unknown", "payment_id": str(payment_id)},
            {"Retry-After": "2"},
        )

    strict = _strict()
    redis_mode = _redis_mode()
    context: tuple[uuid.UUID, int, str, int] | None = None

    try:
        async with session.begin():
            payment = await session.get(
                Payment, payment_id, with_for_update=strict, populate_existing=True
            )
            if payment is None:
                return PayResult(404, {"detail": "payment_not_found"})
            order = await session.get(Order, payment.order_id, populate_existing=True)

            if payment.status != PaymentStatus.INITIATED:
                return _describe(payment, order)

            if charge.status != ChargeStatus.SUCCEEDED:
                payment.status = PaymentStatus.FAILED
                if charge.status == ChargeStatus.NOT_ATTEMPTED:
                    return PayResult(
                        503, {"detail": "payment_provider_unavailable"}, {"Retry-After": "5"}
                    )
                # The order stays PENDING: the user may try again with a new
                # idempotency key until the hold expires.
                return PayResult(402, {"detail": "payment_failed"})

            event_id = (
                await session.execute(select(Seat.event_id).where(Seat.id == order.seat_id))
            ).scalar_one()
            context = (order.id, order.seat_id, order.user_id, event_id)

            if not await _sell_seat(session, order):
                raise _SeatLost()
            if strict:
                await session.refresh(order, with_for_update=True)
            if order.status != OrderStatus.PENDING:
                raise _SeatLost()

            _move(order, OrderStatus.CONFIRMED)
            payment.status = PaymentStatus.SUCCEEDED
            payment.provider_ref = charge.provider_ref
            session.add(
                Outbox(
                    type="order.confirmed",
                    payload={
                        "order_id": str(order.id),
                        "seat_id": order.seat_id,
                        "user_id": order.user_id,
                        "payment_id": str(payment.id),
                    },
                )
            )
            body = _confirmed_body(order, payment)
    except (_SeatLost, IntegrityError):
        # IntegrityError: the partial unique index refused a second confirmed
        # order for this seat. Either way the transaction rolled back.
        if context is None:
            raise
        return await _compensate(session, payment_id, context)

    if redis_mode:
        order_id, seat_id, user_id, event_id = context
        try:
            await redis_booking.confirm(
                event_id=event_id, seat_id=seat_id, owner=owner_token(user_id, order_id)
            )
        except Exception:
            # Postgres already says SOLD. Reconciliation will fix Redis.
            log.exception("redis confirm failed for seat %s; reconciliation will repair", seat_id)
    return PayResult(200, body)


async def _compensate(
    session: AsyncSession, payment_id: uuid.UUID, context: tuple[uuid.UUID, int, str, int]
) -> PayResult:
    """The charge went through but the order cannot be confirmed: undo the charge."""
    order_id, seat_id, user_id, event_id = context
    strict = _strict()

    if not await payment_client.refund(str(payment_id)):
        # The payment stays INITIATED, so the worker will come back to it.
        return PayResult(
            503, {"detail": "refund_pending", "payment_id": str(payment_id)}, {"Retry-After": "5"}
        )

    async with session.begin():
        payment = await session.get(
            Payment, payment_id, with_for_update=strict, populate_existing=True
        )
        if payment.status == PaymentStatus.INITIATED:
            payment.status = PaymentStatus.REFUNDED
        if strict and not _redis_mode():
            # Free the seat if this user still holds it (seat before order).
            await get_strategy().release(session, seat_id=seat_id, user_id=user_id)
        order = await session.get(Order, order_id, with_for_update=strict, populate_existing=True)
        if order.status == OrderStatus.PENDING:
            _move(order, OrderStatus.CANCELLED)

    if _redis_mode():
        try:
            await redis_booking.release(
                event_id=event_id, seat_id=seat_id, owner=owner_token(user_id, order_id)
            )
        except Exception:
            log.exception("redis release failed for seat %s; the reaper will expire it", seat_id)
    return PayResult(409, {"detail": "seat_lost_refunded"})
