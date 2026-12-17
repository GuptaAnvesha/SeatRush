"""GET /metrics for Prometheus."""

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.exceptions import RedisError

from app.metrics import BREAKER_OPEN, QUEUE_LENGTH
from app.orders import saga
from app.queue.waiting_room import QUEUE_LENGTH_KEY
from app.redis.client import redis_client

router = APIRouter(tags=["metrics"])


@router.get("/metrics")
async def metrics() -> Response:
    # The worker publishes the total queue length; every replica reports it.
    try:
        QUEUE_LENGTH.set(int(await redis_client.get(QUEUE_LENGTH_KEY) or 0))
    except RedisError:
        pass
    breaker = getattr(saga.payment_client, "breaker", None)
    if breaker is not None:
        BREAKER_OPEN.set(0 if breaker.state == "closed" else 1)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
