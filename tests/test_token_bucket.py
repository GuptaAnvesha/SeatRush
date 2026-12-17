"""Tests for the YOU-WRITE token bucket (PLAN.md, Phase 5).

These fail until you write app/ratelimit/token_bucket.lua.
"""

import asyncio

import pytest

from app.config import settings
from app.ratelimit import limiter
from tests.helpers import make_event

pytestmark = pytest.mark.you_write


async def _take(key="rl:test", capacity=5, refill=1.0, cost=1):
    return await limiter.take(key, capacity=capacity, refill_per_second=refill, cost=cost)


async def test_a_new_bucket_allows_a_burst_up_to_capacity():
    results = [await _take() for _ in range(5)]
    assert all(allowed for allowed, _ in results)
    assert all(retry_after == 0 for _, retry_after in results)


async def test_an_empty_bucket_rejects_and_says_when_to_retry():
    for _ in range(5):
        await _take()

    allowed, retry_after_ms = await _take()

    assert not allowed
    assert 0 < retry_after_ms <= 1000  # one token per second


async def test_tokens_refill_over_time():
    for _ in range(5):
        await _take(refill=20.0)
    assert not (await _take(refill=20.0))[0]

    await asyncio.sleep(0.12)  # 20 tokens/s -> at least 2 tokens

    assert (await _take(refill=20.0))[0]
    assert (await _take(refill=20.0))[0]


async def test_refill_never_exceeds_capacity():
    await _take(capacity=2, refill=5.0)  # 1 token left
    await asyncio.sleep(1.0)  # would be 6 tokens without the cap

    # Three requests in a few milliseconds: far less than the 200 ms a new
    # token takes, so only the 2 tokens the bucket can hold are available.
    results = [await _take(capacity=2, refill=5.0) for _ in range(3)]
    assert [allowed for allowed, _ in results] == [True, True, False]


async def test_rejected_requests_do_not_consume_tokens():
    for _ in range(5):
        await _take(refill=10.0)
    for _ in range(20):
        await _take(refill=10.0)  # a client hammering an empty bucket

    await asyncio.sleep(0.25)  # 10 tokens/s -> at least 2 tokens despite the hammering
    assert (await _take(refill=10.0))[0]


async def test_buckets_are_independent():
    for _ in range(5):
        await _take(key="rl:alice")
    assert not (await _take(key="rl:alice"))[0]
    assert (await _take(key="rl:bob"))[0]


async def test_concurrent_requests_never_exceed_capacity():
    results = await asyncio.gather(*(_take(capacity=10, refill=0.001) for _ in range(100)))
    assert sum(allowed for allowed, _ in results) == 10


async def test_api_returns_429_with_retry_after(client, session, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_user_capacity", 3)
    monkeypatch.setattr(settings, "rate_limit_user_refill_per_second", 0.5)
    event_id, _ = await make_event(session, 1)
    headers = {"X-User-Id": "greedy"}

    responses = [
        await client.post("/holds", json={"event_id": event_id}, headers=headers) for _ in range(5)
    ]

    assert [r.status_code for r in responses].count(429) == 2
    limited = next(r for r in responses if r.status_code == 429)
    assert int(limited.headers["Retry-After"]) >= 1

    polite = await client.post("/holds", json={"event_id": event_id}, headers={"X-User-Id": "ok"})
    assert polite.status_code != 429
