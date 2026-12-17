# SeatRush

A flash-sale ticketing engine: a few seats, a very large burst of buyers. It must never sell a seat twice, never charge without confirming, and stay responsive during the spike.

It is built in three versions so the difference can be measured:

| Version | `BOOKING_STRATEGY` | Idea |
|---|---|---|
| V1 | `naive` | Read, check in Python, write. Oversells. |
| V2 | `pessimistic`, `optimistic`, `conditional` | Correct in Postgres, three ways. |
| V3 | `redis` | Holds in Redis with atomic Lua scripts; Postgres only at payment. |

The build plan is in [PLAN.md](PLAN.md). Design decisions are in [docs/adr](docs/adr).

## Status

All code for phases 0 to 7 is written. **Nothing has been run end to end yet**, so there are no results. Eight files are left for the project owner to write by hand:

| File | Phase | Until it is written |
|---|---|---|
| `app/booking/pessimistic.py` | 2 | That strategy returns 500 |
| `app/booking/optimistic.py` | 2 | That strategy returns 500 |
| `app/booking/conditional.py` | 2 | That strategy returns 500 |
| `app/orders/state_machine.py` | 3 | Order transitions are unchecked (warning logged) |
| `app/idempotency.py` | 3 | Payments are not idempotent (warning logged) |
| `app/redis/reserve.lua` | 4 | The `redis` strategy returns 503 |
| `app/redis/release.lua` | 4 | Redis holds never expire |
| `app/ratelimit/token_bucket.lua` | 5 | Rate limiting lets everything through |

Each has a spec in its docstring and tests marked `you_write`. V1 (`naive`) runs without any of them.

## Architecture

```mermaid
flowchart LR
    L[Locust on host] --> N[nginx :8000]
    N --> A1[API replica]
    N --> A2[API replica]
    N --> A3[API replica]
    A1 & A2 & A3 --> R[(Redis: waiting room, rate limits, seat holds)]
    A1 & A2 & A3 --> P[(Postgres: source of truth)]
    A1 & A2 & A3 --> M[Mock payment service :8001]
    W[Worker: reaper, outbox, payment recovery, reconciliation, admission] --> R
    W --> P
    W --> M
    PR[Prometheus] -. scrapes /metrics .-> A1 & A2 & A3
    G[Grafana :3000] --> PR
```

- **API**: stateless FastAPI. Any replica can serve any request.
- **Postgres**: the source of truth for seats, orders and payments.
- **Redis**: absorbs the spike. Everything in it can be rebuilt from Postgres.
- **Worker**: expires holds, publishes the outbox, settles stuck payments, rebuilds Redis, admits users from the waiting room.

## Requirements

- Windows with PowerShell and Docker Desktop.
- Python on the host, only for Locust: `pip install -r requirements-loadtest.txt`.
- About 10 GB of free disk for images and the database volume.

All commands below are PowerShell, run from the repo root.

## Run

```powershell
docker compose up -d --build --wait
Invoke-RestMethod http://localhost:8000/readyz
```

`migrate` applies the Alembic migrations and exits. The API (3 replicas), worker, payment mock and nginx start after it. nginx on port 8000 is the only public entry point.

Pick a strategy by setting the variable before `up`:

```powershell
$env:BOOKING_STRATEGY = "conditional"; docker compose up -d --wait
```

