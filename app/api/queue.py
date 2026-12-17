"""POST /queue/join and GET /queue/status."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import LimitedUser
from app.queue import waiting_room

router = APIRouter(tags=["queue"])


class JoinIn(BaseModel):
    event_id: int


@router.post("/queue/join")
async def join(body: JoinIn, user: LimitedUser) -> dict:
    position = await waiting_room.join(body.event_id, user)
    return {"state": "waiting", "position": position}


@router.get("/queue/status")
async def status(event_id: int, user: LimitedUser) -> dict:
    return await waiting_room.status(event_id, user)
