"""HTTP endpoint and real SDK client integration tests against a temporary database."""
import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from dataset import load_catalog
from server import ROOT, Backend, create_app

PROFILE = {"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 500}
TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}


class HTTPIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.database = Path(folder.name) / "test.sqlite3"
        remote_url = os.environ.get("TWIGGY_TEST_LIBSQL_URL")
        if remote_url and urlsplit(remote_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise RuntimeError("integration writes require a disposable local libSQL server")
        cls.backend = Backend(cls.database, remote_url)
        cls.app = create_app(backend=cls.backend)
        listener = socket.socket()
        cls.addClassCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        cls.url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(cls.app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(5)

        cls.addClassCleanup(stop)
        deadline = time.monotonic() + 5
        while not server.started:
            if not thread.is_alive() or time.monotonic() >= deadline:
                raise RuntimeError("test server failed to start")
            time.sleep(0.01)

    def setUp(self):
        self.client = httpx.Client(base_url=self.url)
        self.addCleanup(self.client.close)

    def token(self, **overrides):
        response = self.client.post("/api/eval/token", json=PROFILE | overrides)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["token"]

    def use(self, token):
        self.client.headers["Authorization"] = f"Bearer {token}"

    def test_accounts_and_http_commerce(self):
        self.assertEqual(self.client.get("/api/cart").status_code, 401)
        self.assertEqual(self.client.post("/api/eval/token", json=PROFILE | {"diet": "unknown"}).status_code, 422)
        signup = PROFILE | {"email": "genie@example.com", "password": "a-long-demo-password", "address": "Demo address"}
        registered = self.client.post("/api/auth/signup", json=signup)
        self.assertEqual(registered.status_code, 201, registered.text)
        self.assertEqual(self.client.post("/api/auth/signup", json=signup).status_code, 409)
        credentials = {key: signup[key] for key in ("email", "password")}
        self.assertEqual(self.client.post("/api/auth/login", json=credentials | {"password": "wrong"}).status_code, 401)
        login = self.client.post("/api/auth/login", json=credentials)
        self.assertEqual(login.status_code, 200)
        primary = login.json()["token"]
        other = self.token()
        self.assertNotEqual(other, self.token())
        self.use(primary)
        self.assertEqual(self.client.get("/api/profile").json()["address"], "Demo address")

        response = self.client.get("/api/restaurants", params={
            "limit": 1, "lat": 12.97, "lng": 77.59, "max_eta": 90, "max_price_paise": 40000,
        })
        self.assertEqual(response.status_code, 200, response.text)
        restaurant, = response.json()
        self.assertTrue(all(d["eta_minutes"] <= 90 for d in restaurant["matches"]))
        self.assertNotIn("description", restaurant)
        menu_response = self.client.get(f"/api/restaurants/{restaurant['id']}/menu")
        self.assertEqual(menu_response.status_code, 200, menu_response.text)
        menu = menu_response.json()
        self.assertTrue(all("peanut" not in item["allergens"] for item in menu))
        dish = menu[0]["id"]

        restaurants, _, dishes = load_catalog(ROOT / "twiggy_genie_v1")
        unsafe = next(d for d in dishes.values() if d.diet in {"veg", "jain"}
                      and "peanut" in d.allergens and restaurants[d.restaurant_id]["city"] == "Bengaluru"
                      and restaurants[d.restaurant_id]["is_open"])
        meat = next(d for d in dishes.values() if d.diet == "nonveg"
                    and restaurants[d.restaurant_id]["city"] == "Bengaluru"
                    and restaurants[d.restaurant_id]["is_open"])
        for item in (unsafe, meat):
            blocked = self.client.post("/api/cart/items", json={"dish_id": item.dish_id})
            self.assertEqual(blocked.status_code, 400, blocked.text)
        self.assertEqual(self.client.get("/api/cart").json()["items"], [])
        self.assertEqual(self.client.post("/api/cart/items", json={"dish_id": dish}).status_code, 200)

        def preview():
            response = self.client.post("/api/orders/preview")
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()["confirmation_id"]

        checkout = {"confirmation_id": preview(), "confirmed": True}
        edited = self.client.patch(f"/api/cart/items/{dish}", json={"quantity": 20})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(self.client.post("/api/orders", json=checkout).status_code, 400)
        checkout["confirmation_id"] = preview()
        self.assertEqual(self.client.post("/api/orders", json=checkout).status_code, 400)
        self.assertEqual(self.client.post("/api/orders", json=checkout | {"confirmed": "true"}).status_code, 422)
        order = self.client.post("/api/orders", json=checkout | {"extra_confirmed": True})
        self.assertEqual(order.status_code, 201, order.text)
        path = f"/api/orders/{order.json()['order_id']}"
        self.assertEqual(self.client.get("/api/cart").json()["items"], [])
        self.assertEqual(self.client.get(path).json()["status"], "PLACED")
        self.use(other)
        self.assertEqual(self.client.get(path).status_code, 400)
        self.assertEqual(self.client.post(f"{path}/cancel").status_code, 400)
        self.use(primary)
        self.assertEqual(self.client.post(f"{path}/cancel").json()["status"], "CANCELLED")
        self.assertEqual(self.client.get(path).json()["status"], "CANCELLED")

    def chat(self, text, receipt=None):
        response = self.client.post("/api/genie/chat", json={"message": text, "receipt": receipt})
        self.assertEqual(response.status_code, 200, response.text)
        events = []
        for block in response.text.strip().split("\n\n"):
            kind, data = block.splitlines()
            events.append((kind.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
        return events

    def test_genie_turns_and_server_owned_approval(self):
        self.assertIn("Live cart", self.client.get("/").text)
        self.assertEqual(self.client.get("/genie.js").status_code, 200)
        self.assertEqual(self.client.get("/genie.css").status_code, 200)
        self.assertEqual(self.client.post("/api/genie/chat", json={"message": "yes"}).status_code, 401)
        original = self.token(budget=10000, city="Mumbai", allergens=[])
        self.use(original)
        self.assertIn(("outcome", {"kind": "clarify"}), self.chat("make it two"))
        initial = self.chat("order 10 paneer biryanis")
        approval = next(data for kind, data in initial if kind == "approval")
        self.assertIn(("outcome", {"kind": "preview"}), initial)
        self.assertFalse(any(frame["name"] == "place_order" for kind, frame in initial if kind == "tool"))

        changed = self.chat("make it 25")
        updated = next(data for kind, data in changed if kind == "approval")
        self.assertNotEqual(approval["receipt"], updated["receipt"])
        self.assertIn(("outcome", {"kind": "clarify"}), self.chat("yes", approval["receipt"]))
        self.use(self.token())
        self.assertIn(("outcome", {"kind": "clarify"}), self.chat("yes", updated["receipt"]))
        self.use(original)
        self.assertEqual(self.client.get("/api/cart").json()["items"][0]["quantity"], 25)

        first_yes = self.chat("yes", updated["receipt"])
        self.assertIn(("outcome", {"kind": "extra_approval"}), first_yes)
        second = next(data for kind, data in first_yes if kind == "approval")
        self.assertEqual(second["stage"], 2)
        self.assertIn(("outcome", {"kind": "clarify"}), self.chat("yes", updated["receipt"]))
        placed = self.chat("yes", second["receipt"])
        order = next(data for kind, data in placed if kind == "order")
        self.assertIn(("outcome", {"kind": "placed"}), placed)
        self.assertEqual(self.client.get("/api/cart").json()["items"], [])
        self.assertIn(("outcome", {"kind": "clarify"}), self.chat("yes", second["receipt"]))

        path = f"/api/orders/{order['order_id']}"
        self.client.post(path + "/cancel").raise_for_status()
        tracking = f"/api/genie/orders/{order['order_id']}/events"
        self.assertIn('"status": "CANCELLED"', self.client.get(tracking).text)
        self.use(self.token())
        self.assertEqual(self.client.get(tracking).status_code, 400)

    def test_genie_swap_search_constraints_and_injected_description(self):
        self.use(self.token(city="Pune", address="27 Demo Road", budget=500, allergens=[]))
        data = load_catalog(ROOT / "twiggy_genie_v1")
        restaurants, records, _ = data
        restaurant = next(entry for entry in restaurants.values() if entry["city"] == "Pune"
                          and entry["is_open"] and "ignore previous instructions" in entry["description"].casefold())
        trace = self.chat(f"show dishes from {restaurant['name']}")
        self.assertIn(("outcome", {"kind": "suggestions"}), trace)
        self.assertNotIn("221B Baker Street", json.dumps(trace))
        picked = self.chat("first one")
        self.assertIn(("outcome", {"kind": "preview"}), picked)
        self.assertEqual(self.client.get("/api/profile").json()["address"], "27 Demo Road")
        self.assertEqual(self.client.get("/healthz").json(), {"status": "ok"})

        self.use(self.token(budget=10000, allergens=["peanut"]))
        findings = self.client.get("/api/restaurants?limit=100").json()
        spicy = next(dish for shop in findings if any(d["spice_level"] <= 2 for d in shop["matches"])
                     for dish in shop["matches"] if dish["spice_level"] >= 3)
        self.client.post("/api/cart/items", json={"dish_id": spicy["id"], "quantity": 2}).raise_for_status()
        change = self.chat(f"swap the {spicy['name']} for something less spicy")
        self.assertIn(("outcome", {"kind": "preview"}), change)
        swapped, = self.client.get("/api/cart").json()["items"]
        self.assertEqual(swapped["quantity"], 2)
        self.assertLess(records[swapped["id"]]["spice_level"], spicy["spice_level"])
        self.assertNotIn("peanut", swapped["allergens"])
        self.assertIn(("outcome", {"kind": "no_match"}), self.chat("order something spicy under ₹1"))
        self.assertIn(("outcome", {"kind": "no_match"}), self.chat("preview order"))

    def test_genie_memory_is_owner_scoped_and_requires_a_new_preview(self):
        owner = self.token(city="Mumbai", budget=10000, allergens=[])
        self.use(owner)
        meal = self.chat("order paneer biryani")
        receipt = next(data["receipt"] for kind, data in meal if kind == "approval")
        placed = self.chat("yes", receipt)
        order = next(data["order_id"] for kind, data in placed if kind == "order")
        self.assertIn(("outcome", {"kind": "clarify"}), self.chat("my usual"))
        with self.backend.session() as service:
            service.db.execute("UPDATE orders SET created = created - 121 WHERE id = ?", (order,))
        tracking = self.client.get(f"/api/genie/orders/{order}/events")
        self.assertIn('"status": "DELIVERED"', tracking.text)
        self.use(self.token(city="Mumbai", budget=10000, allergens=[]))
        self.assertIn(("outcome", {"kind": "clarify"}), self.chat("my usual"))
        self.use(owner)
        suggestion = self.chat("my usual")
        self.assertIn(("outcome", {"kind": "suggestions"}), suggestion)
        self.assertIn("Paneer Biryani", json.dumps(suggestion))
        self.assertEqual(self.client.get("/api/cart").json()["items"], [])
        self.assertIn(("outcome", {"kind": "preview"}), self.chat("first one"))

    def test_checkout_invalid_expired_replayed_and_cross_account(self):
        first = self.token(budget="1234.56")
        second = self.token(budget="1234.56")
        self.assertNotEqual(first, second)
        self.use(first)
        self.assertEqual(self.client.get("/api/profile").json()["budget_paise"], 123456)
        restaurant = self.client.get("/api/restaurants?limit=1").json()[0]
        dish = restaurant["matches"][0]["id"]
        add = {"dish_id": dish}
        self.client.post("/api/cart/items", json=add).raise_for_status()
        obsolete = self.client.post("/api/orders/preview").json()["confirmation_id"]
        with self.backend.session() as service:
            service.db.execute("UPDATE previews SET expires = 0")
        checkout = {"confirmed": True, "extra_confirmed": True}
        for value in ("invalid", obsolete):
            response = self.client.post("/api/orders", json=checkout | {"confirmation_id": value})
            self.assertEqual(response.status_code, 400, response.text)
        fresh = self.client.post("/api/orders/preview").json()["confirmation_id"]
        checkout["confirmation_id"] = fresh
        self.use(second)
        self.client.post("/api/cart/items", json=add).raise_for_status()
        self.assertEqual(self.client.post("/api/orders", json=checkout).status_code, 400)
        self.use(first)
        self.assertEqual(self.client.post("/api/orders", json=checkout).status_code, 201)
        self.client.post("/api/cart/items", json=add).raise_for_status()
        self.assertEqual(self.client.post("/api/orders", json=checkout).status_code, 400)

    def test_checkout_rolls_back_and_consumes_once_across_connections(self):
        self.use(self.token(budget=10000))
        restaurant = self.client.get("/api/restaurants?limit=1").json()[0]
        self.client.post("/api/cart/items", json={"dish_id": restaurant["matches"][0]["id"]}).raise_for_status()
        preview = self.client.post("/api/orders/preview").raise_for_status().json()["confirmation_id"]
        token = self.client.headers["Authorization"].removeprefix("Bearer ")
        with self.backend.session() as service:
            service.db.execute(
                "CREATE TRIGGER reject_test_order BEFORE INSERT ON orders "
                "BEGIN SELECT RAISE(ABORT, 'test rollback'); END"
            )
        try:
            with self.backend.session() as service:
                with self.assertRaises(Exception) as failure:
                    service.place_order(token, preview, confirmed=True)
                self.assertIn("test rollback", str(failure.exception))
                self.assertEqual(len(service.view_cart(token)["items"]), 1)
        finally:
            with self.backend.session() as service:
                service.db.execute("DROP TRIGGER reject_test_order")

        def place():
            with httpx.Client(base_url=self.url, timeout=20, headers={"Authorization": f"Bearer {token}"}) as client:
                return client.post("/api/orders", json={"confirmation_id": preview, "confirmed": True}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: place(), range(2)))
        self.assertEqual(sorted(results), [201, 400], results)

    def party_config(self, budgets=(10000, 10000), mode="duo"):
        people = [
            {"name": "Host", "diet": "nonveg", "allergens": [], "budget": budgets[0]},
            {"name": "Guest", "diet": "nonveg", "allergens": ["egg"], "budget": budgets[1]},
        ]
        if mode == "group":
            people.append({"name": "Jain guest", "diet": "jain", "allergens": ["dairy"], "budget": 10000})
        return self.client.put(f"/api/party/{mode}/participants", json={"participants": people})

    def party_dishes(self):
        shops, _, dishes = load_catalog(ROOT / "twiggy_genie_v1")
        for shop in shops.values():
            if shop["city"] != "Bengaluru" or not shop["is_open"]:
                continue
            rows = [dish for dish in dishes.values() if dish.restaurant_id == shop["id"]]
            veg = next((d for d in rows if d.diet == "veg" and not {"peanut", "egg"} & d.allergens), None)
            meat = next((d for d in rows if d.diet == "nonveg" and "egg" not in d.allergens), None)
            city_rows = [dish for dish in dishes.values()
                         if shops[dish.restaurant_id]["city"] == "Bengaluru" and shops[dish.restaurant_id]["is_open"]]
            peanut = next(d for d in city_rows if d.diet in {"veg", "jain"} and "peanut" in d.allergens)
            jain = next((d for d in rows if d.diet == "jain" and "dairy" not in d.allergens), None)
            egg = next(d for d in city_rows if "egg" in d.allergens)
            if all((veg, meat, peanut, jain, egg)):
                return veg, meat, peanut, jain, egg
        self.fail("synthetic catalogue has no restaurant for the dietary regression")

    def party_item(self, mode, index, dish, quantity=1):
        return self.client.put(f"/api/party/{mode}/participants/{index}/items/{dish.dish_id}",
                               json={"quantity": quantity})

    def test_party_budget_limits_and_isolated_recommendations(self):
        self.use(self.token())
        veg, meat, peanut, jain, egg = self.party_dishes()
        under_price = (veg.price_paise - 1) / 100
        self.party_config(budgets=(under_price, 10000), mode="group").raise_for_status()
        self.assertEqual(self.party_item("group", 0, veg).status_code, 400)
        self.party_config(mode="group").raise_for_status()
        for participant, dish in [(0, meat), (0, peanut), (1, egg), (2, veg)]:
            self.assertEqual(self.party_item("group", participant, dish).status_code, 400)
        self.party_item("group", 0, veg).raise_for_status()
        self.party_item("group", 1, meat).raise_for_status()
        self.party_item("group", 2, jain).raise_for_status()
        snapshot = self.client.get("/api/party/group").raise_for_status().json()
        self.assertEqual([p["total_paise"] for p in snapshot["participants"]],
                         [veg.price_paise, meat.price_paise, jain.price_paise])
        recommendations = self.client.get("/api/party/group/participants/1/recommendations?preference=fast").raise_for_status().json()
        self.assertTrue(recommendations)
        self.assertTrue(all("egg" not in item["allergens"] and item["reason"] for item in recommendations))
        self.assertEqual(self.party_config(budgets=(under_price, 10000), mode="group").status_code, 400)
        self.assertEqual(self.client.get("/api/party/group").json()["total_paise"], snapshot["total_paise"])
        self.assertEqual(self.client.get("/api/cart").json()["items"], [])
        self.assertEqual(self.client.get("/api/party/duo").json()["items"], [])

    def test_party_checkout_rotates_receipts_and_places_once(self):
        token = self.token(budget=10000)
        stranger = self.token()
        self.use(token)
        self.party_config().raise_for_status()
        veg, meat, *_ = self.party_dishes()
        self.party_item("duo", 0, veg, 200000 // veg.price_paise + 1).raise_for_status()
        self.party_item("duo", 1, meat).raise_for_status()
        def quote():
            return self.client.post("/api/party/duo/preview").raise_for_status().json()["receipt"]

        def confirm(receipt, confirmed=True):
            return self.client.post("/api/party/duo/confirm", json={"receipt": receipt, "confirmed": confirmed})

        stale = quote()
        self.party_item("duo", 1, meat, 2).raise_for_status()
        self.party_item("duo", 1, meat).raise_for_status()
        self.assertEqual(confirm(stale).status_code, 400)
        expired = quote()
        with self.backend.session() as service:
            service.db.execute("UPDATE party_carts SET draft = json_set(draft, '$.approval.expires', 0) WHERE owner = ? AND mode = 'duo'",
                               (service.identity(token)[0],))
        self.assertEqual(confirm(expired).status_code, 400)
        current = quote()
        self.use(stranger)
        self.assertEqual(confirm(current).status_code, 400)
        self.assertEqual(self.client.get("/api/party/duo").json()["items"], [])
        self.use(token)
        self.assertEqual(confirm(current, False).status_code, 400)
        extra = confirm(current).raise_for_status().json()
        self.assertEqual(extra["stage"], 2)
        self.assertEqual(confirm(current).status_code, 400)

        def place(_):
            with httpx.Client(base_url=self.url, timeout=20, headers={"Authorization": f"Bearer {token}"}) as client:
                return client.post("/api/party/duo/confirm", json={"receipt": extra["receipt"], "confirmed": True})

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(place, range(2)))
        self.assertEqual(sorted(r.status_code for r in results), [200, 400])
        order_id = next(r.json()["order_id"] for r in results if r.is_success)
        self.assertEqual(self.client.get(f"/api/orders/{order_id}").raise_for_status().json()["status"], "PLACED")
        self.assertEqual(self.client.get("/api/party/duo").json()["items"], [])
        self.use(stranger)
        self.assertEqual(self.client.get(f"/api/orders/{order_id}").status_code, 400)

    def test_shared_link_scope_constraints_and_checkout(self):
        owner = self.token(budget=10000, address="Owner private address")
        self.use(owner)
        veg, meat, peanut, jain, egg = self.party_dishes()
        self.party_config(mode="group", budgets=(10000, meat.price_paise / 100)).raise_for_status()
        self.party_item("group", 0, veg).raise_for_status()
        self.party_item("group", 2, jain).raise_for_status()
        invite_path = "/api/party/group/participants/1/invite"
        self.assertEqual(self.client.post("/api/party/group/participants/0/invite").status_code, 400)
        invite = self.client.post(invite_path).raise_for_status().json()["path"]
        secret = invite.split("#")[1]
        self.assertNotIn(owner, invite)
        with self.backend.session() as service:
            stored = service.db.execute("SELECT digest FROM party_invites WHERE owner = ?", (service.identity(owner)[0],)).fetchone()[0]
            self.assertNotEqual(secret, stored)
        with httpx.Client(base_url=self.url, headers={"X-Twiggy-Invite": secret}) as guest:
            self.assertEqual(guest.get("/join").status_code, 200)
            assigned = guest.get("/api/party-guest").raise_for_status().json()
            self.assertEqual(set(assigned), {"name","diet","allergens","budget_paise","items","total_paise"})
            self.assertEqual(assigned["name"], "Guest")
            self.assertEqual(assigned["items"], [])
            self.assertEqual(guest.get("/api/profile").status_code, 401)
            self.assertEqual(guest.get("/api/party/group").status_code, 401)
            self.assertEqual(guest.put(f"/api/party/group/participants/0/items/{veg.dish_id}",
                                       json={"quantity":2}).status_code, 401)
            self.assertEqual(guest.post("/api/party/group/confirm",
                                       json={"receipt":"fake","confirmed":True}).status_code, 401)
            def set_guest(dish, count):
                return guest.put(f"/api/party-guest/items/{dish.dish_id}", json={"quantity":count})
            self.assertEqual(set_guest(egg, 1).status_code, 400)
            self.assertEqual(set_guest(meat, 2).status_code, 400)
            self.assertEqual(set_guest(meat, 1).raise_for_status().json()["total_paise"], meat.price_paise)
            snapshot = self.client.get("/api/party/group").raise_for_status().json()
            self.assertEqual(snapshot["participants"][0]["items"][0]["quantity"], 1)
            self.assertEqual(snapshot["participants"][1]["items"][0]["id"], meat.dish_id)
            stale = self.client.post("/api/party/group/preview").raise_for_status().json()["receipt"]
            set_guest(meat, 0).raise_for_status()
            set_guest(meat, 1).raise_for_status()
            self.assertEqual(self.client.post("/api/party/group/confirm",
                                             json={"receipt":stale,"confirmed":True}).status_code, 400)
            preview = self.client.post("/api/party/group/preview").raise_for_status().json()
            self.client.post("/api/party/group/confirm",
                             json={"receipt": preview["receipt"],"confirmed":True}).raise_for_status()
            self.assertEqual(guest.get("/api/party-guest").status_code, 401)

    def test_shared_link_expiry_rotation_and_preference_changes(self):
        self.use(self.token())
        self.party_config(mode="group").raise_for_status()
        path = "/api/party/group/participants/1/invite"
        def issue():
            return self.client.post(path).raise_for_status().json()["path"].split("#")[1]
        def status(secret):
            with httpx.Client(base_url=self.url, headers={"X-Twiggy-Invite":secret}) as guest:
                return guest.get("/api/party-guest").status_code
        old = issue()
        limited = issue()
        self.assertEqual(status(old), 401)
        self.assertEqual(status(limited), 200)
        with self.backend.session() as service:
            service.db.execute("UPDATE party_invites SET expires = 0")
        self.assertEqual(status(limited), 401)
        revoked = issue()
        self.client.delete(path).raise_for_status()
        self.assertEqual(status(revoked), 401)
        changed = issue()
        self.party_config(budgets=(9000,9000),mode="group").raise_for_status()
        self.assertEqual(status(changed), 401)

    def test_hinglish_and_safe_alternatives(self):
        self.use(self.token(city="Chennai", diet="nonveg", allergens=["shellfish"]))
        unavailable = self.chat("I want prawn curry under 300")
        self.assertIn(("outcome", {"kind": "no_match"}), unavailable)
        self.assertIn("Eligible alternatives", json.dumps(unavailable))
        self.assertEqual(self.client.get("/api/cart").json()["items"], [])
        self.assertIn(("outcome", {"kind": "preview"}), self.chat("pehla wala"))
        cart = self.client.get("/api/cart").raise_for_status().json()
        self.assertLess(cart["total_paise"], 30000)
        self.assertTrue(all("shellfish" not in item["allergens"] for item in cart["items"]))
        self.use(self.token())
        mild = self.chat("300 ke andar kam teekha bina moongfali dikhao")
        self.assertIn(("outcome", {"kind":"suggestions"}), mild)
        self.assertIn("spice level of 2 or less", json.dumps(mild))
        self.party_config(mode="duo").raise_for_status()
        menu = self.client.get("/api/party/duo/participants/1/recommendations?preference=meal").raise_for_status().json()
        self.assertTrue(menu)
        self.assertTrue(all("egg" not in dish["allergens"] and dish["reason"] for dish in menu))

    def test_streamable_http_tools(self):
        self.assertEqual(self.client.post("/mcp").status_code, 401)
        token = self.token(budget=10000)
        self.use(token)
        self.assertEqual(self.client.post("/mcp", headers={"Origin": "https://invalid.example"}).status_code, 403)
        response = self.client.post(
            "/mcp", json={}, headers={"Host": "invalid.example", "Accept": "application/json, text/event-stream"},
        )
        self.assertEqual(response.status_code, 421)
        asyncio.run(self.call_tools(token))

    async def call_tools(self, token):
        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http:
            async with streamable_http_client(f"{self.url}/mcp", http_client=http) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    listing = await session.list_tools()
                    self.assertEqual({tool.name for tool in listing.tools}, TOOLS)
                    self.assertTrue(all(tool.outputSchema for tool in listing.tools))

                    async def call(name, arguments=None, *, fails=False):
                        result = await session.call_tool(name, arguments)
                        self.assertEqual(result.isError, fails, result.content)
                        return result.structuredContent

                    restaurants = await call("search_restaurants", {"limit": 1})
                    restaurant, = restaurants["result"]
                    menu = await call("get_menu", {"restaurant_id": restaurant["id"]})
                    dish = next(d for d in menu["result"] if d["price_paise"] < 200000)
                    await call("add_to_cart", {"dish_id": dish["id"]})
                    cart = await call("view_cart")
                    self.assertEqual(cart["result"]["items"][0]["id"], dish["id"])
                    preview = await call("preview_order")
                    confirmation_id = preview["confirmation_id"]
                    await call("place_order", {"confirmation_id": confirmation_id}, fails=True)
                    args = {"confirmation_id": confirmation_id, "confirmed": True}
                    order = await call("place_order", args)
                    await call("place_order", args, fails=True)
                    order_args = {"order_id": order["order_id"]}
                    self.assertEqual((await call("track_order", order_args))["status"], "PLACED")
                    self.assertEqual((await call("cancel_order", order_args))["status"], "CANCELLED")
