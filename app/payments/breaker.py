"""A small circuit breaker.

closed     normal operation; consecutive failures are counted.
open       calls are refused immediately until `reset_seconds` have passed.
half_open  one probe call is let through. Success closes the circuit,
           failure opens it again.

State is per process. Three API replicas each learn about an outage on their
own, which costs a few extra failed calls and needs no coordination.
"""

import time
from collections.abc import Callable


class CircuitOpen(Exception):
    """The breaker refused the call without contacting the provider."""


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = 5,
        reset_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.reset_seconds = reset_seconds
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None
        self._probe_in_flight = False

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if self._clock() - self._opened_at >= self.reset_seconds:
            return "half_open"
        return "open"

    def allow(self) -> bool:
        """May a call go out right now? In half_open only one probe may."""
        state = self.state
        if state == "closed":
            return True
        if state == "open":
            return False
        if self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._probe_in_flight = False

    def record_failure(self) -> None:
        if self._opened_at is not None:
            # The half-open probe failed: stay open for another full period.
            self._opened_at = self._clock()
            self._probe_in_flight = False
            return
        self._failures += 1
        if self._failures >= self.failure_threshold:
            self._opened_at = self._clock()
