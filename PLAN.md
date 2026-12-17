# SeatRush: flash-sale ticketing engine

Build plan for Claude Code. Save this file as `PLAN.md` in the repo root.

## 1. What we are building

A backend that sells a small number of seats to a very large burst of buyers. The system must never oversell, never double charge, and must stay responsive during the spike.

The project is built in three versions on purpose. V1 is naive and oversells. V2 is correct but slow. V3 is correct and fast. The measured difference between the versions is the main deliverable, so every version must stay runnable and benchmarkable.

### Success criteria

- Zero oversold seats in every load test from Phase 2 onward.
- Zero payments without a confirmed order, and zero confirmed orders without a payment.
- The system recovers with all invariants intact after an API container, Redis, or the payment service is killed mid-sale.
- `RESULTS.md` holds real measured numbers for V1, V2, and V3.
- The owner can explain every design decision without notes.

## 2. Rules for Claude Code

Follow these for the whole project.

1. **One phase at a time.** Do not start a phase until the previous one meets its acceptance criteria and the owner says "next phase".
2. **Explain before you write.** At the start of each phase, give a short design note: the problem, the options, the choice, and the trade-off. Wait for a go-ahead.
3. **Respect the YOU-WRITE files.** Each phase names files the owner writes by hand. For those files, you provide the function signatures, a docstring spec, and failing tests. You do not write the implementation. After the owner writes it, you review it and point out bugs without rewriting it. Give hints first and a full solution only if asked directly.
4. **Record decisions.** Add one ADR per significant decision in `docs/adr/`, using the format context, options, decision, consequences. Keep each under one page.
5. **Never invent numbers.** Benchmark figures in `RESULTS.md` and the README come only from actual runs on this machine. Include the command and the date for each run.
6. **No scope creep.** No frontend framework, no Kubernetes, no cloud services, no auth beyond a user ID header, no features outside the current phase.
7. **Quiz at the end of each phase.** Ask the owner the phase's interview questions (listed under each phase) and correct the answers.
8. **Windows only.** All commands are PowerShell. No WSL instructions and no bash scripts. Helper scripts are `.ps1` or Python.

## 3. Environment and stack

| Item | Choice |
|---|---|
| Machine | Windows laptop, PowerShell, Docker Desktop |
| Language | Python 3.12 |
| API | FastAPI, uvicorn |
| Database | PostgreSQL 16, SQLAlchemy 2 (async) with asyncpg, Alembic |
| Cache and coordination | Redis 7, with Lua scripts |
| Load balancer | nginx |
| Tests | pytest, pytest-asyncio |
| Load testing | Locust |
| Metrics | Prometheus, Grafana |
| CI | GitHub Actions |
| Cost | Free only. Everything runs locally in Docker Compose. |

The API, Postgres, Redis, nginx, the worker, and the mock payment service all run as Linux containers under Docker Compose. Locust runs on the host.

## 4. Architecture

```
Locust -> nginx -> API x3 (stateless) -> Redis (waiting room, rate limits,
                        |                 seat holds, idempotency cache)
                        +--------------> Postgres (source of truth)
                        +--------------> Mock payment service
Worker: hold reaper, outbox publisher, reconciliation
```

- **API:** stateless FastAPI app. Any replica can serve any request.
- **Postgres:** the source of truth for seats, orders, and payments.
- **Redis:** absorbs the spike. It holds the waiting room, rate-limit buckets, and seat holds. All Redis state can be rebuilt from Postgres.
- **Mock payment service:** a separate small FastAPI app with configurable latency, failure rate, and timeout rate.
- **Worker:** a separate process for expiring holds, publishing the outbox, and reconciling Redis against Postgres.

## 5. Data model

- `events`: id, name, capacity, sale_starts_at.
- `seats`: id, event_id, label, status (`AVAILABLE`, `HELD`, `SOLD`), version, held_by, hold_expires_at.
- `orders`: id, user_id, seat_id, status (`PENDING`, `CONFIRMED`, `CANCELLED`, `EXPIRED`), created_at.
- `payments`: id, order_id, status (`INITIATED`, `SUCCEEDED`, `FAILED`, `REFUNDED`), provider_ref.
- `idempotency_keys`: key, user_id, request_hash, status (`IN_PROGRESS`, `DONE`), response_body, created_at.
- `outbox`: id, type, payload, published_at.

Safety net: a partial unique index on `orders(seat_id) WHERE status = 'CONFIRMED'`. Even if every other layer has a bug, the database refuses a second confirmed order for a seat.

## 6. Invariants

A script, `tools/verify.py`, checks these against Postgres after every load test and chaos test. It exits non-zero on any violation.

- **I1:** no seat has more than one confirmed order.
- **I2:** confirmed orders for an event never exceed its capacity.
- **I3:** every succeeded payment has exactly one confirmed order, and every confirmed order has exactly one succeeded payment.
- **I4:** no seat stays `HELD` past its expiry plus a grace period.
- **I5:** each idempotency key produced at most one order and one payment.

## 7. API

