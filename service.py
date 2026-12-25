"""Authenticated in-process facade for the synthetic prototype; not an HTTP/MCP server."""
import accounts
import commerce
import search
from domain import Profile

class Service:
    def __init__(self, db, restaurants, records, dishes):
        self.db, self.restaurants, self.records, self.dishes = db, restaurants, records, dishes

    def identity(self, token):
        identity = accounts.resolve_token(self.db, token)
        if identity is None: raise PermissionError("invalid or expired token")
        owner, p = identity
        profile = Profile(owner, p["diet"], frozenset(p["allergens"]), p["budget_paise"])
        return owner, p, profile

    def search_restaurants(self, token, **filters):
        _, p, profile = self.identity(token)
        return search.search_restaurants(self.restaurants, self.records, self.dishes, profile, p["city"], **filters)
    def get_menu(self, token, restaurant_id, **filters):
        _, p, profile = self.identity(token)
        restaurant = self.restaurants.get(restaurant_id)
        if restaurant is None or restaurant["city"].casefold() != p["city"].casefold(): raise ValueError("restaurant not found in city")
        return search.get_menu(restaurant_id, self.restaurants, self.records, self.dishes, profile, **filters)
    def add_to_cart(self, token, dish_id, quantity):
        owner, p, _ = self.identity(token)
        dish = self.dishes.get(dish_id)
        if dish is None: raise ValueError("unknown dish")
        restaurant = self.restaurants.get(dish.restaurant_id)
        if restaurant is None or restaurant["city"].casefold() != p["city"].casefold(): raise ValueError("restaurant not found in city")
        return commerce.add_to_cart(self.db, owner, dish_id, quantity, self.restaurants, self.dishes)
    def set_quantity(self, token, dish_id, quantity):
        owner, _, _ = self.identity(token)
        return commerce.set_quantity(self.db, owner, dish_id, quantity, self.restaurants, self.dishes)

    def replace_dish(self, token, old_id, new_id):
        owner, _, _ = self.identity(token)
        if old_id not in self.dishes or new_id not in self.dishes:
            raise ValueError("unknown dish")
        return commerce.replace_dish(self.db, owner, old_id, new_id, self.restaurants, self.dishes)

    def view_cart(self, token):
        owner, _, _ = self.identity(token)
        return commerce.view_cart(self.db, owner, self.restaurants, self.dishes)
    def preview_order(self, token):
        owner, _, _ = self.identity(token)
        snapshot, confirmation_id = commerce.preview_order(self.db, owner, self.restaurants, self.dishes)
        return {"preview": snapshot, "confirmation_id": confirmation_id, "simulated": True}

    def place_order(self, token, confirmation_id, confirmed=False, extra_confirmed=False):
        owner, _, _ = self.identity(token)
        order_id = commerce.place_order(self.db, owner, confirmation_id, self.restaurants, self.dishes, confirmed, extra_confirmed)
        return {"order_id": order_id, "status": "PLACED", "simulated": True}
    def latest_delivered_items(self, token):
        owner, _, _ = self.identity(token)
        return commerce.latest_delivered_items(self.db, owner)

    def track_order(self, token, order_id):
        owner, _, _ = self.identity(token)
        return commerce.track_order(self.db, owner, order_id)
    def cancel_order(self, token, order_id):
        owner, _, _ = self.identity(token)
        return {"status": commerce.cancel_order(self.db, owner, order_id), "simulated": True}
