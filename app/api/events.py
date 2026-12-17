"""POST /events and GET /events/{id}/seats."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import SessionDep
from app.booking.redis_strategy import redis_booking, sync_event_from_db
from app.config import settings
from app.db.models import Event, Seat, SeatStatus
from app.events import create_event

router = APIRouter(tags=["events"])

SAMPLE_SIZE = 200


class EventIn(BaseModel):
    name: str = "Flash sale"
    seats: int = Field(gt=0, le=1_000_000)


@router.post("/events", status_code=201)
async def post_event(body: EventIn, session: SessionDep) -> dict:
    event_id = await create_event(session, body.name, body.seats)
    if settings.booking_strategy == "redis":
        await sync_event_from_db(session, event_id)
    return {"event_id": event_id, "seats": body.seats}


@router.get("/events/{event_id}/seats")
async def get_seats(event_id: int, session: SessionDep) -> dict:
    """Seat counts plus a sample of available seat ids."""
    if settings.booking_strategy == "redis" and await redis_booking.is_ready(event_id):
        # V3: served from Redis, no database round trip.
        counts = await redis_booking.counts(event_id)
        sample = await redis_booking.sample_available(event_id, SAMPLE_SIZE)
        return {"event_id": event_id, **counts, "available_seat_ids": sample, "source": "redis"}

    if await session.get(Event, event_id) is None:
        raise HTTPException(status_code=404, detail="event_not_found")
    if settings.booking_strategy == "redis":
        raise HTTPException(
            status_code=503, detail="seat_store_rebuilding", headers={"Retry-After": "2"}
        )

    rows = await session.execute(
        select(Seat.status, func.count()).where(Seat.event_id == event_id).group_by(Seat.status)
    )
    by_status = dict(rows.all())
    sample = await session.scalars(
        select(Seat.id)
        .where(Seat.event_id == event_id, Seat.status == SeatStatus.AVAILABLE)
        .order_by(Seat.id)
        .limit(SAMPLE_SIZE)
    )
    return {
        "event_id": event_id,
        "available": by_status.get(SeatStatus.AVAILABLE, 0),
        "held": by_status.get(SeatStatus.HELD, 0),
        "sold": by_status.get(SeatStatus.SOLD, 0),
        "available_seat_ids": list(sample),
        "source": "postgres",
    }
