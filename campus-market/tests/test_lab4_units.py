"""Independent V1.2/U4/U5 oracles and validation boundary tests."""
from itertools import product

import pytest

from app.core import state_rules
from app.core.errors import BusinessError
from app.core.filters import date_range, pagination
from app.core.validation import price


# The allowed edges come from the U4/U5 design, not the application graph.
PRODUCT = {
    "DRAFT": {"PENDING_REVIEW"},
    "PENDING_REVIEW": {"ON_SALE", "REJECTED"},
    "REJECTED": {"PENDING_REVIEW"},
    "ON_SALE": {"DRAFT", "DELISTED", "VIOLATION_DELISTED", "SOLD"},
    "DELISTED": {"PENDING_REVIEW"},
    "VIOLATION_DELISTED": {"PENDING_REVIEW"},
    "SOLD": set(),
}
RESERVATION = {
    "PENDING": {"CONFIRMED", "CANCELLED"},
    "CONFIRMED": {"CANCELLED", "COMPLETED"},
    "CANCELLED": set(),
    "COMPLETED": set(),
}


def edges(graph):
    return [pytest.param(before, after, after in graph[before], id=f"{before}-{after}")
            for before, after in product(graph, repeat=2)]


def assert_edge(before, after, permitted, predicate, check):
    assert predicate(before, after) is permitted
    if permitted:
        check(before, after)
    else:
        with pytest.raises(BusinessError) as raised:
            check(before, after)
        assert (raised.value.status, raised.value.code) == (409, "INVALID_STATUS")


@pytest.mark.parametrize("before,after,permitted", edges(PRODUCT))
def test_u_product(before, after, permitted):
    assert_edge(before, after, permitted, state_rules.valid_product_edge,
                state_rules.check_product_edge)


@pytest.mark.parametrize("before,after,permitted", edges(RESERVATION))
def test_u_reservation(before, after, permitted):
    assert_edge(before, after, permitted, state_rules.valid_reservation_edge,
                state_rules.check_reservation_edge)


@pytest.mark.parametrize("before,after", [
    ("UNKNOWN", "DRAFT"), ("DRAFT", "UNKNOWN"),
])
def test_u_product_unknown(before, after):
    assert_edge(before, after, False, state_rules.valid_product_edge,
                state_rules.check_product_edge)


@pytest.mark.parametrize("before,after", [
    ("UNKNOWN", "PENDING"), ("PENDING", "UNKNOWN"),
])
def test_u_reservation_unknown(before, after):
    assert_edge(before, after, False, state_rules.valid_reservation_edge,
                state_rules.check_reservation_edge)


@pytest.mark.parametrize("status,active,expected", [
    ("ON_SALE", False, True), ("ON_SALE", True, False),
    ("DRAFT", False, False), ("PENDING_REVIEW", False, False),
    ("REJECTED", False, False), ("DELISTED", False, False),
    ("VIOLATION_DELISTED", False, False), ("SOLD", False, False),
])
def test_u_book(status, active, expected):
    assert state_rules.can_book(status, active) is expected


@pytest.mark.parametrize("status,booking,expected", [
    ("ON_SALE", "CONFIRMED", True), ("ON_SALE", "PENDING", False),
    ("ON_SALE", "CANCELLED", False), ("ON_SALE", "COMPLETED", False),
    ("DELISTED", "CONFIRMED", False),
])
def test_u_complete(status, booking, expected):
    assert state_rules.can_complete(status, booking) is expected


@pytest.mark.parametrize("status,resolved,expected", [
    ("DRAFT", False, True), ("REJECTED", False, True), ("DELISTED", False, True),
    ("VIOLATION_DELISTED", False, False), ("VIOLATION_DELISTED", True, True),
    ("ON_SALE", False, False), ("PENDING_REVIEW", False, False), ("SOLD", False, False),
])
def test_u_resubmit(status, resolved, expected):
    assert state_rules.can_resubmit(status, violation_resolved=resolved) is expected


@pytest.mark.parametrize("cents", [0, 1, 2**63 - 2, 2**63 - 1])
def test_u_price_accept(cents):
    assert price(cents) == cents


@pytest.mark.parametrize("cents", [-1, 2**63, True, 1.0, "1", None])
def test_u_price_reject(cents):
    with pytest.raises(BusinessError) as raised:
        price(cents)
    assert raised.value.code == "INVALID_INPUT"


@pytest.mark.parametrize("start,end", [
    (None, None), (None, "2024-02-29"), ("2024-02-29", None),
    ("2024-02-29", "2024-02-29"), ("2024-02-29", "2024-03-01"),
])
def test_u_date_accept(start, end):
    assert date_range(start, end) == (start, end)


@pytest.mark.parametrize("start,end,code", [
    ("2023-02-29", None, "INVALID_DATE"),
    (None, "2024-04-31", "INVALID_DATE"),
    ("20240229", None, "INVALID_DATE"),
    ("2024-03-01", "2024-02-29", "INVALID_RANGE"),
])
def test_u_date_reject(start, end, code):
    with pytest.raises(BusinessError) as raised:
        date_range(start, end)
    assert raised.value.code == code


@pytest.mark.parametrize("limit,offset", [(1, 0), (2, 1), (99, 0), (100, 1)])
def test_u_page_accept(limit, offset):
    assert pagination(limit, offset, cap=100) == (limit, offset)


@pytest.mark.parametrize("limit,offset", [(0, 0), (101, 0), (1, -1), (True, 0)])
def test_u_page_reject(limit, offset):
    with pytest.raises(BusinessError) as raised:
        pagination(limit, offset, cap=100)
    assert raised.value.code == "INVALID_INPUT"
