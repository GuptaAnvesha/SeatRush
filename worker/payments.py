"""Payment recovery.

A payment left in INITIATED means a request stopped between "about to charge"
and "recorded the outcome": the API crashed, the provider timed out, or a
refund could not be sent. This loop asks the provider what really happened and
hands the answer to the same `settle` function the request path uses.

This is what makes the answer to "the server crashed after the payment
succeeded" be "the order is confirmed (or refunded) a few seconds later".
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.config import settings
from app.db.models import Payment, PaymentStatus
from app.db.session import SessionLocal
from app.orders import saga
from app.payments.client import ChargeStatus

log = logging.getLogger(__name__)

BATCH = 50


async def recover_payments(min_age_seconds: float | None = None) -> int:
    age = settings.payment_recovery_min_age_seconds if min_age_seconds is None else min_age_seconds
    cutoff = datetime.now(UTC) - timedelta(seconds=age)
    async with SessionLocal() as session:
        stuck = (
            await session.scalars(
                select(Payment.id)
                .where(Payment.status == PaymentStatus.INITIATED, Payment.created_at < cutoff)
                .order_by(Payment.created_at)
                .limit(BATCH)
            )
        ).all()

    settled = 0
    for payment_id in stuck:
        charge = await saga.payment_client.lookup(str(payment_id))
        if charge.status == ChargeStatus.UNKNOWN:
            continue  # the provider is still unreachable; try again next round
        async with SessionLocal() as session:
            result = await saga.settle(session, payment_id, charge)
        log.info("recovery: payment %s -> %s", payment_id, result.body)
        settled += 1
    return settled
