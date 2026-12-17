import asyncio

from app.config import settings
from app.queue import waiting_room
from app.queue.token import issue_token, verify_token
from tests.helpers import make_event

EVENT = 1


async def test_users_are_admitted_in_join_order():
    users = [f"u{i}" for i in range(10)]
    for expected_position, user in enumerate(users, start=1):
        assert await waiting_room.join(EVENT, user) == expected_position

    assert await waiting_room.admit(EVENT, 3) == ["u0", "u1", "u2"]
    assert await waiting_room.admit(EVENT, 3) == ["u3", "u4", "u5"]
    assert await waiting_room.length(EVENT) == 4


async def test_joining_twice_keeps_the_original_place():
    await waiting_room.join(EVENT, "first")
    await waiting_room.join(EVENT, "second")

    assert await waiting_room.join(EVENT, "first") == 1
    assert await waiting_room.length(EVENT) == 2


async def test_concurrent_joins_all_get_distinct_positions():
    positions = await asyncio.gather(*(waiting_room.join(EVENT, f"u{i}") for i in range(100)))
    assert sorted(positions) == list(range(1, 101))


async def test_status_moves_from_waiting_to_admitted_with_a_valid_token():
    await waiting_room.join(EVENT, "alice")
    await waiting_room.join(EVENT, "bob")

    assert await waiting_room.status(EVENT, "bob") == {"state": "waiting", "position": 2}
    assert await waiting_room.status(EVENT, "nobody") == {"state": "not_in_queue"}

    await waiting_room.admit(EVENT, 1)
    alice = await waiting_room.status(EVENT, "alice")
    assert alice["state"] == "admitted"
    assert verify_token(alice["token"], "alice", EVENT)
    assert await waiting_room.status(EVENT, "bob") == {"state": "waiting", "position": 1}


async def test_queues_are_per_event():
    await waiting_room.join(1, "alice")
    await waiting_room.join(2, "bob")

    assert await waiting_room.admit(2, 5) == ["bob"]
    assert sorted(await waiting_room.events_with_queues()) == [1, 2]


async def test_holds_require_a_token_when_admission_is_on(client, session, monkeypatch):
    monkeypatch.setattr(settings, "admission_required", True)
    event_id, _ = await make_event(session, 1)
    body = {"event_id": event_id}

    no_token = await client.post("/holds", json=body, headers={"X-User-Id": "alice"})
    assert no_token.status_code == 403

    stolen = await client.post(
        "/holds",
        json=body,
        headers={"X-User-Id": "mallory", "X-Admission-Token": issue_token("alice", event_id)},
    )
    assert stolen.status_code == 403

    admitted = await client.post(
        "/holds",
        json=body,
        headers={"X-User-Id": "alice", "X-Admission-Token": issue_token("alice", event_id)},
    )
    assert admitted.status_code == 201
