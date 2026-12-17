"""Booking strategies, selected by the BOOKING_STRATEGY environment variable.

The four database strategies share one interface (BookingStrategy). The fifth,
"redis", keeps holds in Redis and lives in redis_strategy.py.
"""

from functools import lru_cache
from importlib import import_module

from app.booking.base import BookingStrategy, SeatUnavailable
from app.config import settings

_REGISTRY = {
    "naive": ("app.booking.naive", "NaiveStrategy"),
    "pessimistic": ("app.booking.pessimistic", "PessimisticStrategy"),
    "optimistic": ("app.booking.optimistic", "OptimisticStrategy"),
    "conditional": ("app.booking.conditional", "ConditionalStrategy"),
}

DB_STRATEGIES = tuple(_REGISTRY)

__all__ = ["DB_STRATEGIES", "BookingStrategy", "SeatUnavailable", "get_strategy"]


@lru_cache
def _load(name: str) -> BookingStrategy:
    if name not in _REGISTRY:
        raise ValueError(f"unknown database booking strategy: {name!r}")
    module, cls = _REGISTRY[name]
    return getattr(import_module(module), cls)()


def get_strategy(name: str | None = None) -> BookingStrategy:
    return _load(name or settings.booking_strategy)
