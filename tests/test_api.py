"""End-to-end through the HTTP API with the naive strategy (no YOU-WRITE files)."""

import uuid

from tests.helpers import order_status


async def _create_event(client, seats: int = 3) -> int:
    response = await client.post("/events", json={"name": "Gig", "seats": seats})
    assert response.status_code == 201
    return response.json()["event_id"]


async def test_create_event_and_list_seats(client):
    event_id = await _create_event(client, 3)

    seats = (await client.get(f"/events/{event_id}/seats")).json()

    assert seats["available"] == 3 and seats["held"] == 0 and seats["sold"] == 0
    assert len(seats["available_seat_ids"]) == 3
    assert (await client.get("/events/9999/seats")).status_code == 404


async def test_hold_pay_and_read_the_order(client, session, payments):
    event_id = await _create_event(client, 2)
    user = {"X-User-Id": "alice"}

    hold = await client.post("/holds", json={"event_id": event_id}, headers=user)
    assert hold.status_code == 201
    hold_id = hold.json()["hold_id"]

    seats = (await client.get(f"/events/{event_id}/seats")).json()
    assert seats["available"] == 1 and seats["held"] == 1

    paid = await client.post(
        f"/holds/{hold_id}/pay", headers={**user, "Idempotency-Key": str(uuid.uuid4())}
    )
    assert paid.status_code == 200
    assert paid.json()["status"] == "CONFIRMED"
    assert await order_status(session, uuid.UUID(hold_id)) == "CONFIRMED"

    order = await client.get(f"/orders/{hold_id}", headers=user)
    assert order.status_code == 200
    assert order.json()["status"] == "CONFIRMED"
    assert [p["status"] for p in order.json()["payments"]] == ["SUCCEEDED"]

    assert (await client.get(f"/orders/{hold_id}", headers={"X-User-Id": "bob"})).status_code == 404
    seats = (await client.get(f"/events/{event_id}/seats")).json()
    assert seats["sold"] == 1


async def test_specific_seat_that_is_taken_returns_409(client):
    event_id = await _create_event(client, 1)
    seat_id = (await client.get(f"/events/{event_id}/seats")).json()["available_seat_ids"][0]
    body = {"event_id": event_id, "seat_id": seat_id}

    first = await client.post("/holds", json=body, headers={"X-User-Id": "alice"})
    second = await client.post("/holds", json=body, headers={"X-User-Id": "bob"})

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"] == "seat_unavailable"


async def test_required_headers(client):
    event_id = await _create_event(client, 1)

    assert (await client.post("/holds", json={"event_id": event_id})).status_code == 401

    hold = await client.post("/holds", json={"event_id": event_id}, headers={"X-User-Id": "a"})
    no_key = await client.post(f"/holds/{hold.json()['hold_id']}/pay", headers={"X-User-Id": "a"})
    assert no_key.status_code == 400
    assert no_key.json()["detail"] == "idempotency_key_required"


async def test_metrics_endpoint_exposes_counters(client):
    await _create_event(client, 1)
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "seatrush_http_requests_total" in response.text
