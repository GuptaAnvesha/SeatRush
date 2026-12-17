"""Prometheus metrics. One uvicorn process per container, so no multiprocess mode."""

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter(
    "seatrush_http_requests_total", "HTTP requests", ["method", "route", "status"]
)
HTTP_LATENCY = Histogram(
    "seatrush_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
IN_FLIGHT = Gauge("seatrush_in_flight_requests", "Requests currently being served")
LOAD_SHED = Counter("seatrush_load_shed_total", "Requests rejected by backpressure")

HOLDS = Counter("seatrush_holds_total", "Hold attempts", ["strategy", "result"])
PAYMENTS = Counter("seatrush_payments_total", "Payment attempts by outcome", ["outcome"])
RATE_LIMITED = Counter("seatrush_rate_limit_rejections_total", "Rate-limit rejections", ["scope"])
DEPENDENCY_ERRORS = Counter(
    "seatrush_dependency_errors_total", "Requests failed by a dependency", ["dependency"]
)

QUEUE_LENGTH = Gauge("seatrush_queue_length", "Users in all waiting rooms")
BREAKER_OPEN = Gauge("seatrush_payment_breaker_open", "1 if the payment circuit is not closed")
