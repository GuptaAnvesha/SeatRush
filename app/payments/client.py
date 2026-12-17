"""HTTP client for the payment provider.

Every charge carries a `reference` (our payment id). The provider treats it as
an idempotency key, which is what makes retries safe.

- Connection errors and 5xx responses are retried with exponential backoff and
  full jitter.
- A timeout is not retried: the charge may or may not have happened, so we ask
  the provider for the outcome instead.
- A circuit breaker stops us from queueing calls onto a provider that is down.
"""

import asyncio
import random
from dataclasses import dataclass
from enum import StrEnum

import httpx

from app.config import settings
from app.payments.breaker import CircuitBreaker, CircuitOpen


class ChargeStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    # Nothing was sent (circuit open), so the charge certainly did not happen.
    NOT_ATTEMPTED = "NOT_ATTEMPTED"
    # We cannot tell. The payment stays INITIATED and the worker resolves it.
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ChargeResult:
    status: ChargeStatus
    provider_ref: str | None = None


class PaymentUnavailable(Exception):
    """Retries were exhausted without a usable response."""


class PaymentClient:
    def __init__(self) -> None:
        self._http = httpx.AsyncClient(
            base_url=settings.payment_url, timeout=settings.payment_timeout_seconds
        )
        self.breaker = CircuitBreaker(
            failure_threshold=settings.breaker_failure_threshold,
            reset_seconds=settings.breaker_reset_seconds,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        """One logical call. Raises CircuitOpen only if nothing was sent at all."""
        retries = settings.payment_max_retries
        for attempt in range(retries + 1):
            if not self.breaker.allow():
                if attempt == 0:
                    raise CircuitOpen()
                raise PaymentUnavailable("circuit opened during retries")
            try:
                response = await self._http.request(method, path, **kwargs)
            except httpx.TimeoutException:
                self.breaker.record_failure()
                raise
            except httpx.TransportError:
                self.breaker.record_failure()
            else:
                if response.status_code < 500:
                    self.breaker.record_success()
                    return response
                self.breaker.record_failure()

            if attempt < retries:
                # Full jitter: a random wait in [0, base * 2^attempt]. Without
                # it, every request that failed together retries together.
                ceiling = settings.payment_backoff_base_seconds * (2**attempt)
                await asyncio.sleep(random.uniform(0, ceiling))
        raise PaymentUnavailable(f"{method} {path} failed after {retries + 1} attempts")

    async def charge(self, reference: str, amount_cents: int) -> ChargeResult:
        try:
            response = await self._request(
                "POST", "/charges", json={"reference": reference, "amount_cents": amount_cents}
            )
        except CircuitOpen:
            return ChargeResult(ChargeStatus.NOT_ATTEMPTED)
        except httpx.TimeoutException:
            return await self.lookup(reference)
        except PaymentUnavailable:
            return ChargeResult(ChargeStatus.UNKNOWN)
        return self._parse(response)

    async def lookup(self, reference: str) -> ChargeResult:
        """Ask the provider what happened to a charge."""
        try:
            response = await self._request("GET", f"/charges/{reference}")
        except (CircuitOpen, PaymentUnavailable, httpx.TimeoutException):
            return ChargeResult(ChargeStatus.UNKNOWN)
        if response.status_code == 404:
            # The provider never saw it, so no money moved.
            return ChargeResult(ChargeStatus.FAILED)
        return self._parse(response)

    async def refund(self, reference: str) -> bool:
        try:
            response = await self._request("POST", f"/charges/{reference}/refund")
        except (CircuitOpen, PaymentUnavailable, httpx.TimeoutException):
            return False
        return response.status_code == 200

    @staticmethod
    def _parse(response: httpx.Response) -> ChargeResult:
        try:
            body = response.json()
        except ValueError:
            return ChargeResult(ChargeStatus.UNKNOWN)
        status = body.get("status")
        if status == "SUCCEEDED":
            return ChargeResult(ChargeStatus.SUCCEEDED, body.get("provider_ref"))
        if status in ("FAILED", "REFUNDED"):
            return ChargeResult(ChargeStatus.FAILED, body.get("provider_ref"))
        # PENDING at the provider, a 409 for an in-flight duplicate, or
        # anything unexpected: do not guess.
        return ChargeResult(ChargeStatus.UNKNOWN)
