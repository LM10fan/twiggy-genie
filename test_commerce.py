import sqlite3
import unittest

import accounts
import commerce
from domain import Dish

class Commerce(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        accounts.init_schema(self.db)
        commerce.init_schema(self.db)
        token = accounts.create_eval_user(self.db, "veg", ["peanut"], "Delhi", 50000)
        self.owner = accounts.resolve_token(self.db, token)[0]
        self.db.commit()
        self.restaurants = {"r": {"is_open": True}}
        self.dishes = {"safe": Dish("safe", "r", "veg", frozenset(), 10000, True), "nut": Dish("nut", "r", "veg", frozenset({"peanut"}), 10000, True), "meat": Dish("meat", "r", "nonveg", frozenset(), 10000, True)}

    def test_checkout_needs_current_preview_and_acceptance(self):
        commerce.add_to_cart(self.db, self.owner, "safe", 1, self.restaurants, self.dishes)
        snapshot, token = commerce.preview_order(self.db, self.owner, self.restaurants, self.dishes)
        self.assertEqual(snapshot["total_paise"], 10000)
        self.assertRaises(ValueError, commerce.place_order, self.db, self.owner, token, self.restaurants, self.dishes, False)
        order_id = commerce.place_order(self.db, self.owner, token, self.restaurants, self.dishes, True)
        self.assertEqual(self.db.execute("SELECT owner FROM orders WHERE id = ?", (order_id,)).fetchone()[0], self.owner)
        self.assertEqual(commerce._entries(self.db, self.owner), {})
        self.assertRaises(ValueError, commerce.place_order, self.db, self.owner, token, self.restaurants, self.dishes, True)

    def test_cart_edits_invalidate_preview(self):
        commerce.add_to_cart(self.db, self.owner, "safe", 1, self.restaurants, self.dishes)
        _, token = commerce.preview_order(self.db, self.owner, self.restaurants, self.dishes)
        commerce.add_to_cart(self.db, self.owner, "safe", 1, self.restaurants, self.dishes)
        self.assertRaises(ValueError, commerce.place_order, self.db, self.owner, token, self.restaurants, self.dishes, True)
        self.assertEqual(commerce._entries(self.db, self.owner)["safe"], 2)

    def test_diet_and_allergens_fail_before_cart_write(self):
        self.assertRaises(ValueError, commerce.add_to_cart, self.db, self.owner, "nut", 1, self.restaurants, self.dishes)
        self.assertRaises(ValueError, commerce.add_to_cart, self.db, self.owner, "meat", 1, self.restaurants, self.dishes)
        self.assertEqual(commerce._entries(self.db, self.owner), {})
        self.restaurants["r"]["is_open"] = False
        self.assertRaises(ValueError, commerce.add_to_cart, self.db, self.owner, "safe", 1, self.restaurants, self.dishes)

    def test_above_budget_requires_additional_confirmation(self):
        commerce.add_to_cart(self.db, self.owner, "safe", 6, self.restaurants, self.dishes)
        snapshot, token = commerce.preview_order(self.db, self.owner, self.restaurants, self.dishes)
        self.assertTrue(snapshot["extra_required"])
        self.assertRaises(ValueError, commerce.place_order, self.db, self.owner, token, self.restaurants, self.dishes, True)
        order = commerce.place_order(self.db, self.owner, token, self.restaurants, self.dishes, True, True)
        self.assertTrue(order)

    def test_status_and_owner_scoped_cancel(self):
        self.assertEqual([commerce.status_at(100, False, n) for n in (100, 130, 160, 190, 220)], ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"])
        commerce.add_to_cart(self.db, self.owner, "safe", 1, self.restaurants, self.dishes)
        _, token = commerce.preview_order(self.db, self.owner, self.restaurants, self.dishes)
        order = commerce.place_order(self.db, self.owner, token, self.restaurants, self.dishes, True)
        self.assertRaises(ValueError, commerce.track_order, self.db, "other", order)
        self.assertRaises(ValueError, commerce.cancel_order, self.db, "other", order)
        self.assertEqual(commerce.cancel_order(self.db, self.owner, order), "CANCELLED")
        self.assertEqual(commerce.track_order(self.db, self.owner, order)["status"], "CANCELLED")
    
    def test_cart_edit_and_restore_invalidate_preview(self):
        self.assertEqual(commerce.view_cart(self.db, self.owner, self.restaurants, self.dishes)["items"], [])
        commerce.add_to_cart(self.db, self.owner, "safe", 1, self.restaurants, self.dishes)
        _, token = commerce.preview_order(self.db, self.owner, self.restaurants, self.dishes)
        commerce.set_quantity(self.db, self.owner, "safe", 2, self.restaurants, self.dishes)
        commerce.set_quantity(self.db, self.owner, "safe", 1, self.restaurants, self.dishes)
        self.assertRaises(ValueError, commerce.place_order, self.db, self.owner, token, self.restaurants, self.dishes, True)
        self.assertRaises(ValueError, commerce.set_quantity, self.db, "other", "safe", 0, self.restaurants, self.dishes)
        self.assertEqual(commerce.set_quantity(self.db, self.owner, "safe", 0, self.restaurants, self.dishes)["items"], [])
        self.assertRaises(ValueError, commerce.preview_order, self.db, self.owner, self.restaurants, self.dishes)
        