With Prometheus (http://localhost:9090) and Grafana (http://localhost:3000):

```powershell
docker compose --profile obs up -d --build --wait
```

## Try it by hand

```powershell
$event = Invoke-RestMethod -Method Post http://localhost:8000/events -ContentType application/json -Body '{"name":"Demo","seats":5}'
$user = @{ "X-User-Id" = "alice" }
$hold = Invoke-RestMethod -Method Post http://localhost:8000/holds -Headers $user -ContentType application/json -Body "{`"event_id`":$($event.event_id)}"
Invoke-RestMethod -Method Post "http://localhost:8000/holds/$($hold.hold_id)/pay" -Headers ($user + @{ "Idempotency-Key" = [guid]::NewGuid().ToString() })
Invoke-RestMethod "http://localhost:8000/events/$($event.event_id)/seats"
```

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/events` | Create an event with N seats |
| GET | `/events/{id}/seats` | Seat counts and a sample of available seat ids |
| POST | `/queue/join` | Join the waiting room |
| GET | `/queue/status?event_id=` | Position, or an admission token |
| POST | `/holds` | Reserve a specific seat or any seat |
| POST | `/holds/{id}/pay` | Pay for a hold; needs an `Idempotency-Key` header |
| GET | `/orders/{id}` | Order status |
| GET | `/metrics` | Prometheus metrics |
| GET | `/healthz`, `/readyz` | Liveness and readiness |

Every call except `/events`, health and metrics needs an `X-User-Id` header.

## Benchmark

One run resets the data, seeds an event, runs a Locust scenario and checks the invariants:

```powershell
.\tools\bench.ps1 -Strategy naive       -Scenario race -Users 1000 -Seats 100
.\tools\bench.ps1 -Strategy conditional -Scenario race -Users 1000 -Seats 100
.\tools\bench.ps1 -Strategy redis       -Scenario race -Users 1000 -Seats 100
.\tools\bench.ps1 -Strategy redis       -Scenario flaky_payments
.\tools\bench.ps1 -Strategy redis       -Scenario bots -Admission -Users 5000
```

Scenarios: `race`, `hot_seat`, `flaky_payments`, `retry_storm`, `bots` (see [loadtest/README.md](loadtest/README.md)). The script prints the command, the date and the CSV file to copy into [RESULTS.md](RESULTS.md).

For the naive strategy the script drops the safety-net index and checks only I1 and I2, because V1 is expected to fail them ([ADR 0002](docs/adr/0002-defer-confirmed-order-unique-index.md)).

## Invariants

```powershell
docker compose run --rm -T api python -m tools.verify
```

| | Invariant |
|---|---|
| I1 | No seat has more than one confirmed order |
| I2 | Confirmed orders for an event never exceed its capacity |
| I3 | Succeeded payments and confirmed orders match one to one |
| I4 | No seat stays `HELD` past its expiry plus a grace period |
| I5 | Each idempotency key produced at most one order and one payment |

The script exits non-zero on any violation.

## Chaos

```powershell
.\tools\chaos.ps1 -Scenario kill-api
.\tools\chaos.ps1 -Scenario restart-redis
.\tools\chaos.ps1 -Scenario pause-postgres
.\tools\chaos.ps1 -Scenario payment-down
.\tools\chaos.ps1 -Scenario all
```

Each one breaks something in the middle of a load test and then runs the invariant checker. Record what happens in [docs/chaos.md](docs/chaos.md).

## Results

Not measured yet. See [RESULTS.md](RESULTS.md).

## Lint and test

Tests use real Postgres and Redis, a separate `seatrush_test` database and Redis database 15.

```powershell
docker compose run --rm api ruff check .
docker compose run --rm api ruff format --check .
docker compose run --rm api pytest -m "not you_write"    # everything that should pass today
docker compose run --rm api pytest                       # includes the YOU-WRITE tests
docker compose run --rm api pytest tests/test_strategies.py -k conditional
```

The image is built from the working tree, so rebuild after editing code:

```powershell
docker compose build; docker compose up -d --wait
```

## Stop

```powershell
docker compose --profile obs down        # keep data
docker compose --profile obs down -v     # delete the database volume too
```

## Layout

```
app/            API, booking strategies, saga, Redis scripts, queue, rate limit
worker/         reaper, outbox publisher, payment recovery, reconciliation, admission
payment_mock/   mock payment provider
loadtest/       Locust scenarios
tools/          seed.py, reset.py, verify.py, bench.ps1, chaos.ps1
tests/          pytest suite
migrations/     Alembic
observability/  Prometheus config and Grafana dashboard
docs/           ADRs, chaos log, demo script
```
