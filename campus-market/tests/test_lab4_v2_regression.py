"""Regression checks for naturally observed ordinary business defects."""
import pytest

from test_lab4_http import FIELDS, http, payload


@pytest.mark.parametrize("offset,expected_status", [(2**63 - 1, 200), (2**63, 400)])
def test_catalog_offset_sqlite_boundary(http, offset, expected_status):
    _, client, _ = http
    result = payload(client.get("/api/products", query_string={"offset": offset}), expected_status)
    if expected_status == 200:
        assert result == {"items": []}
    else:
        assert result["error"]["code"] == "INVALID_INPUT"


def test_review_rejects_non_text_decision_without_changes(http):
    _, client, actors = http
    seller, _ = actors["seller"]
    admin, _ = actors["lab4_admin"]
    draft = payload(client.post("/api/products", headers=seller, json=FIELDS), 201)
    pid = draft["id"]
    product = f"/api/products/{pid}"
    endpoint = f"/api/admin/products/{pid}/review"
    payload(client.post(f"{product}/submit", headers=seller), 200)
    invalid = payload(client.post(endpoint, headers=admin, json={"decision": []}), 400)
    assert invalid["error"]["code"] == "INVALID_DECISION"
    state = payload(client.get(f"/api/my/products/{pid}", headers=seller), 200)
    assert state["status"] == "PENDING_REVIEW"
    history = payload(client.get(f"/api/admin/products/{pid}/reviews", headers=admin), 200)
    assert history["items"] == []
