"""Load the supplied synthetic catalogue; not a live restaurant feed."""
import json
from pathlib import Path
from domain import Dish

def _required_text(record, key):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing {key}")
    return value

def _read_list(path):
    with path.open(encoding="utf-8") as stream:
        records = json.load(stream)
    if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
        raise ValueError(f"expected records in {path.name}")
    return records

def to_domain_dish(row):
    dish_id = _required_text(row, "id")
    restaurant_id = _required_text(row, "restaurant_id")
    _required_text(row, "name")
    veg_type = row.get("veg_type")
    jain = row.get("jain_friendly")
    if veg_type not in ("veg", "egg", "nonveg") or type(jain) is not bool:
        raise ValueError("unknown dietary metadata")
    if jain and veg_type != "veg":
        raise ValueError("inconsistent Jain metadata")
    allergens = row.get("allergens")
    if not isinstance(allergens, list) or any(not isinstance(a, str) or not a.strip() for a in allergens):
        raise ValueError("unknown allergens")
    price = row.get("price")
    if type(price) is not int or price < 0:
        raise ValueError("invalid price")
    diet = "jain" if jain else {"veg": "veg", "egg": "eggetarian", "nonveg": "nonveg"}[veg_type]
    # Dataset has no dish availability field. This is a simulation assumption.
    return Dish(dish_id, restaurant_id, diet,
                frozenset(a.strip().lower() for a in allergens), price * 100, True)

def load_catalog(folder):
    """Return raw restaurant and dish records plus validated order-domain dishes."""
    folder = Path(folder)
    restaurants = {}
    for row in _read_list(folder / "restaurants.json"):
        rid = _required_text(row, "id")
        _required_text(row, "name")
        _required_text(row, "city")
        if type(row.get("is_open")) is not bool or rid in restaurants:
            raise ValueError("invalid or duplicate restaurant")
        restaurants[rid] = row
    records, order_dishes = {}, {}
    for row in _read_list(folder / "dishes.json"):
        dish = to_domain_dish(row)
        if dish.dish_id in records or dish.restaurant_id not in restaurants:
            raise ValueError("duplicate dish or unknown restaurant")
        records[dish.dish_id] = row
        order_dishes[dish.dish_id] = dish
    return restaurants, records, order_dishes