| Method | Path | Purpose |
|---|---|---|
| POST | `/events` | Create an event with N seats |
| GET | `/events/{id}/seats` | Seat availability |
| POST | `/queue/join` | Join the waiting room (Phase 5) |
| GET | `/queue/status` | Position, or an admission token |
| POST | `/holds` | Reserve a specific seat or any seat |
| POST | `/holds/{id}/pay` | Pay for a hold. Requires an `Idempotency-Key` header. |
| GET | `/orders/{id}` | Order status |
| GET | `/metrics` | Prometheus metrics |

The user is identified by an `X-User-Id` header. The booking strategy is selected by a `BOOKING_STRATEGY` environment variable so every version stays benchmarkable.

## 8. Phases

### Phase 0: scaffold (week 1)

**Build**
- Repo layout from section 10.
- Docker Compose with Postgres, Redis, one API container, and a health endpoint.
- Alembic migrations for the data model.
- pytest setup and a GitHub Actions workflow that runs lint and tests.
- `tools/seed.py` to create an event with N seats.

**Acceptance**
- `docker compose up` gives a healthy API.
- CI is green.

**Questions**
- Why is the API stateless, and what would break if it kept state in memory?
- What does a migration tool give you over running SQL by hand?

### Phase 1: V1, the naive version (week 1-2)

**Build**
- `POST /holds` and `POST /holds/{id}/pay` using read-then-write: select the seat, check it is available in Python, then update it. No locks, no versioning.
- Payment is a direct call to the mock payment service with zero failures.
- `tools/verify.py` with invariants I1 and I2.
- A Locust scenario: many users race for 100 seats.

**Acceptance**
- The load test runs and `verify.py` reports oversold seats.
- `RESULTS.md` records the oversell count, throughput, and p50, p95, and p99 latency.

**Questions**
- Walk through the exact interleaving of two requests that oversells a seat.
- What is Postgres's default isolation level, and why does it not prevent this?

### Phase 2: V2, correct in the database (week 2-4)

**Build**
- A `BookingStrategy` interface with three implementations:
  - Pessimistic: `SELECT ... FOR UPDATE`.
  - Optimistic: version column, with retry on conflict.
  - Atomic conditional update: `UPDATE seats SET ... WHERE id = :id AND status = 'AVAILABLE' RETURNING id`.
- "Any seat" booking using `FOR UPDATE SKIP LOCKED`.
- The partial unique index from section 5.
- Concurrency tests that fire 200 simultaneous requests at one seat and assert exactly one wins.
- Benchmark all three strategies with the same Locust scenario.

**YOU-WRITE**
- `app/booking/pessimistic.py`
- `app/booking/optimistic.py`
- `app/booking/conditional.py`

**Acceptance**
- Zero violations from `verify.py` for all three strategies.
- `RESULTS.md` has a comparison table for the three strategies and V1.
- An ADR explains which strategy becomes the default and why.

**Questions**
- When does optimistic locking beat pessimistic locking, and when does it lose?
- What does `SKIP LOCKED` do, and what problem does it solve here?
- Why is the conditional update safe under READ COMMITTED?
- What is connection pool exhaustion, and did you see it in the benchmark?

### Phase 3: holds, payments, and idempotency (week 4-6)

**Build**
- Holds expire after 2 minutes. A reaper in the worker releases expired holds.
- Mock payment service with configurable latency, failure rate, and timeout rate.
- Order state machine: `PENDING` to `CONFIRMED`, `CANCELLED`, or `EXPIRED`. Illegal transitions raise errors.
- Idempotency on `/holds/{id}/pay`: the same key returns the stored response, a concurrent duplicate gets a 409, and the same key with a different body gets a 422.
- Saga for payment: if the payment succeeds but confirmation fails, refund and release the seat. If the payment times out, query the provider for the outcome before deciding.
- Outbox table for "order confirmed" events, published by the worker.
- Add invariants I3, I4, and I5 to `verify.py`.

**YOU-WRITE**
- `app/idempotency.py`
- `app/orders/state_machine.py`

**Acceptance**
- With 20% payment failures and 5% timeouts, the load test passes all five invariants.
- A test that sends the same payment request 50 times concurrently produces one payment.

**Questions**
- Why can't you wrap the payment call and the database update in one transaction?
- What happens if the server crashes after the payment succeeds but before the order is confirmed?
- What is the difference between at-least-once and exactly-once, and which does this system provide?
- Why does the outbox pattern exist?

### Phase 4: V3, fast path in Redis (week 6-7)

**Build**
- Move seat holds to Redis. Postgres is written only at confirmation, still through the conditional update.
- Redis structures per event: a set of available seat IDs, a sorted set of holds scored by expiry time, and a hash of hold owners.
- Lua scripts: `reserve.lua` (specific seat or any seat), `release.lua`, and `confirm.lua`. Each is atomic.
- The reaper moves expired holds back to the available set through `release.lua`.
- Reconciliation job: rebuild Redis state from Postgres on startup and on demand.
- Seat availability endpoint served from Redis.
- Benchmark V3 against V2.

**YOU-WRITE**
- `app/redis/reserve.lua`
- `app/redis/release.lua`

**Acceptance**
- Zero violations from `verify.py`.
- `RESULTS.md` shows V3 against V2 on throughput and p99 latency.
- Flushing Redis mid-test and running reconciliation leaves all invariants intact.

