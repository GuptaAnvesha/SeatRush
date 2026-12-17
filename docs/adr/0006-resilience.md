# ADR 0006: Timeouts, retries and the circuit breaker

Date: 2026-11-12 · Phase 6

## Context

The payment provider is the slowest and least reliable dependency. Postgres and Redis can also pause or restart during a sale. A request that waits for ever on any of them holds a concurrency slot and possibly a database connection.

## Options

1. No timeouts; trust the dependencies.
2. Timeouts only.
3. Timeouts, bounded retries with backoff and jitter, and a circuit breaker.

## Decision

Option 3, in `app/payments/client.py` and `app/payments/breaker.py`.

- Every provider call has a 2 second timeout.
- Connection errors and 5xx responses are retried up to twice, waiting a random time in `[0, base * 2^attempt]` (full jitter). This is safe because the provider deduplicates on our payment id.
- A timeout is not retried. The charge may have happened, so the client asks the provider for the outcome instead.
- After 5 consecutive failures the breaker opens for 5 seconds and calls fail immediately with `503`. Then one probe is allowed (half-open): success closes the breaker, failure reopens it.
- Database statements time out after 5 seconds, and a request that cannot get a pooled connection within 5 seconds gets a `503`.
- uvicorn finishes in-flight requests on `SIGTERM` (20 seconds), and Compose waits 30 seconds before killing a container.

## Consequences

- When the provider is down, buyers get a fast `503` with `Retry-After` and keep their holds, instead of piling up behind timeouts.
- Jitter spreads retries out. Without it, every request that failed at the same moment retries at the same moment.
- Breaker state is per replica. Each replica needs its own 5 failures to notice an outage. That costs a few calls and avoids shared state.
- With a 5% simulated timeout rate the breaker rarely opens, because any success resets the count. A much higher timeout rate would open it and reduce throughput, which is the intended behaviour.
- During a Redis outage in V3 the system refuses new holds (`503`) and does not fall back to Postgres. It chooses consistency over availability for the hold path; payments for orders already in Postgres can still settle.
- Data that can still be lost: holds in Redis when Redis restarts (by design), and the mock provider's memory when it restarts. Postgres is a single node with a local volume, so losing that disk loses everything.
