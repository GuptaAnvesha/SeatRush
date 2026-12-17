"""POST /holds and POST /holds/{id}/pay."""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import idempotency
from app.api.deps import LimitedUser, SessionDep
from app.booking import SeatUnavailable
from app.booking.redis_strategy import StoreNotReady
from app.booking.service import create_hold
from app.config import settings
from app.db.session import SessionLocal
from app.idempotency import IdempotencyConflict, IdempotencyMismatch, StoredResponse
from app.metrics import HOLDS, PAYMENTS
from app.orders.saga import PayResult, pay_hold
from app.queue.token import verify_token

log = logging.getLogger(__name__)
router = APIRouter(tags=["holds"])

_warned_idempotency = False


class HoldIn(BaseModel):
    event_id: int
    seat_id: int | None = None  # None = any seat


@router.post("/holds", status_code=201)
async def post_hold(
    body: HoldIn,
    session: SessionDep,
    user: LimitedUser,
    x_admission_token: Annotated[str | None, Header()] = None,
) -> dict:
    if settings.admission_required and not verify_token(x_admission_token, user, body.event_id):
        raise HTTPException(status_code=403, detail="admission_required")

    strategy = settings.booking_strategy
    try:
        hold = await create_hold(
            session, event_id=body.event_id, seat_id=body.seat_id, user_id=user
        )
    except SeatUnavailable:
        HOLDS.labels(strategy, "unavailable").inc()
        raise HTTPException(status_code=409, detail="seat_unavailable") from None
    except StoreNotReady:
        HOLDS.labels(strategy, "not_ready").inc()
        raise HTTPException(
            status_code=503, detail="seat_store_rebuilding", headers={"Retry-After": "2"}
        ) from None

    HOLDS.labels(strategy, "held").inc()
    return {
        "hold_id": str(hold.hold_id),
        "event_id": hold.event_id,
        "seat_id": hold.seat_id,
        "expires_at": hold.expires_at.isoformat(),
    }


async def _begin_idempotent(user: str, key: str, request_hash: str) -> StoredResponse | None:
    async with SessionLocal() as session:
        return await idempotency.begin(session, user_id=user, key=key, request_hash=request_hash)


async def _complete_idempotent(user: str, key: str, response: StoredResponse) -> None:
    async with SessionLocal() as session:
        await idempotency.complete(session, user_id=user, key=key, response=response)


@router.post("/holds/{hold_id}/pay")
async def post_pay(
    hold_id: uuid.UUID,
    session: SessionDep,
    user: LimitedUser,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    global _warned_idempotency
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="idempotency_key_required")

    # The "body" of this request is the hold being paid for. The same key used
    # for a different hold is a client bug and gets a 422.
    protected = True
    try:
        request_hash = idempotency.hash_request({"hold_id": str(hold_id)})
        stored = await _begin_idempotent(user, idempotency_key, request_hash)
    except IdempotencyConflict:
        raise HTTPException(status_code=409, detail="request_in_progress") from None
    except IdempotencyMismatch:
        raise HTTPException(status_code=422, detail="idempotency_key_reused") from None
    except NotImplementedError:
        if not _warned_idempotency:
            log.warning("app/idempotency.py not written yet: payments are not idempotent")
            _warned_idempotency = True
        protected = False
        stored = None

    if stored is not None:
        PAYMENTS.labels("replayed").inc()
        return JSONResponse(stored.body, status_code=stored.status_code)

    try:
        result = await pay_hold(
            session, hold_id=hold_id, user_id=user, idempotency_key=idempotency_key
        )
    except Exception:
        # Store the failure too. If the key were released here, a retry could
        # create a second payment for the same key (invariant I5). The worker
        # settles any payment this request left INITIATED.
        result = PayResult(500, {"detail": "internal_error"})
        log.exception("payment for hold %s failed unexpectedly", hold_id)

    PAYMENTS.labels(str(result.body.get("status") or result.body.get("detail"))).inc()
    if protected:
        await _complete_idempotent(
            user, idempotency_key, StoredResponse(result.status_code, result.body)
        )
    return JSONResponse(result.body, status_code=result.status_code, headers=result.headers)
