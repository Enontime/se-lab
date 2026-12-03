"""Targeted V2 component and integration gaps using ordinary business fixtures."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.services import products, reservations
from test_lab4_http import FIELDS, bookings, http, listing, payload, reserve_body, rows


@pytest.mark.parametrize("field", list(FIELDS), ids=[f"SC-{i:03}" for i in range(12, 18)])
def test_incomplete_product_field(http, field):
    _, client, actors = http
    seller, _ = actors["seller"]
    data = {key: value for key, value in FIELDS.items() if key != field}
    draft = payload(client.post("/api/products", headers=seller, json=data), 201)
    pid = draft["id"]
    rejected = payload(client.post(f"/api/products/{pid}/submit", headers=seller), 400)
    assert rejected["error"]["code"] == "INCOMPLETE_PRODUCT"
    assert field in rejected["error"]["message"]
    product = payload(client.get(f"/api/my/products/{pid}", headers=seller), 200)
    assert (product["status"], product["version"]) == ("DRAFT", draft["version"])


@pytest.mark.parametrize("length,accepted", [(0, False), (129, False), (1, True), (128, True)],
                         ids=[f"SC-{i:03}" for i in range(122, 126)])
def test_request_key_length(http, length, accepted):
    app, client, actors = http
    seller, _ = actors["seller"]
    buyer, buyer_id = actors["buyer"]
    admin, _ = actors["lab4_admin"]
    item = listing(client, seller, admin)
    data = reserve_body(item, "x" * length)
    response = client.post("/api/reservations", headers=buyer, json=data)
    if accepted:
        created = payload(response, 201)["reservation"]
        replay = payload(client.post("/api/reservations", headers=buyer, json=data), 201)
        assert replay["idempotent_replay"] and replay["reservation"]["id"] == created["id"]
        assert bookings(app, item["id"]) == [(created["id"], buyer_id, "PENDING")]
    else:
        assert payload(response, 400)["error"]["code"] == "INVALID_INPUT"
        assert bookings(app, item["id"]) == []


@pytest.mark.parametrize("operation", ["complete", "delist"], ids=["SC-103", "SC-104"])
def test_atomic_rollback_on_second_step(http, monkeypatch, operation):
    app, client, actors = http
    seller, _ = actors["seller"]
    buyer, buyer_id = actors["buyer"]
    admin, _ = actors["lab4_admin"]
    item = listing(client, seller, admin)
    pid = item["id"]
    booking = payload(client.post("/api/reservations", headers=buyer,
                                  json=reserve_body(item)), 201)["reservation"]
    rid = booking["id"]
    endpoint = f"/api/products/{pid}/delist"
    initial_booking = "PENDING"
    if operation == "complete":
        payload(client.post(f"/api/reservations/{rid}/confirm", headers=seller), 200)
        endpoint = f"/api/reservations/{rid}/complete"
        initial_booking = "CONFIRMED"

    def fail(*_args, **_kwargs):
        raise RuntimeError("controlled second-step failure")

    with monkeypatch.context() as patch:
        if operation == "complete":
            patch.setattr(products, "mark_sold", fail)
        else:
            patch.setattr(reservations, "cancel_for_delist", fail)
        with pytest.raises(RuntimeError, match="controlled"):
            client.post(endpoint, headers=seller)
    assert bookings(app, pid) == [(rid, buyer_id, initial_booking)]
    assert rows(app, "SELECT status,version FROM products WHERE id=?", pid) == [("ON_SALE", item["version"])]
    result = payload(client.post(endpoint, headers=seller), 200)
    ended = ("SOLD", "COMPLETED") if operation == "complete" else ("DELISTED", "CANCELLED")
    assert result["product"]["status"] == ended[0]
    assert bookings(app, pid) == [(rid, buyer_id, ended[1])]


@pytest.mark.parametrize("operation", ["edit", "delist"])
@pytest.mark.parametrize("round_no", range(1, 11))
def test_booking_vs_listing_change(http, operation, round_no, record_property):
    app, client, actors = http
    seller, _ = actors["seller"]
    buyer, buyer_id = actors["buyer"]
    admin, _ = actors["lab4_admin"]
    item = listing(client, seller, admin)
    pid = item["id"]
    start = Barrier(2)

    def submit(method, endpoint, headers, data=None):
        with app.test_client() as branch:
            start.wait(timeout=10)
            response = branch.open(endpoint, method=method, headers=headers, json=data)
            return response.status_code, response.json

    with ThreadPoolExecutor(max_workers=2) as pool:
        booking = pool.submit(submit, "POST", "/api/reservations", buyer, reserve_body(item))
        product_path = f"/api/products/{pid}"
        if operation == "edit":
            change = pool.submit(submit, "PATCH", product_path, seller, {"description": "edited"})
        else:
            change = pool.submit(submit, "POST", product_path + "/delist", seller)
        booked, changed = booking.result(), change.result()

    persisted = bookings(app, pid)
    [(state,)] = rows(app, "SELECT status FROM products WHERE id=?", pid)
    record_property("race", json.dumps({"round": round_no, "operation": operation,
                                         "booking": booked, "change": changed,
                                         "persisted": persisted, "state": state}))
    if booked[0] == 201:
        rid = booked[1]["reservation"]["id"]
        if operation == "edit":
            assert (changed[0], changed[1]["error"]["code"]) == (409, "HAS_BOOKING")
            assert state == "ON_SALE" and persisted == [(rid, buyer_id, "PENDING")]
        else:
            assert changed[0] == 200
            assert state == "DELISTED" and persisted == [(rid, buyer_id, "CANCELLED")]
    else:
        assert (booked[0], booked[1]["error"]["code"], changed[0]) == (409, "NOT_ON_SALE", 200)
        assert state == ("DRAFT" if operation == "edit" else "DELISTED") and persisted == []

@pytest.mark.parametrize("state,operation", [
    ("COMPLETED", "confirm"), ("COMPLETED", "reject"),
    ("CANCELLED", "confirm"), ("CANCELLED", "reject"),
    ("CANCELLED", "cancel"), ("CANCELLED", "complete"),
], ids=["SC-078", "SC-079", "SC-080", "SC-081", "SC-084", "SC-090"])
def test_terminal_booking_cannot_transition(http, state, operation):
    app, client, actors = http
    seller, _ = actors["seller"]
    buyer, buyer_id = actors["buyer"]
    admin, _ = actors["lab4_admin"]
    item = listing(client, seller, admin)
    pid = item["id"]
    booking = payload(client.post("/api/reservations", headers=buyer,
                                  json=reserve_body(item)), 201)["reservation"]
    rid = booking["id"]
    endpoint = f"/api/reservations/{rid}"
    if state == "COMPLETED":
        payload(client.post(endpoint + "/confirm", headers=seller), 200)
        payload(client.post(endpoint + "/complete", headers=seller), 200)
    else:
        payload(client.post(endpoint + "/cancel", headers=buyer), 200)
    actor = buyer if operation == "cancel" else seller
    args = {"json": {"reason": "reason"}} if operation == "reject" else {}
    blocked = payload(client.post(f"{endpoint}/{operation}", headers=actor, **args), 409)
    assert blocked["error"]["code"] == "INVALID_STATUS"
    assert bookings(app, pid) == [(rid, buyer_id, state)]
    assert rows(app, "SELECT status FROM products WHERE id=?", pid) == [
        ("SOLD" if state == "COMPLETED" else "ON_SALE",),
    ]


@pytest.mark.parametrize("raw", ["null", "true", "1", "{"], ids=["SC-113", "SC-114", "SC-115", "SC-116"])
def test_register_rejects_non_object_json(http, raw):
    app, client, _ = http
    before = rows(app, "SELECT id FROM users WHERE id>?", 0)
    response = payload(client.post("/api/auth/register", data=raw, content_type="application/json"), 400)
    assert response["error"]["code"] == "INVALID_JSON"
    assert rows(app, "SELECT id FROM users WHERE id>?", 0) == before


@pytest.mark.parametrize("length,status", [(7, 400), (8, 201), (128, 201)],
                         ids=["SC-118", "SC-120", "SC-121"])
def test_password_length_adjacent_bounds(http, length, status):
    app, client, _ = http
    username = f"lab4_boundary_{length}"
    credentials = {"username": username, "password": "x" * length}
    result = payload(client.post("/api/auth/register", json=credentials), status)
    stored = rows(app, "SELECT password_hash FROM users WHERE username=?", username)
    if status == 400:
        assert result["error"]["code"] == "INVALID_PASSWORD"
        assert stored == []
    else:
        assert len(stored) == 1 and stored[0][0] != credentials["password"]
        login = payload(client.post("/api/auth/login", json=credentials), 200)
        assert login["user"]["username"] == username
