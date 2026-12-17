# ADR 0004: Redis fast path, with Postgres as the arbiter

Date: 2026-11-12 · Phase 4

## Context

In V2 every hold attempt touches Postgres: a row lock or a conditional update, plus an order insert. With 1,000 buyers and 100 seats, at least 900 of those requests are losers that still cost a connection and a round trip. V3 moves that contention out of the database.

## Options

1. Keep holds in Postgres and add read replicas or a bigger pool.
2. A distributed lock per seat (for example Redlock), with the data still in Postgres.
3. Keep hold state itself in Redis and change it with atomic Lua scripts.

## Decision

Option 3.

- Per event, Redis holds a set of available seat ids, a sorted set of holds scored by expiry, a hash of hold owners, and a set of sold seats.
- `reserve.lua`, `release.lua`, `confirm.lua` and `rebuild.lua` each change those structures in one atomic step.
- A hold creates no Postgres rows. The order and payment rows are created when the buyer pays, and the seat goes from `AVAILABLE` straight to `SOLD` through the same conditional `UPDATE` as V2.
- Postgres is the source of truth. If Redis and Postgres disagree, the conditional `UPDATE` and the unique index decide, and the loser is refunded.
- The worker rebuilds any event whose Redis state is missing, from Postgres. Redis runs without persistence so that this path is exercised.

Redlock was rejected because a lock only serialises access to data stored elsewhere: every request would still go to Postgres. It also depends on clocks and timeouts for safety. Here Redis's single-threaded script execution gives the mutual exclusion directly, and correctness never depends on Redis being right.

## Consequences

- Losing requests are answered by Redis alone. Only winners reach Postgres.
- Redis and Postgres disagree for short periods: a seat sold in Postgres may still look held in Redis until `confirm.lua` runs. That is safe because nobody can buy it twice in Postgres.
- If Redis loses its data, in-flight holds are lost. Those buyers get `404 hold_not_found` when they pay, before any charge. Seats sold in Postgres stay sold after the rebuild.
- A buyer whose hold expired in Redis during a slow payment can lose the seat after being charged. The saga refunds them.
- "Postgres is written only at confirmation" is read as "only in the pay step": the payment row must exist before the charge, for crash recovery.
- The Lua scripts cannot be type-checked or linted with the rest of the code. Their tests need a real Redis.
