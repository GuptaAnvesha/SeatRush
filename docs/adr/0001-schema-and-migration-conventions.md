# ADR 0001: Schema and migration conventions

Date: 2026-11-11 · Phase 0

## Context

The schema will change in most phases, and from Phase 6 three API replicas start at once. We need to decide how migrations are applied, how status columns are typed, and what kind of primary keys to use.

## Options

**Applying migrations**
1. Run `alembic upgrade head` inside the API at startup.
2. Run it as a one-shot Compose service (`migrate`) that the API waits on.

**Status columns**
1. Postgres `ENUM` types.
2. `TEXT` with a `CHECK` constraint.

**Primary keys**
1. Integers everywhere.
2. Integers for internal rows, UUIDs for rows clients refer to.

## Decision

- Migrations run in a one-shot `migrate` service. The API depends on it with `condition: service_completed_successfully`.
- Status columns are `TEXT` + `CHECK`. The allowed values come from `StrEnum` classes in `app/db/models.py`.
- `events`, `seats` and `outbox` use `BIGINT` identity keys. `orders` and `payments` use UUIDs generated in the application.
- `idempotency_keys` has the composite key `(user_id, key)`, so a key is scoped to its user.
- A test (`test_migrations_match_models`) fails if the models and the migrated schema drift apart.

## Consequences

- Replicas never race to migrate, and a failed migration stops the API from starting at all.
- Adding a status value is an ordinary migration that replaces a `CHECK`; no `ALTER TYPE`.
- A typo in a status string is caught by the database, not by the type system.
- Order ids are not guessable and can be created before the row is inserted. The outbox keeps an ordered integer id so the publisher can read rows in insertion order.
- Deploying needs one extra step (`migrate`) before the API.
