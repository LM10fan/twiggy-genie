import sqlite3
import unittest
import accounts
import commerce
import dataset
from service import Service

class Facade(unittest.TestCase):
    def test_authenticated_simulated_flow(self):
        db = sqlite3.connect(":memory:")
        accounts.init_schema(db)
        commerce.init_schema(db)
        a = accounts.create_eval_user(db, "veg", ["peanut"], "Bengaluru", 100000)
        b = accounts.create_eval_user(db, "veg", [], "Bengaluru", 100000)
        db.commit()
        restaurants, records, dishes = dataset.load_catalog("twiggy_genie_v1")
        svc = Service(db, restaurants, records, dishes)
        self.assertRaises(PermissionError, svc.view_cart, "bad")
        found = svc.search_restaurants(a, limit=1)
        self.assertTrue(found)
        rid = found[0]["id"]
        menu = svc.get_menu(a, rid)
        self.assertTrue(menu)
        dish_id = menu[0]["id"]
        other = next(did for did, dish in dishes.items() if restaurants[dish.restaurant_id]["city"].casefold() != "bengaluru")
        self.assertRaises(ValueError, svc.add_to_cart, a, other, 1)
        svc.add_to_cart(a, dish_id, 1)
        self.assertEqual(svc.view_cart(b)["items"], [])
        preview = svc.preview_order(a)
        cid = preview["confirmation_id"]
        self.assertRaises(ValueError, svc.place_order, b, cid, True, True)
        self.assertRaises(ValueError, svc.place_order, a, cid)
        order = svc.place_order(a, cid, True, True)
        self.assertTrue(order["simulated"])
        self.assertRaises(ValueError, svc.track_order, b, order["order_id"])
        self.assertEqual(svc.track_order(a, order["order_id"])["status"], "PLACED")
        self.assertEqual(svc.cancel_order(a, order["order_id"])["status"], "CANCELLED")
