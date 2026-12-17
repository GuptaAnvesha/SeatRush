"""V3: seat holds live in Redis. Postgres is written only when a hold is paid.

Redis structures per event E (PLAN.md, Phase 4):
    ev:E:available   SET   seat ids nobody holds
    ev:E:holds       ZSET  seat id -> hold expiry (epoch milliseconds)
    ev:E:owners      HASH  seat id -> "user_id|hold_id"
    ev:E:sold        SET   seat ids confirmed in Postgres
    ev:E:ready       STRING marker: the keys above were built from Postgres

Plus one lookup key per hold, written from Python after reserve.lua succeeds:
    hold:<hold_id>   HASH  event_id, seat_id, user_id, expires_at_ms

Every multi-key change goes through a Lua script, so it is atomic. Postgres
stays the source of truth: all of this can be thrown away and rebuilt.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.booking.base import SeatUnavailable
from app.config import settings
from app.db.models import Seat, SeatStatus
from app.redis.client import redis_client

_LUA_DIR = Path(__file__).resolve().parent.parent / "redis"
HOLD_KEY_GRACE_SECONDS = 600


class StoreNotReady(Exception):
    """Redis has no state for this event yet (flushed, restarted, or never built)."""


@dataclass(frozen=True)
class RedisHold:
    hold_id: uuid.UUID
    event_id: int
    seat_id: int
    user_id: str
    expires_at: datetime

    @property
    def owner(self) -> str:
        return owner_token(self.user_id, self.hold_id)


def owner_token(user_id: str, hold_id: uuid.UUID) -> str:
    return f"{user_id}|{hold_id}"


def _script(name: str):
    return redis_client.register_script((_LUA_DIR / name).read_text(encoding="utf-8"))


def _now_ms() -> int:
    return int(datetime.now(UTC).timestamp() * 1000)


class RedisBooking:
    name = "redis"

    def __init__(self) -> None:
        self._reserve = _script("reserve.lua")
        self._release = _script("release.lua")
        self._confirm = _script("confirm.lua")
        self._rebuild = _script("rebuild.lua")

    @staticmethod
    def keys(event_id: int) -> list[str]:
        """[available, holds, owners, sold] for an event."""
        prefix = f"ev:{event_id}"
        return [f"{prefix}:available", f"{prefix}:holds", f"{prefix}:owners", f"{prefix}:sold"]

    @staticmethod
    def ready_key(event_id: int) -> str:
        return f"ev:{event_id}:ready"

    async def is_ready(self, event_id: int) -> bool:
        return bool(await redis_client.exists(self.ready_key(event_id)))

    async def reserve(
        self,
        *,
        event_id: int,
        seat_id: int | None,
        user_id: str,
        hold_id: uuid.UUID,
        expires_at: datetime,
    ) -> int:
        if not await self.is_ready(event_id):
            raise StoreNotReady()

        expires_ms = int(expires_at.timestamp() * 1000)
        result = await self._reserve(
            keys=self.keys(event_id)[:3],
            args=[
                "" if seat_id is None else str(seat_id),
                owner_token(user_id, hold_id),
                expires_ms,
            ],
        )
        if not result:
            raise SeatUnavailable()
        reserved = int(result)

        key = f"hold:{hold_id}"
        async with redis_client.pipeline(transaction=True) as pipe:
            pipe.hset(
                key,
                mapping={
                    "event_id": event_id,
                    "seat_id": reserved,
                    "user_id": user_id,
                    "expires_at_ms": expires_ms,
                },
            )
            pipe.expire(key, settings.hold_ttl_seconds + HOLD_KEY_GRACE_SECONDS)
            await pipe.execute()
        return reserved

    async def get_hold(self, hold_id: uuid.UUID) -> RedisHold | None:
        data = await redis_client.hgetall(f"hold:{hold_id}")
        if not data:
            return None
        return RedisHold(
            hold_id=hold_id,
            event_id=int(data["event_id"]),
            seat_id=int(data["seat_id"]),
            user_id=data["user_id"],
            expires_at=datetime.fromtimestamp(int(data["expires_at_ms"]) / 1000, tz=UTC),
        )

    async def release(
        self,
        *,
        event_id: int,
        seat_id: int,
        owner: str | None = None,
        expired_before_ms: int | None = None,
    ) -> bool:
        """Return a held seat to the available set.

        owner: release only if this owner token holds the seat (None = anyone).
        expired_before_ms: release only if the hold's expiry is <= this time.
        """
        result = await self._release(
            keys=self.keys(event_id)[:3],
            args=[
                str(seat_id),
                owner or "",
                "" if expired_before_ms is None else expired_before_ms,
            ],
        )
        return bool(result)

    async def confirm(self, *, event_id: int, seat_id: int, owner: str) -> bool:
        """Postgres has sold the seat: drop any hold on it and mark it sold."""
        result = await self._confirm(keys=self.keys(event_id), args=[str(seat_id), owner])
        return bool(result)

    async def expire_due(self, event_id: int, batch: int = 500) -> int:
        """Reaper: release holds whose expiry has passed. Returns how many."""
        now_ms = _now_ms()
        holds_key = self.keys(event_id)[1]
        due = await redis_client.zrangebyscore(holds_key, "-inf", now_ms, start=0, num=batch)
        released = 0
        for seat in due:
            # expired_before_ms guards against a seat that was released and
            # re-held between the ZRANGEBYSCORE above and this call.
            if await self.release(event_id=event_id, seat_id=int(seat), expired_before_ms=now_ms):
                released += 1
        return released

    async def counts(self, event_id: int) -> dict[str, int]:
        available, holds, _, sold = self.keys(event_id)
        async with redis_client.pipeline(transaction=False) as pipe:
            pipe.scard(available)
            pipe.zcard(holds)
            pipe.scard(sold)
            n_available, n_held, n_sold = await pipe.execute()
        return {"available": n_available, "held": n_held, "sold": n_sold}

    async def sample_available(self, event_id: int, limit: int = 200) -> list[int]:
        members = await redis_client.srandmember(self.keys(event_id)[0], limit)
        return sorted(int(m) for m in members or [])

    async def rebuild(self, event_id: int, available: list[int], sold: list[int]) -> None:
        """Atomically reset an event's state from Postgres. Live holds survive."""
        await self._rebuild(
            keys=[*self.keys(event_id), self.ready_key(event_id)],
            args=[len(available), *available, *sold],
        )


redis_booking = RedisBooking()


async def sync_event_from_db(session: AsyncSession, event_id: int) -> None:
    """Reconciliation for one event: Postgres decides what is available and sold."""
    rows = await session.execute(select(Seat.id, Seat.status).where(Seat.event_id == event_id))
    available: list[int] = []
    sold: list[int] = []
    for seat_id, status in rows:
        if status == SeatStatus.AVAILABLE:
            available.append(seat_id)
        elif status == SeatStatus.SOLD:
            sold.append(seat_id)
    await redis_booking.rebuild(event_id, available, sold)