**Questions**
- Why is a Lua script atomic in Redis?
- Redis and Postgres now disagree for short periods. Which one wins, and why is that safe?
- What happens to in-flight holds if Redis loses its data?
- Why not use a distributed lock such as Redlock here?

### Phase 5: admission control (week 7-8)

**Build**
- Virtual waiting room: a Redis sorted set ordered by join time. The worker admits a fixed number of users per second.
- Admitted users get an HMAC-signed admission token with a short expiry. `/holds` rejects requests without a valid token.
- Token-bucket rate limiter per user and per IP, implemented in Lua.
- Backpressure: bounded concurrency in the API, with 429 or 503 responses and a `Retry-After` header when the system is saturated.
- Locust scenario with a bot population that ignores `Retry-After`.

**YOU-WRITE**
- `app/ratelimit/token_bucket.lua`

**Acceptance**
- Users are admitted in join order.
- Database connections and p99 latency stay flat as the simulated crowd grows.
- Bots are throttled without affecting normal users' success rate.

**Questions**
- Compare token bucket, fixed window, and sliding window rate limiting.
- Why shed load at the edge and not at the database?
- How does the waiting room keep ordering fair across three API replicas?
- What stops someone from forging an admission token?

### Phase 6: scale-out and chaos (week 8-9)

**Build**
- Three API replicas behind nginx.
- `tools/chaos.ps1` with scenarios, each run during a load test:
  - Kill one API container.
  - Restart Redis.
  - Pause Postgres for 10 seconds.
  - Take the payment service down for 30 seconds.
- Timeouts, retries with exponential backoff and jitter, and a circuit breaker on the payment client.
- Graceful shutdown so in-flight requests finish.

**Acceptance**
- `verify.py` passes after every chaos scenario.
- `docs/chaos.md` records what happened in each scenario and how the system recovered.

**Questions**
- What does a circuit breaker do, and what are its three states?
- Why add jitter to retries?
- Which failures does this system survive, and which would still lose data?
- Where does this design sit on the CAP trade-off during a Redis outage?

### Phase 7: observability and final results (week 9-10)

**Build**
- Prometheus metrics: request rate, latency histograms, hold success and failure counts, queue length, payment outcomes, and rate-limit rejections.
- A Grafana dashboard, exported as JSON into the repo.
- Final benchmark runs for V1, V2, and V3 with identical scenarios.
- README with the problem, a Mermaid architecture diagram, the results table, the chaos summary, and how to run everything.
- A 2-minute demo script.

**Acceptance**
- A new person can clone the repo and reproduce the results with the README alone.
- `RESULTS.md` is complete and every number has a command and date.

### Optional Phase 8: real usage

Put a minimal registration page in front of the API and use it for a real campus event. Record the real peak traffic and outcome in the README.

## 9. Load test scenarios

All scenarios live in `loadtest/` and take the user count and seat count as parameters.

| Scenario | Description |
|---|---|
| `race` | Every user tries to hold and pay for any seat at once |
| `hot_seat` | Every user targets the same seat |
| `flaky_payments` | `race` with payment failures and timeouts |
| `retry_storm` | Users retry failed requests immediately with the same idempotency key |
| `bots` | A share of users ignore rate limits and `Retry-After` |

Start with 1,000 users for 100 seats, then raise the user count until the laptop is the bottleneck. Record the highest stable level reached. Report that real figure and the machine's specs.

## 10. Repo layout

```
seatrush/
  app/
    main.py
    api/            routes
    booking/        strategies (naive, pessimistic, optimistic, conditional, redis)
    orders/         state machine, saga
    redis/          Lua scripts and client
    ratelimit/
    queue/          waiting room
    idempotency.py
    db/             models, session
  worker/           reaper, outbox, reconciliation
  payment_mock/
  loadtest/
  tools/            seed.py, verify.py, chaos.ps1
  tests/
  docs/adr/
  docs/chaos.md
  migrations/
  docker-compose.yml
  nginx.conf
  RESULTS.md
  PLAN.md
  README.md
```

## 11. Definition of done

- All phases 0 to 7 meet their acceptance criteria.
- `verify.py` passes on every scenario and every chaos test for V2 and V3.
- The owner has written every YOU-WRITE file and answered every phase's questions.
- Resume lines are filled in from `RESULTS.md`, in this shape:
  - "Built a flash-sale ticketing engine handling [N] concurrent buyers for [M] seats with zero oversells, verified by an invariant checker under node, cache, and payment failures."
  - "Cut p99 reservation latency from [X] ms to [Y] ms by moving contention from Postgres row locks to atomic Redis Lua scripts with database reconciliation."
  - "Designed idempotent payment flow with saga compensation, producing zero duplicate charges across [K] retried requests."

## 12. Kickoff prompt

Paste this into Claude Code in the empty repo:

> Read PLAN.md fully. Follow the rules in section 2 for the entire project. Start with Phase 0: give me the design note first, wait for my go-ahead, then build it. Do not write any YOU-WRITE file yourself. Stop at the end of the phase and quiz me on its questions.
