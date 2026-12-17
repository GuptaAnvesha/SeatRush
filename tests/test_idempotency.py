"""Tests for the YOU-WRITE idempotency module (PLAN.md, Phase 3).

These fail with NotImplementedError until you write app/idempotency.py.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select

from app import idempotency
from app.config import settings
from app.db.models import Order, Payment
from app.db.session import SessionLocal
from app.idempotency import IdempotencyConflict, IdempotencyMismatch, StoredResponse
from tests.helpers import make_event, make_hold

pytestmark = pytest.mark.you_write


async def _begin(key: str, request_hash: str, user: str = "u1"):
    async with SessionLocal() as session:
        return await idempotency.begin(session, user_id=user, key=key, request_hash=request_hash)


async def _complete(key: str, response: StoredResponse, user: str = "u1"):
    async with SessionLocal() as session:
        await idempotency.complete(session, user_id=user, key=key, response=response)


def test_hash_is_stable_and_ignores_key_order():
    a = idempotency.hash_request({"hold_id": "x", "amount": 1})
    b = idempotency.hash_request({"amount": 1, "hold_id": "x"})
    assert a == b
    assert a != idempotency.hash_request({"hold_id": "y", "amount": 1})


async def test_first_begin_claims_the_key():
    assert await _begin("k1", "h") is None


async def test_duplicate_while_in_progress_is_a_conflict():
    await _begin("k1", "h")
    with pytest.raises(IdempotencyConflict):
        await _begin("k1", "h")


async def test_same_key_with_different_request_is_a_mismatch():
    await _begin("k1", "h")
    with pytest.raises(IdempotencyMismatch):
        await _begin("k1", "other-hash")


async def test_completed_key_replays_the_stored_response():
    await _begin("k1", "h")
    await _complete("k1", StoredResponse(200, {"order_id": "abc"}))

    assert await _begin("k1", "h") == StoredResponse(200, {"order_id": "abc"})
    with pytest.raises(IdempotencyMismatch):
        await _begin("k1", "other-hash")


async def test_keys_are_scoped_to_the_user():
    assert await _begin("k1", "h", user="alice") is None
    assert await _begin("k1", "h", user="bob") is None


async def test_fifty_concurrent_begins_have_exactly_one_owner():
    async def attempt():
        try:
            return await _begin("k1", "h")
        except IdempotencyConflict:
            return "conflict"

    results = await asyncio.gather(*(attempt() for _ in range(50)))
    assert results.count(None) == 1
    assert results.count("conflict") == 49


async def test_fifty_concurrent_pay_requests_produce_one_payment(
    client, session, payments, monkeypatch
):
    """PLAN.md Phase 3 acceptance: the same payment request 50 times, one payment."""
    monkeypatch.setattr(settings, "booking_strategy", "conditional")
    payments.delay = 0.05
    _, (seat_id,) = await make_event(session, 1)
    hold_id = await make_hold(session, seat_id, "u1")
    headers = {"X-User-Id": "u1", "Idempotency-Key": str(uuid.uuid4())}

    responses = await asyncio.gather(
        *(client.post(f"/holds/{hold_id}/pay", headers=headers) for _ in range(50))
    )

    codes = sorted(response.status_code for response in responses)
    assert set(codes) <= {200, 409}, codes
    assert codes.count(200) >= 1
    assert len(payments.charges) == 1
    count = (await session.execute(select(func.count()).select_from(Payment))).scalar_one()
    assert count == 1

    # A late retry replays the stored response and still charges nothing.
    replay = await client.post(f"/holds/{hold_id}/pay", headers=headers)
    assert replay.status_code == 200
    assert replay.json()["order_id"] == str(hold_id)
    assert len(payments.charges) == 1


async def test_same_key_for_a_different_hold_is_rejected(client, session, payments, monkeypatch):
    monkeypatch.setattr(settings, "booking_strategy", "conditional")
    _, (seat_a, seat_b) = await make_event(session, 2)
    hold_a = await make_hold(session, seat_a, "u1")
    hold_b = await make_hold(session, seat_b, "u1")
    headers = {"X-User-Id": "u1", "Idempotency-Key": "same-key"}

    assert (await client.post(f"/holds/{hold_a}/pay", headers=headers)).status_code == 200
    response = await client.post(f"/holds/{hold_b}/pay", headers=headers)

    assert response.status_code == 422
    confirmed = (
        await session.execute(
            select(func.count()).select_from(Order).where(Order.status == "CONFIRMED")
        )
    ).scalar_one()
    assert confirmed == 1
