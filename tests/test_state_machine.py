"""Tests for the YOU-WRITE order state machine (PLAN.md, Phase 3).

These fail with NotImplementedError until you write app/orders/state_machine.py.
"""

import pytest

from app.db.models import OrderStatus
from app.orders.state_machine import IllegalTransition, is_terminal, transition

pytestmark = pytest.mark.you_write

P, C, X, E = (
    OrderStatus.PENDING,
    OrderStatus.CONFIRMED,
    OrderStatus.CANCELLED,
    OrderStatus.EXPIRED,
)


@pytest.mark.parametrize("target", [C, X, E])
def test_pending_can_move_to_each_final_state(target):
    assert transition(P, target) is target


@pytest.mark.parametrize("current", [C, X, E])
@pytest.mark.parametrize("target", [P, C, X, E])
def test_terminal_states_cannot_move(current, target):
    with pytest.raises(IllegalTransition):
        transition(current, target)


def test_pending_to_pending_is_illegal():
    with pytest.raises(IllegalTransition):
        transition(P, P)


def test_plain_strings_are_accepted_and_an_enum_is_returned():
    result = transition("PENDING", "CONFIRMED")
    assert result is OrderStatus.CONFIRMED


def test_error_message_names_both_states():
    with pytest.raises(IllegalTransition) as excinfo:
        transition(C, X)
    assert "CONFIRMED" in str(excinfo.value)
    assert "CANCELLED" in str(excinfo.value)


def test_unknown_status_is_a_value_error():
    with pytest.raises(ValueError):
        transition("PENDING", "SHIPPED")


def test_is_terminal():
    assert not is_terminal(P)
    assert is_terminal(C) and is_terminal(X) and is_terminal(E)
    assert is_terminal("EXPIRED")
