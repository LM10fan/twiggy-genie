import unittest
from dataclasses import replace
from domain import CartLine, Dish, Profile, check_cart

class CartChecks(unittest.TestCase):
    def setUp(self):
        self.profile = Profile("u1", "veg", frozenset({"Peanut"}), 30000)
        self.dish = Dish("d1", "r1", "veg", frozenset(), 12000, True)

    def check(self, dish=None, qty=1, **kwargs):
        line = CartLine(dish or self.dish, qty)
        return check_cart(self.profile, kwargs.get("owner", "u1"),
                          kwargs.get("open", True), (line,), kwargs.get("fees", 0))

    def test_total_and_fees(self):
        self.assertEqual(self.check(qty=2, fees=1000), (25000, False))

    def test_budget_requires_extra_consent(self):
        self.assertEqual(self.check(qty=3), (36000, True))

    def test_high_total_requires_extra_consent(self):
        self.profile = replace(self.profile, budget_paise=300000)
        self.assertEqual(self.check(qty=17), (204000, True))

    def test_allergen_is_case_insensitive(self):
        with self.assertRaisesRegex(ValueError, "allergen conflict"):
            self.check(replace(self.dish, allergens=frozenset({" peanut "})))

    def test_diet_is_enforced(self):
        with self.assertRaisesRegex(ValueError, "diet mismatch"):
            self.check(replace(self.dish, diet="nonveg"))

    def test_unknown_allergens_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "unknown dish allergens"):
            self.check(replace(self.dish, allergens=None))

    def test_owner_and_closed_restaurant(self):
        with self.assertRaisesRegex(ValueError, "owner"):
            self.check(owner="u2")
        with self.assertRaisesRegex(ValueError, "closed"):
            self.check(open=False)

    def test_invalid_quantities(self):
        for quantity in (0, -1, True):
            with self.subTest(quantity=quantity):
                with self.assertRaisesRegex(ValueError, "quantity"):
                    self.check(qty=quantity)

if __name__ == "__main__":
    unittest.main()
