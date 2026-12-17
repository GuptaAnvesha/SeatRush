# ADR 0005: Admission control at the edge

Date: 2026-11-12 · Phase 5

## Context

A flash sale brings far more people than seats. Letting them all reach the booking path at once wastes capacity on requests that are bound to lose and can exhaust database connections. Bots make this worse by ignoring every polite signal.

## Options

**Queue ordering**
1. Score queue entries with the API replica's clock.
2. Score them with a counter that only Redis increments.

**Proof of admission**
1. A server-side session looked up on every request.
2. A signed token the client presents.

**Rate limiting**
1. Fixed window counters.
2. Sliding window log.
3. Token bucket.

## Decision

- **Waiting room**: a Redis sorted set per event. `join.lua` assigns each user the next value of a Redis counter. The worker admits a fixed number of users per second with `admit.lua`.
- **Admission token**: HMAC-SHA256 over the user id, event id and an expiry, signed with a server secret. `POST /holds` verifies it without any lookup.
- **Rate limit**: a token bucket per user and per IP, in Lua, using Redis's clock.
- **Backpressure**: each replica serves at most `MAX_CONCURRENCY` requests at once and answers `503` with `Retry-After` beyond that.

## Consequences

- Ordering is fair across replicas: it is the order in which Redis executed the joins, and replica clocks play no part.
- Any replica can check a token issued by any other, and a token cannot be forged or altered without the secret. A token can be replayed by its own user until it expires, which is acceptable because it is bound to that user and event.
- The crowd waits in Redis. Database connections are used only by admitted users, so their number is bounded by the admission rate and not by the crowd size.
- Token buckets allow a short burst and then a steady rate. Fixed windows allow double the rate across a window boundary, and a sliding log costs memory per request.
- The limiter fails open if Redis is unreachable. A sale that keeps running unthrottled was judged better than one that stops.
- The per-IP limit trusts the first `X-Forwarded-For` entry so one laptop can simulate many clients. That header is client-controlled. A real deployment must use the address seen by the proxy.
- Exactly one worker may run the admission loop, or the admission rate doubles.
