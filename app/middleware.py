"""Backpressure and request metrics, as one pure ASGI middleware.

Backpressure: each replica serves at most `max_concurrency` requests at once.
Beyond that it answers 503 with Retry-After immediately. A fast "not now" is
better than a slow timeout, and it keeps the queue of waiting work out of the
connection pool and the database.

The in-flight counter is per process on purpose. It measures this replica's
own load; it is not shared business state.
"""

import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.metrics import HTTP_LATENCY, HTTP_REQUESTS, IN_FLIGHT, LOAD_SHED

EXEMPT_PATHS = frozenset({"/healthz", "/readyz", "/metrics"})


class LoadShedMiddleware:
    def __init__(self, app: ASGIApp, max_concurrency: int) -> None:
        self.app = app
        self.max_concurrency = max_concurrency
        self.in_flight = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return

        method = scope["method"]
        if self.in_flight >= self.max_concurrency:
            LOAD_SHED.inc()
            HTTP_REQUESTS.labels(method, "shed", "503").inc()
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"retry-after", b"1"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b'{"detail":"overloaded"}'})
            return

        self.in_flight += 1
        IN_FLIGHT.set(self.in_flight)
        started = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            self.in_flight -= 1
            IN_FLIGHT.set(self.in_flight)
            # FastAPI stores the matched route in the scope; using its path
            # template keeps label cardinality bounded (/holds/{hold_id}/pay).
            route = getattr(scope.get("route"), "path", "unmatched")
            HTTP_REQUESTS.labels(method, route, str(status)).inc()
            HTTP_LATENCY.labels(method, route).observe(time.perf_counter() - started)
