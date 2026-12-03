"""Exercise only V2 unit ledger inputs without verified prior equivalents."""
import importlib
import json
from pathlib import Path

import pytest

from app.core.errors import BusinessError


DESIGN = Path(__file__).resolve().parents[1] / "docs/lab4/v2/design"
DESIGNED = [json.loads(line) for line in (DESIGN / "test_cases.jsonl").read_text(encoding="utf-8").splitlines()]


def existing_node(row):
    """Map exact inputs or decomposed branches already asserted by the prior suite."""
    keys = row["input"]
    name = row["target"].rsplit(".", 1)[-1]
    if name in {"check_product_edge", "check_reservation_edge"}:
        entity = "product" if name == "check_product_edge" else "reservation"
        before, after = keys["before"], keys["after"]
        pair = f"{before}-{after}"
        if "UNKNOWN" not in pair:
            return f"test_u_{entity}[{pair}]"
        if pair in {"UNKNOWN-DRAFT", "DRAFT-UNKNOWN", "UNKNOWN-PENDING", "PENDING-UNKNOWN"}:
            return f"test_u_{entity}_unknown[{pair}]"
    if name in {"can_book", "can_complete", "can_resubmit"}:
        args = "-".join(map(str, [*keys.values(), row["expected"]["return"]]))
        allowed = {
            "can_book": {"ON_SALE-False-True", "ON_SALE-True-False",
                         "DRAFT-False-False", "PENDING_REVIEW-False-False", "REJECTED-False-False",
                         "DELISTED-False-False", "VIOLATION_DELISTED-False-False", "SOLD-False-False"},
            "can_complete": {"ON_SALE-CONFIRMED-True", "ON_SALE-PENDING-False", "ON_SALE-CANCELLED-False",
                             "ON_SALE-COMPLETED-False", "DELISTED-CONFIRMED-False"},
            "can_resubmit": {"DRAFT-False-True", "REJECTED-False-True", "DELISTED-False-True",
                             "VIOLATION_DELISTED-False-False", "VIOLATION_DELISTED-True-True",
                             "ON_SALE-False-False", "PENDING_REVIEW-False-False", "SOLD-False-False"},
        }
        if args in allowed[name]:
            return f"test_u_{name.removeprefix('can_')}[{args}]"
    price_nodes = {
        "VA-001": "reject[-1]", "VA-002": "accept[0]", "VA-003": "accept[1]",
        "VA-004": "accept[9223372036854775806]", "VA-005": "accept[9223372036854775807]",
        "VA-006": "reject[9223372036854775808]", "VA-007": "reject[True]", "VA-011": "reject[None]",
    }
    if row["id"] in price_nodes:
        return "test_u_price_" + price_nodes[row["id"]]
    filters = {"FI-013": "test_u_date_accept[None-None]", "FI-020": "test_u_page_reject[0-0]",
               "FI-021": "test_u_page_accept[1-0]", "FI-023": "test_u_page_reject[101-0]",
               "FI-026": "test_u_page_reject[True-0]"}
    return filters.get(row["id"])


GAPS = [row for row in DESIGNED if row["layer"] == "unit"
        and row["execution_policy"] == "reuse_or_fill_gap" and not existing_node(row)]


@pytest.mark.parametrize("row", GAPS, ids=lambda row: row["id"])
def test_v2_unit_ledger(row):
    module, attr = row["target"].rsplit(".", 1)
    function = getattr(importlib.import_module(module), attr)
    expected = row["expected"]
    if "raises" in expected:
        with pytest.raises(BusinessError) as raised:
            function(**row["input"])
        assert (raised.value.code, raised.value.status) == (expected["code"], expected["status"])
    else:
        value = expected["return"]
        if isinstance(value, list):
            value = tuple(value)
        actual = function(**row["input"])
        assert type(actual) is type(value) and actual == value
