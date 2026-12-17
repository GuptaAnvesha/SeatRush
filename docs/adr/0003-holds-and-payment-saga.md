# ADR 0003: Holds as pending orders, and the payment saga

Date: 2026-11-12 · Phases 1 to 3

## Context

The data model has no `holds` table, but the API has `POST /holds` and `POST /holds/{id}/pay`. Paying involves an external provider, which cannot take part in a database transaction. The process can die at any point between charging the card and recording the result.

## Options

**What a hold is**
1. A new `holds` table.
2. A `PENDING` order plus a seat row in `HELD`. The hold id is the order id.

**How payment and confirmation are tied together**
1. One database transaction held open across the provider call.
2. Charge first, then write everything in one transaction.
3. A saga: record intent, charge, then settle, with compensation.

## Decision

- A hold is a `PENDING` order (option 2). No extra table.
- Payment is a saga (option 3), in `app/orders/saga.py`:
  1. **Prepare**: insert a payment row in `INITIATED` and commit.
  2. **Charge**: call the provider with the payment id as its idempotency reference. No transaction or pooled connection is held.
  3. **Settle**: in one transaction, sell the seat with a conditional `UPDATE`, confirm the order, mark the payment `SUCCEEDED`, and insert an outbox row. If the seat can no longer be sold, refund and mark the payment `REFUNDED` and the order `CANCELLED`.
- A payment still `INITIATED` after 15 seconds is picked up by the worker, which asks the provider for the outcome and runs the same `settle`.
- A declined payment leaves the order `PENDING`, so the user can retry with a new idempotency key until the hold expires.
- Every response to `/pay` is stored against its idempotency key, including errors.

## Consequences

- A crash after a successful charge is repaired within seconds: the order is confirmed, or the charge is refunded.
- No connection is held during the slow provider call, so the pool is not exhausted by payment latency.
- Between charge and settle the system is inconsistent on purpose. Invariant I3 is checked after in-flight payments have settled, not during them.
- The guarantee is at-least-once delivery to the provider plus idempotency on its side, which gives an exactly-once effect. If the provider ignored our reference, retries could double charge.
- A key whose request failed with a 5xx replays that failure. The client must use a new key to try again, and the saga then refunds whichever charge loses.
- A client that pays one hold twice with two keys can be charged twice briefly. The second charge is always refunded.
