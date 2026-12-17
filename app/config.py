"""Runtime configuration, read from environment variables."""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # --- storage
    database_url: str = "postgresql+asyncpg://seatrush:seatrush@localhost:5432/seatrush"
    redis_url: str = "redis://localhost:6379/0"
    db_pool_size: int = 10
    db_max_overflow: int = 0
    db_pool_timeout: float = 5.0
    db_command_timeout: float = 5.0

    # --- booking
    # naive | pessimistic | optimistic | conditional | redis
    booking_strategy: str = "naive"
    hold_ttl_seconds: int = 120
    optimistic_max_retries: int = 5

    # --- payments
    payment_url: str = "http://localhost:8001"
    payment_timeout_seconds: float = 2.0
    payment_max_retries: int = 2
    payment_backoff_base_seconds: float = 0.1
    breaker_failure_threshold: int = 5
    breaker_reset_seconds: float = 5.0
    price_cents: int = 5000

    # --- admission control (Phase 5)
    admission_required: bool = False
    admission_secret: str = "dev-only-secret-change-me"
    admission_token_ttl_seconds: int = 120
    admission_window_seconds: int = 300
    admit_per_second: int = 50

    rate_limit_enabled: bool = False
    rate_limit_user_capacity: int = 10
    rate_limit_user_refill_per_second: float = 5.0
    rate_limit_ip_capacity: int = 200
    rate_limit_ip_refill_per_second: float = 100.0
    # Lab setting: take the client IP from the first X-Forwarded-For entry so a
    # load generator on one machine can simulate many IPs. That header is
    # client-controlled, so a real deployment must use the proxy's address.
    trust_forwarded_for: bool = True

    max_concurrency: int = 200

    # --- worker
    reaper_interval_seconds: float = 1.0
    outbox_interval_seconds: float = 0.5
    payment_recovery_interval_seconds: float = 5.0
    payment_recovery_min_age_seconds: float = 15.0


settings = Settings()
