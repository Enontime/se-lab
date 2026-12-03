"""Capture real Flask responses for two stale-page transitions for the Node VM."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from app import create_app
from app.services import auth


def capture(destination):
    with TemporaryDirectory(prefix="campus-lab4-stale-") as directory:
        # Authentication setup is outside the behavior under test.
        auth.HASH_ITERATIONS = 3000
        app = create_app({"DATABASE": str(Path(directory) / "stale.sqlite3"), "TESTING": True})
        market = app.extensions["campus_market_service"]
        client = app.test_client()
        headers = {}
        for index, role in enumerate(("seller", "buyer", "other", "admin")):
            credentials = {"username": role, "password": "SyntheticLab4-123"}
            if role == "admin":
                market.bootstrap_admin(*credentials.values())
            else:
                assert client.post("/api/auth/register", json=credentials).status_code == 201
            login = client.post("/api/auth/login", json=credentials)
            assert login.status_code == 200
            headers[role] = {"Authorization": f"Bearer {login.json['token']}"}

        def post(endpoint, role, body=None):
            return client.post(endpoint, headers=headers[role], json=body)

        outputs = []
        for change in ("delist", "sold"):
            draft = post("/api/products", "seller", {
                "title": f"Lab4 {change}", "category": "books", "price_cents": 2500,
                "item_condition": "good", "description": "complete", "trade_location": "library",
            })
            assert draft.status_code == 201
            pid = draft.json["id"]
            assert post(f"/api/products/{pid}/submit", "seller").status_code == 200
            assert post(f"/api/admin/products/{pid}/review", "admin", {"decision": "APPROVED"}).status_code == 200
            view = client.get(f"/api/products/{pid}").json
            booking = {"request_id": f"stale-{change}", "product_id": pid,
                       "expected_version": view["version"], "expected_price_cents": view["price_cents"]}
            if change == "delist":
                assert post(f"/api/products/{pid}/delist", "seller").status_code == 200
            else:
                reserved = post("/api/reservations", "other", booking)
                assert reserved.status_code == 201
                rid = reserved.json["reservation"]["id"]
                assert post(f"/api/reservations/{rid}/confirm", "seller").status_code == 200
                assert post(f"/api/reservations/{rid}/complete", "seller").status_code == 200
            api = post("/api/reservations", "buyer", booking)
            outputs.append({"scenario": change, "status": api.status_code, "data": api.json, "view": view})

    Path(destination).write_text(json.dumps(outputs, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    capture(sys.argv[1])
