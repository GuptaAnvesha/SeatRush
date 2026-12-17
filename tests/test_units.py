"""Pure unit tests: no database or Redis needed."""

from app.config import settings
from app.payments.breaker import CircuitBreaker
from app.queue.token import issue_token, verify_token


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _breaker(clock: FakeClock) -> CircuitBreaker:
    return CircuitBreaker(failure_threshold=3, reset_seconds=10, clock=clock)


def test_breaker_opens_after_consecutive_failures():
    breaker = _breaker(FakeClock())
    for _ in range(2):
        breaker.record_failure()
    assert breaker.state == "closed" and breaker.allow()

    breaker.record_failure()
    assert breaker.state == "open"
    assert not breaker.allow()


def test_breaker_success_resets_the_failure_count():
    breaker = _breaker(FakeClock())
    breaker.record_failure()
    breaker.record_failure()
    breaker.record_success()
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.state == "closed"


def test_breaker_half_open_lets_one_probe_through():
    clock = FakeClock()
    breaker = _breaker(clock)
    for _ in range(3):
        breaker.record_failure()

    clock.now = 10
    assert breaker.state == "half_open"
    assert breaker.allow()  # the probe
    assert not breaker.allow()  # everyone else still waits

    breaker.record_success()
    assert breaker.state == "closed" and breaker.allow()


def test_breaker_failed_probe_reopens_for_a_full_period():
    clock = FakeClock()
    breaker = _breaker(clock)
    for _ in range(3):
        breaker.record_failure()

    clock.now = 10
    assert breaker.allow()
    breaker.record_failure()
    assert breaker.state == "open"

    clock.now = 19
    assert not breaker.allow()
    clock.now = 20
    assert breaker.allow()


def test_token_round_trip():
    token = issue_token("alice", 7)
    assert verify_token(token, "alice", 7)


def test_token_is_bound_to_user_and_event():
    token = issue_token("alice", 7)
    assert not verify_token(token, "bob", 7)
    assert not verify_token(token, "alice", 8)


def test_expired_token_is_rejected():
    assert not verify_token(issue_token("alice", 7, ttl_seconds=-1), "alice", 7)


def test_tampered_or_malformed_token_is_rejected():
    token = issue_token("alice", 7)
    payload, signature = token.split(".")
    forged_payload = issue_token("mallory", 7).split(".")[0]

    assert not verify_token(f"{forged_payload}.{signature}", "mallory", 7)
    assert not verify_token(f"{payload}.{signature[:-2]}AA", "alice", 7)
    assert not verify_token("not-a-token", "alice", 7)
    assert not verify_token("", "alice", 7)
    assert not verify_token(None, "alice", 7)


def test_token_signed_with_another_secret_is_rejected(monkeypatch):
    token = issue_token("alice", 7)
    monkeypatch.setattr(settings, "admission_secret", "a-different-secret")
    assert not verify_token(token, "alice", 7)
