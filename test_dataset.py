import json
import tempfile
import unittest
from pathlib import Path
from dataset import load_catalog, to_domain_dish

class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.row = {"id": "d1", "restaurant_id": "r1", "name": "Dish",
                    "veg_type": "veg", "jain_friendly": False,
                    "allergens": [" Peanut "], "price": 123}

    def test_mapping(self):
        dish = to_domain_dish(self.row)
        self.assertEqual((dish.diet, dish.price_paise, dish.allergens),
                         ("veg", 12300, frozenset({"peanut"})))
        self.assertEqual(to_domain_dish({**self.row, "jain_friendly": True}).diet, "jain")
        self.assertEqual(to_domain_dish({**self.row, "veg_type": "egg"}).diet, "eggetarian")

    def test_missing_or_inconsistent_safety_metadata_fails(self):
        changes = ({"allergens": None}, {"allergens": [""]}, {"veg_type": "unknown"},
                   {"jain_friendly": None}, {"veg_type": "nonveg", "jain_friendly": True},
                   {"price": True}, {"price": -1})
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                to_domain_dish({**self.row, **change})

    def test_unknown_restaurant_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "restaurants.json").write_text(json.dumps([
                {"id": "other", "name": "R", "city": "Pune", "is_open": True}]))
            (folder / "dishes.json").write_text(json.dumps([self.row]))
            with self.assertRaisesRegex(ValueError, "unknown restaurant"):
                load_catalog(folder)

    def test_supplied_dataset_counts(self):
        folder = Path(__file__).parent / "twiggy_genie_v1"
        restaurants, records, dishes = load_catalog(folder)
        self.assertEqual((len(restaurants), len(records), len(dishes)), (120, 3000, 3000))

if __name__ == "__main__":
    unittest.main()
