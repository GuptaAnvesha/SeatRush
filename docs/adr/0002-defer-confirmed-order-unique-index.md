# ADR 0002: The confirmed-order unique index, and how V1 runs without it

Date: 2026-11-11 · Phase 0, revised 2026-11-12

## Context

PLAN.md section 5 lists a safety net: a partial unique index on `orders(seat_id) WHERE status = 'CONFIRMED'`. Phase 1's acceptance criterion is that V1 oversells and `verify.py` reports it.

With the index in place, Postgres rejects the second confirmed order for a seat, and V1 cannot show the failure it exists to show.

## Options

1. Never add the index, to keep V1 honest.
2. Add it in a migration, and remove it only while benchmarking V1.
3. Keep V1 on a separate database that is migrated only to revision `0001`.

## Decision

Option 2. Migration `0002` creates the index, so every normal deployment has it. `tools/reset.py --strategy naive` drops it before a V1 benchmark, and `tools/reset.py` with any other strategy recreates it. `tools\bench.ps1` always calls `reset` with the strategy being benchmarked, so the index state follows the strategy automatically.

## Consequences

- V1 can oversell during its benchmark, so its numbers are honest.
- V2 and V3 always run with the index. If one of them has a bug, the database refuses the double booking and the saga refunds the second buyer.
- After a V1 run the database contains duplicate confirmed orders, so the index cannot be recreated until the data is wiped. `reset` truncates first for that reason.
- Running the naive strategy without going through `reset` leaves the index in place. V1 then still double-holds seats, but the second confirmation fails and is refunded. That is not a valid V1 benchmark.
