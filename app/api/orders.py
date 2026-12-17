"""GET /orders/{id}."""

import uuid

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.api.deps import SessionDep, User
from app.db.models import Order, Payment

router = APIRouter(tags=["orders"])


@router.get("/orders/{order_id}")
async def get_order(order_id: uuid.UUID, session: SessionDep, user: User) -> dict:
    order = await session.get(Order, order_id)
    if order is None or order.user_id != user:
        raise HTTPException(status_code=404, detail="order_not_found")
    payments = await session.execute(
        select(Payment.id, Payment.status)
        .where(Payment.order_id == order_id)
        .order_by(Payment.created_at)
    )
    return {
        "order_id": str(order.id),
        "status": order.status,
        "seat_id": order.seat_id,
        "created_at": order.created_at.isoformat(),
        "payments": [{"payment_id": str(pid), "status": status} for pid, status in payments],
    }
