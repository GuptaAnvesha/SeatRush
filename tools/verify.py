"""Invariant checker (PLAN.md section 6).

Usage (PowerShell):
    docker compose run --rm -T api python -m tools.verify
    docker compose run --rm -T api python -m tools.verify --only I1,I2
    docker compose run --rm -T api python -m tools.verify --payment-url http://payment:8001

Checks Postgres, the source of truth. Exits 0 if every checked invariant
holds and 1 if any is violated.

  I1  no seat has more than one confirmed order
  I2  confirmed orders for an event never exceed its capacity
  I3  every succeeded payment has exactly one confirmed order, and every
      confirmed order has exactly one succeeded payment
  I4  no seat stays HELD past its expiry plus a grace period
  I5  each idempotency key produced at most one order and one payment

With --payment-url it also compares the provider's count of successful charges
with ours. This is extra evidence against double charging, not one of the five
invariants, because the mock provider forgets everything when it restarts.
"""

import argparse
import asyncio
import sys

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.session import engine

CHECKS: dict[str, tuple[str, str]] = {
    "I1": (
        "no seat has more than one confirmed order",
        """
        SELECT seat_id, count(*) AS confirmed_orders
          FROM orders
         WHERE status = 'CONFIRMED'
         GROUP BY seat_id
        HAVING count(*) > 1
        """,
    ),
    "I2": (
        "confirmed orders never exceed capacity",
        """
        SELECT e.id AS event_id, e.capacity, count(o.id) AS confirmed_orders
          FROM events e
          JOIN seats s ON s.event_id = e.id
          JOIN orders o ON o.seat_id = s.id AND o.status = 'CONFIRMED'
         GROUP BY e.id, e.capacity
        HAVING count(o.id) > e.capacity
        """,
    ),
    "I3": (
        "succeeded payments and confirmed orders match one to one",
        """
        SELECT 'succeeded payment without confirmed order' AS problem, p.id::text AS id
          FROM payments p
          JOIN orders o ON o.id = p.order_id
         WHERE p.status = 'SUCCEEDED' AND o.status <> 'CONFIRMED'
        UNION ALL
        SELECT 'confirmed order with ' || count(p.id) || ' succeeded payments', o.id::text
          FROM orders o
          LEFT JOIN payments p ON p.order_id = o.id AND p.status = 'SUCCEEDED'
         WHERE o.status = 'CONFIRMED'
         GROUP BY o.id
        HAVING count(p.id) <> 1
        """,
    ),
    "I4": (
        "no seat is HELD past its expiry plus grace",
        """
        SELECT id AS seat_id, held_by, hold_expires_at
          FROM seats
         WHERE status = 'HELD'
           AND hold_expires_at < now() - make_interval(secs => :grace)
        """,
    ),
    "I5": (
        "each idempotency key produced at most one order and one payment",
        """
        SELECT o.user_id, p.idempotency_key,
               count(*) AS payments, count(DISTINCT p.order_id) AS orders
          FROM payments p
          JOIN orders o ON o.id = p.order_id
         WHERE p.idempotency_key IS NOT NULL
         GROUP BY o.user_id, p.idempotency_key
        HAVING count(*) > 1
        """,
    ),
}

_SUMMARY = """
SELECT (SELECT count(*) FROM seats) AS seats,
       (SELECT count(*) FROM seats WHERE status = 'SOLD') AS seats_sold,
       (SELECT count(*) FROM seats WHERE status = 'HELD') AS seats_held,
       (SELECT count(*) FROM orders WHERE status = 'CONFIRMED') AS orders_confirmed,
       (SELECT count(*) FROM payments WHERE status = 'SUCCEEDED') AS payments_succeeded,
       (SELECT count(*) FROM payments WHERE status = 'REFUNDED') AS payments_refunded,
       (SELECT count(*) FROM payments WHERE status = 'INITIATED') AS payments_initiated
"""


async def run_checks(
    conn: AsyncConnection, only: list[str] | None = None, grace_seconds: float = 10.0
) -> dict[str, list[dict]]:
    """Return {invariant: [violating rows]} for each checked invariant."""
    results: dict[str, list[dict]] = {}
    for name, (_, sql) in CHECKS.items():
        if only and name not in only:
            continue
        params = {"grace": float(grace_seconds)} if ":grace" in sql else {}
        rows = await conn.execute(text(sql), params)
        results[name] = [dict(row._mapping) for row in rows]
    return results


async def _provider_check(url: str, ours: int) -> bool:
    try:
        async with httpx.AsyncClient(base_url=url, timeout=5) as client:
            stats = (await client.get("/stats")).json()
    except (httpx.HTTPError, ValueError) as exc:
        print(f"  provider check skipped: {type(exc).__name__}")
        return True
    theirs = stats.get("SUCCEEDED", 0)
    ok = theirs == ours
    mark = "ok  " if ok else "FAIL"
    print(f"  {mark} provider holds {theirs} un-refunded charges; we recorded {ours} succeeded")
    return ok


async def _main(only: list[str] | None, grace: float, payment_url: str | None) -> int:
    async with engine.connect() as conn:
        summary = dict((await conn.execute(text(_SUMMARY))).one()._mapping)
        results = await run_checks(conn, only, grace)
    await engine.dispose()

    print("summary: " + ", ".join(f"{key}={value}" for key, value in summary.items()))
    failed = False
    for name, rows in results.items():
        description = CHECKS[name][0]
        if not rows:
            print(f"  ok   {name}: {description}")
            continue
        failed = True
        print(f"  FAIL {name}: {description} ({len(rows)} violation(s))")
        for row in rows[:5]:
            print(f"         {row}")
        if len(rows) > 5:
            print(f"         ... and {len(rows) - 5} more")

    oversold = sum(row["confirmed_orders"] - 1 for row in results.get("I1", []))
    if "I1" in results:
        print(f"oversold seats: {len(results['I1'])}; extra confirmed orders: {oversold}")

    if payment_url and not await _provider_check(payment_url, summary["payments_succeeded"]):
        failed = True

    print("RESULT: " + ("VIOLATIONS FOUND" if failed else "all checked invariants hold"))
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check SeatRush invariants against Postgres.")
    parser.add_argument("--only", default="", help="comma-separated subset, e.g. I1,I2")
    parser.add_argument("--grace", type=float, default=10.0, help="I4 grace period in seconds")
    parser.add_argument("--payment-url", default=None, help="also compare with the provider")
    args = parser.parse_args()
    subset = [name.strip().upper() for name in args.only.split(",") if name.strip()] or None
    sys.exit(asyncio.run(_main(subset, args.grace, args.payment_url)))
