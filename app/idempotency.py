"""Idempotency keys for POST /holds/{id}/pay.

YOU-WRITE (PLAN.md, Phase 3). Tests: tests/test_idempotency.py.

The table is `idempotency_keys` (model: app.db.models.IdempotencyKey), with
primary key (user_id, key), a request_hash, a status (IN_PROGRESS or DONE) and
a JSONB response_body.

How the route uses this module (app/api/holds.py)
-------------------------------------------------
    stored = await begin(session, user_id=..., key=..., request_hash=...)
    if stored is not None:
        return stored                      # replay, nothing is executed
    result = ... run the payment saga ...
    await complete(session, user_id=..., key=..., response=StoredResponse(...))

The route passes a session of its own to each call, with no open transaction.

Spec
----
`hash_request(payload)`
    A stable hex digest of a JSON-serialisable dict. Key order must not matter.

`begin(session, *, user_id, key, request_hash) -> StoredResponse | None`
    Claims the key, or reports what already happened to it.
    - Nobody has used (user_id, key): insert a row with status IN_PROGRESS,
      COMMIT, and return None. The caller now owns the key.
    - A row exists with a different request_hash: raise IdempotencyMismatch
      (the route answers 422).
    - A row exists, same hash, status IN_PROGRESS: raise IdempotencyConflict
      (the route answers 409).
    - A row exists, same hash, status DONE: return its StoredResponse.
    Fifty concurrent calls with the same new key: exactly one returns None.
    The claim must be committed before `begin` returns, or the other
    forty-nine cannot see it.

`complete(session, *, user_id, key, response) -> None`
    Set the row to DONE, store the response, COMMIT.

Hints (read only when stuck)
----------------------------
- "Check whether a row exists, then insert" is the same read-then-write bug
  as V1. Let the primary key decide who wins:
  `sqlalchemy.dialects.postgresql.insert(...).on_conflict_do_nothing()` plus
  `.returning(...)` tells you in one statement whether you were first.
- `hashlib.sha256(json.dumps(payload, sort_keys=True).encode())`.
- Store the response as {"status_code": ..., "body": ...} in response_body.
- Optional extension, not tested: a server that crashes between `begin` and
  `complete` leaves the key IN_PROGRESS for ever. How would you let a later
  request take over a row that has been IN_PROGRESS for too long, and what
  would that risk?

Until you write this, the route catches NotImplementedError and runs the
payment without idempotency protection, logging a warning.
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession


class IdempotencyConflict(Exception):
    """Another request with this key is still in progress (HTTP 409)."""


class IdempotencyMismatch(Exception):
    """The key was already used with a different request (HTTP 422)."""


@dataclass(frozen=True)
class StoredResponse:
    status_code: int
    body: dict


def hash_request(payload: dict) -> str:
    raise NotImplementedError("YOU-WRITE: app/idempotency.py")


async def begin(
    session: AsyncSession, *, user_id: str, key: str, request_hash: str
) -> StoredResponse | None:
    raise NotImplementedError("YOU-WRITE: app/idempotency.py")


async def complete(
    session: AsyncSession, *, user_id: str, key: str, response: StoredResponse
) -> None:
    raise NotImplementedError("YOU-WRITE: app/idempotency.py")
