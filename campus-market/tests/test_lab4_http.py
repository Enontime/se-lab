"""Exercise the ordinary business use cases through Flask and temporary SQLite."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from app import create_app


FIELDS = {
    "title": "算法教材", "category": "书籍", "price_cents": 2500,
    "item_condition": "九成新", "description": "无缺页", "trade_location": "图书馆",
}


def payload(response, status):
    assert response.status_code == status, response.get_data(as_text=True)
    return response.json


@pytest.fixture
def http(tmp_path, monkeypatch):
    from app.services import auth

    # Authentication is setup here. Existing tests verify the production iteration count.
    monkeypatch.setattr(auth, "HASH_ITERATIONS", 3000)
    app = create_app({"DATABASE": str(tmp_path / "lab4.sqlite3"), "TESTING": True})
    market = app.extensions["campus_market_service"]
    market.bootstrap_admin("lab4_admin", "Lab4Synthetic123")
    client = app.test_client()
    actors = {}
    for name in ("seller", "buyer", "other", "lab4_admin"):
        credentials = {"username": name, "password": "Lab4Synthetic123"}
        if name != "lab4_admin":
            payload(client.post("/api/auth/register", json=credentials), 201)
        login = payload(client.post("/api/auth/login", json=credentials), 200)
        actors[name] = ({"Authorization": f"Bearer {login['token']}"}, login["user"]["id"])
    return app, client, actors


def rows(app, query, product_id):
    # Separate read connection checks committed data, independent of the response.
    with closing(sqlite3.connect(app.config["DATABASE"])) as conn:
        return conn.execute(query, (product_id,)).fetchall()


def bookings(app, product_id):
    return rows(app, "SELECT id,buyer_id,status FROM reservations WHERE product_id=?", product_id)


def review(client, product_id, admin, decision="APPROVED"):
    data = {"decision": decision}
    if decision == "REJECTED":
        data["reason"] = "请补充商品描述"
    return payload(client.post(f"/api/admin/products/{product_id}/review",
                               headers=admin, json=data), 200)


def listing(client, seller, admin, **fields):
    draft = payload(client.post("/api/products", headers=seller, json={**FIELDS, **fields}), 201)
    pid = draft["id"]
    assert payload(client.post(f"/api/products/{pid}/submit", headers=seller), 200)["status"] == "PENDING_REVIEW"
    product = review(client, pid, admin)
    assert product["status"] == "ON_SALE"
    return product


def reserve_body(product, request_id="lab4-request"):
    return {"product_id": product["id"], "request_id": request_id,
            "expected_version": product["version"], "expected_price_cents": product["price_cents"]}


def test_i_review_reject_edit_approve(http):
    _, client, actors = http
    seller, seller_id = actors["seller"]
    admin, _ = actors["lab4_admin"]
    draft = payload(client.post("/api/products", headers=seller, json={"title": FIELDS["title"]}), 201)
    pid = draft["id"]
    detail = f"/api/products/{pid}"
    mine = f"/api/my/products/{pid}"
    assert draft["status"] == "DRAFT"
    assert draft["seller_id"] == seller_id
    assert draft["published_at"] is None
    assert client.get(detail).status_code == 404
    assert payload(client.post(f"{detail}/submit", headers=seller), 400)["error"]["code"] == "INCOMPLETE_PRODUCT"
    assert payload(client.get(mine, headers=seller), 200)["status"] == "DRAFT"
    payload(client.patch(detail, headers=seller, json=FIELDS), 200)
    assert payload(client.post(f"{detail}/submit", headers=seller), 200)["status"] == "PENDING_REVIEW"
    assert client.get(detail).status_code == 404
    assert review(client, pid, admin, "REJECTED")["status"] == "REJECTED"
    assert client.get(detail).status_code == 404
    assert payload(client.get("/api/products"), 200)["items"] == []
    payload(client.patch(detail, headers=seller, json={"description": "补充版次和页数"}), 200)
    payload(client.post(f"{detail}/submit", headers=seller), 200)
    assert review(client, pid, admin)["status"] == "ON_SALE"
    published = payload(client.get(detail), 200)
    assert published["description"] == "补充版次和页数"
    assert published["published_at"]
    history = payload(client.get(f"/api/admin/products/{pid}/reviews", headers=admin), 200)["items"]
    assert sorted(item["decision"] for item in history) == ["APPROVED", "REJECTED"]


@pytest.mark.parametrize("field,value", [
    ("title", "算法导论"), ("category", "教材"), ("price_cents", 0),
    ("item_condition", "八成新"), ("description", "内页有笔记"), ("trade_location", "教学楼"),
])
def test_i_edit_each_field_withdraws_and_republishes(http, field, value):
    _, client, actors = http
    seller, _ = actors["seller"]
    admin, _ = actors["lab4_admin"]
    buyer, _ = actors["buyer"]
    product = listing(client, seller, admin)
    detail = f"/api/products/{product['id']}"
    edited = payload(client.patch(detail, headers=seller, json={field: value}), 200)
    assert edited["status"] == "DRAFT"
    assert edited[field] == value
    assert client.get(detail).status_code == 404
    assert client.post("/api/reservations", headers=buyer, json=reserve_body(product)).status_code == 409
    assert payload(client.post(f"{detail}/submit", headers=seller), 200)["status"] == "PENDING_REVIEW"
    assert client.get(detail).status_code == 404
    review(client, product["id"], admin)
    assert payload(client.get(detail), 200)[field] == value


@pytest.mark.parametrize("confirmed", [False, True], ids=["pending", "confirmed"])
def test_i_active_booking_blocks_edit(http, confirmed):
    app, client, actors = http
    seller, _ = actors["seller"]
    buyer, buyer_id = actors["buyer"]
    admin, _ = actors["lab4_admin"]
    product = listing(client, seller, admin)
    pid = product["id"]
    booking = payload(client.post("/api/reservations", headers=buyer,
                                  json=reserve_body(product)), 201)["reservation"]
    rid = booking["id"]
    if confirmed:
        payload(client.post(f"/api/reservations/{rid}/confirm", headers=seller), 200)
    detail = f"/api/products/{pid}"
    before = payload(client.get(detail), 200)
    blocked = payload(client.patch(detail, headers=seller, json={"title": "预约期间不能改名"}), 409)
    assert blocked["error"]["code"] == "HAS_BOOKING"
    assert payload(client.get(detail), 200) == before
    assert bookings(app, pid) == [(rid, buyer_id, "CONFIRMED" if confirmed else "PENDING")]


@pytest.mark.parametrize("violation", [False, True], ids=["seller", "admin"])
@pytest.mark.parametrize("active", ["none", "pending", "confirmed"])
def test_i_delist_cancellation_and_review(http, violation, active):
    app, client, actors = http
    seller, _ = actors["seller"]
    buyer, buyer_id = actors["buyer"]
    admin, _ = actors["lab4_admin"]
    product = listing(client, seller, admin)
    pid = product["id"]
    detail = f"/api/products/{pid}"
    if active != "none":
        booking = payload(client.post("/api/reservations", headers=buyer,
                                      json=reserve_body(product)), 201)["reservation"]
        rid = booking["id"]
        reservation = f"/api/reservations/{rid}"
        if active == "confirmed":
            payload(client.post(f"{reservation}/confirm", headers=seller), 200)
    if violation:
        result = payload(client.post(f"/api/admin/products/{pid}/violation-delist", headers=admin,
                                     json={"reason": "分类违反平台约定"}), 200)
        assert result["product"]["status"] == "VIOLATION_DELISTED"
    else:
        result = payload(client.post(f"{detail}/delist", headers=seller), 200)
        assert result["product"]["status"] == "DELISTED"

    if active == "none":
        assert bookings(app, pid) == []
    else:
        cancelled = payload(client.get(reservation, headers=buyer), 200)
        assert cancelled["status"] == "CANCELLED"
        assert cancelled["cancel_reason"]
        if violation:
            assert "分类违反平台约定" in cancelled["cancel_reason"]
        assert client.post(f"{reservation}/confirm", headers=seller).status_code == 409
        assert client.post(f"{reservation}/cancel", headers=buyer).status_code == 409
        assert bookings(app, pid) == [(rid, buyer_id, "CANCELLED")]

    assert client.get(detail).status_code == 404
    assert client.post("/api/reservations", headers=buyer, json=reserve_body(product, "after-delist")).status_code == 409
    if violation:
        assert client.post(f"{detail}/submit", headers=seller).status_code == 409
        payload(client.post(f"/api/admin/products/{pid}/violation-resolve", headers=admin,
                            json={"handling_note": "已核实并完成处理"}), 200)
    assert payload(client.post(f"{detail}/submit", headers=seller), 200)["status"] == "PENDING_REVIEW"
    assert client.get(detail).status_code == 404
    assert review(client, pid, admin)["status"] == "ON_SALE"


@pytest.mark.parametrize("change", ["price", "delist", "sold", "description"])
def test_i_stale_page_is_rejected_with_refresh(http, change):
    app, client, actors = http
    seller, _ = actors["seller"]
    buyer, _ = actors["buyer"]
    other, _ = actors["other"]
    admin, _ = actors["lab4_admin"]
    product = listing(client, seller, admin)
    pid = product["id"]
    detail = f"/api/products/{pid}"
    snapshot = payload(client.get(detail), 200)
    if change in {"price", "description"}:
        edit = {"price_cents": 2600} if change == "price" else {"description": "更新商品描述"}
        payload(client.patch(detail, headers=seller, json=edit), 200)
        payload(client.post(f"{detail}/submit", headers=seller), 200)
        review(client, pid, admin)
    elif change == "delist":
        payload(client.post(f"{detail}/delist", headers=seller), 200)
    else:
        booking = payload(client.post("/api/reservations", headers=other,
                                      json=reserve_body(snapshot, "sold-flow")), 201)["reservation"]
        rid = booking["id"]
        payload(client.post(f"/api/reservations/{rid}/confirm", headers=seller), 200)
        payload(client.post(f"/api/reservations/{rid}/complete", headers=seller), 200)
    before = bookings(app, pid)
    rejected = payload(client.post("/api/reservations", headers=buyer, json=reserve_body(snapshot)), 409)
    assert bookings(app, pid) == before
    assert "刷新" in rejected["error"]["message"], rejected


def test_i_filter_intersection_and_closed_price_bounds(http):
    _, client, actors = http
    seller, _ = actors["seller"]
    admin, _ = actors["lab4_admin"]
    buyer, _ = actors["buyer"]
    matched = [listing(client, seller, admin, price_cents=price) for price in (2000, 3000)]
    for fields in ({"price_cents": 1999}, {"price_cents": 3001},
                   {"title": "线性代数"}, {"category": "其他"}):
        listing(client, seller, admin, **fields)
    reserved = listing(client, seller, admin)
    payload(client.post("/api/reservations", headers=buyer, json=reserve_body(reserved)), 201)
    draft = payload(client.post("/api/products", headers=seller, json=FIELDS), 201)
    payload(client.post(f"/api/products/{draft['id']}/submit", headers=seller), 200)
    query = {"keyword": "算法", "category": "书籍", "min_price": 2000,
             "max_price": 3000, "status": "AVAILABLE"}
    found = payload(client.get("/api/products", query_string=query), 200)["items"]
    assert sorted(product["id"] for product in found) == sorted(product["id"] for product in matched)
    assert payload(client.get("/api/products", query_string={**query, "keyword": "没有匹配"}), 200)["items"] == []


def simultaneous_reservations(app, submissions):
    start = Barrier(len(submissions))

    def post(submission):
        headers, data = submission
        with app.test_client() as client:
            start.wait(timeout=10)
            response = client.post("/api/reservations", headers=headers, json=data)
            return response.status_code, response.json

    with ThreadPoolExecutor(max_workers=len(submissions)) as pool:
        return list(pool.map(post, submissions))


@pytest.mark.parametrize("group", range(1, 41), ids=lambda group: f"group-{group:02}")
def test_c_race_two_buyers(http, group, record_property):
    app, client, actors = http
    seller, _ = actors["seller"]
    admin, _ = actors["lab4_admin"]
    buyers = [actors[name] for name in ("buyer", "other")]
    product = listing(client, seller, admin, title=f"并发组-{group:02}")
    pid = product["id"]
    responses = simultaneous_reservations(app, [
        (headers, reserve_body(product, request_id=f"race-{index}"))
        for index, (headers, _) in enumerate(buyers)
    ])
    before = bookings(app, pid)
    record_property("competition", json.dumps({
        "group": group, "responses": responses, "persisted": before,
    }, ensure_ascii=False))
    assert sorted(status for status, _ in responses) == [201, 409]
    winners = [(buyers[i][1], body["reservation"]["id"])
               for i, (status, body) in enumerate(responses) if status == 201]
    [(buyer_id, rid)] = winners
    [loser] = [body for status, body in responses if status == 409]
    assert loser["error"]["code"] == "PRODUCT_RESERVED"
    assert "已被预约" in loser["error"]["message"]
    assert before == [(rid, buyer_id, "PENDING")]
    assert payload(client.get(f"/api/products/{pid}"), 200)["booked"]
    reservation = f"/api/reservations/{rid}"
    assert payload(client.post(f"{reservation}/confirm", headers=seller), 200)["status"] == "CONFIRMED"
    completed = payload(client.post(f"{reservation}/complete", headers=seller), 200)
    duplicate = client.post(f"{reservation}/complete", headers=seller)
    after = bookings(app, pid)
    product_rows = rows(app, "SELECT status FROM products WHERE id=?", pid)
    record_property("completion", json.dumps({
        "persisted": after, "product": product_rows, "repeat_status": duplicate.status_code,
    }))
    assert completed["product"]["status"] == "SOLD"
    assert completed["reservation"]["status"] == "COMPLETED"
    assert duplicate.status_code == 409
    assert after == [(rid, buyer_id, "COMPLETED")]
    assert product_rows == [("SOLD",)]
    assert client.get(f"/api/products/{pid}").status_code == 404


@pytest.mark.parametrize("group", range(1, 21), ids=lambda group: f"group-{group:02}")
def test_c_replay_concurrent_and_after_cancel(http, group, record_property):
    app, client, actors = http
    seller, _ = actors["seller"]
    buyer, buyer_id = actors["buyer"]
    admin, _ = actors["lab4_admin"]
    product = listing(client, seller, admin)
    pid = product["id"]
    body = reserve_body(product, f"replay-{group:02}")
    responses = simultaneous_reservations(app, [(buyer, body), (buyer, body)])
    before = bookings(app, pid)
    record_property("duplicate_request", json.dumps({"responses": responses, "persisted": before}))
    assert [status for status, _ in responses] == [201, 201]
    assert sorted(value["idempotent_replay"] for _, value in responses) == [False, True]
    first, replay = (value["reservation"] for _, value in responses)
    assert first == replay
    rid = first["id"]
    assert before == [(rid, buyer_id, "PENDING")]
    payload(client.post(f"/api/reservations/{rid}/cancel", headers=buyer), 200)
    late = payload(client.post("/api/reservations", headers=buyer, json=body), 201)
    assert late["idempotent_replay"] is True
    assert late["reservation"]["id"] == rid
    assert late["reservation"]["status"] == "CANCELLED"
    assert bookings(app, pid) == [(rid, buyer_id, "CANCELLED")]
    fresh = payload(client.post("/api/reservations", headers=buyer,
                                json=reserve_body(product, "new-operation")), 201)
    new_id = fresh["reservation"]["id"]
    after = sorted(bookings(app, pid))
    record_property("after_cancel", json.dumps({"old_id": rid, "new_id": new_id, "persisted": after}))
    assert new_id != rid
    assert after == sorted([(rid, buyer_id, "CANCELLED"), (new_id, buyer_id, "PENDING")])
