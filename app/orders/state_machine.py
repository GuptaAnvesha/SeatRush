"""Order state machine.

YOU-WRITE (PLAN.md, Phase 3). Tests: tests/test_state_machine.py.

Spec
----
Legal transitions:

    PENDING -> CONFIRMED
    PENDING -> CANCELLED
    PENDING -> EXPIRED

CONFIRMED, CANCELLED and EXPIRED are terminal: nothing leaves them.
A transition from a state to itself is illegal too (PENDING -> PENDING).

`transition(current, target)`
    Returns `target` as an OrderStatus if the move is legal.
    Raises IllegalTransition otherwise. The message must name both states.
    Both arguments may be OrderStatus members or their string values
    ("PENDING"), because the ORM hands back plain strings.
    An unknown status string raises ValueError.

`is_terminal(status)`
    True for CONFIRMED, CANCELLED and EXPIRED.

This module is pure: no database, no I/O.

Until you write it, app/orders/saga.py falls back to assigning the status
directly and logs a warning, so V1 and V2 can still be benchmarked.

Hints (read only when stuck)
----------------------------
- A dict from state to the set of states it may move to is enough.
- `OrderStatus("PENDING")` converts a string and raises ValueError for junk.
- Why is refusing CONFIRMED -> CANCELLED here useful even though the saga
  "should never" attempt it?
"""

from app.db.models import OrderStatus


class IllegalTransition(Exception):
    """An order was asked to make a move the state machine does not allow."""


def transition(current: OrderStatus | str, target: OrderStatus | str) -> OrderStatus:
    raise NotImplementedError("YOU-WRITE: app/orders/state_machine.py")


def is_terminal(status: OrderStatus | str) -> bool:
    raise NotImplementedError("YOU-WRITE: app/orders/state_machine.py")
