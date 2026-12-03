"""Independent HTTP contract and frontend/HTTP integration checks."""
from contextlib import contextmanager
import json
import os
import subprocess
from threading import Thread

import pytest
from werkzeug.serving import make_server

from test_lab4_http import FIELDS, http, payload, rows


@pytest.mark.parametrize("length", [100, 101, 1000, 1001])
def test_category_round_trip(http, length, record_property):
    _, client, actors = http
    seller, _ = actors["seller"]
    admin, _ = actors["lab4_admin"]
    category = "类" * length
    data = {**FIELDS, "category": category}
    created = client.post("/api/products", headers=seller, json=data)
    query = {"category": category}
    if length > 1000:
        assert payload(created, 400)["error"]["code"] == "INVALID_INPUT"
        for endpoint, headers in (("/api/products", {}), ("/api/admin/products/pending", admin)):
            assert payload(client.get(endpoint, query_string=query, headers=headers), 400)["error"]["code"] == "INVALID_INPUT"
        return
    pid = payload(created, 201)["id"]
    payload(client.post(f"/api/products/{pid}/submit", headers=seller), 200)
    pending = client.get("/api/admin/products/pending", headers=admin, query_string=query)
    payload(client.post(f"/api/admin/products/{pid}/review", headers=admin, json={"decision": "APPROVED"}), 200)
    public = client.get("/api/products", query_string=query)
    record_property("category_observed", json.dumps({"length": length, "pending": pending.status_code,
                                                     "public": public.status_code}))
    categories = payload(client.get("/api/products/facets"), 200)["categories"]
    assert category in {item["category"] for item in categories}
    assert [(item["id"], item["category"]) for item in payload(pending, 200)["items"]] == [(pid, category)]
    assert [(item["id"], item["category"]) for item in payload(public, 200)["items"]] == [(pid, category)]


@contextmanager
def serve(app):
    server = make_server("127.0.0.1", 0, app)
    worker = Thread(target=server.serve_forever)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


@pytest.mark.parametrize("field,mode", [
    ("description", "save"), ("description", "submit"), ("price", "submit"),
])
def test_draft_clear_through_form_and_http(http, field, mode, record_property):
    app, client, actors = http
    seller, _ = actors["seller"]
    created = payload(client.post("/api/products", headers=seller,
                                  json={**FIELDS, "description": "完整教材"}), 201)
    pid = created["id"]
    with serve(app) as base:
        result = subprocess.run(
            ["node", "qa_tests/frontend_draft_http.cjs", base, str(pid), mode, field],
            capture_output=True, encoding="utf-8", check=True, timeout=20,
            env={**os.environ, "LAB4_TEST_TOKEN": seller["Authorization"].split(" ", 1)[1]},
        )
    observed = json.loads(result.stdout)
    stored = rows(app, "SELECT description,price_cents,status FROM products WHERE id=?", pid)
    record_property("draft_observed", json.dumps({"ui": observed, "db": stored}, ensure_ascii=False))
    calls = observed["calls"]
    key = "price_cents" if field == "price" else field
    assert calls[0]["method"] == "PATCH" and calls[0]["status"] == 200
    assert key in calls[0]["body"] and calls[0]["body"][key] is None
    expected = (None, 0, "DRAFT") if field == "description" else ("完整教材", None, "DRAFT")
    assert stored == [expected]
    if mode == "submit":
        assert calls[1]["method"] == "POST" and calls[1]["status"] == 400
        assert observed["error"]["code"] == "INCOMPLETE_PRODUCT"
    else:
        assert len(calls) == 1 and observed["error"] is None
        assert observed["toast"] == "商品草稿已保存"
