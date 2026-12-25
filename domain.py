"""Core ordering rules for Twiggy Genie. Monetary values are integer paise."""

from dataclasses import dataclass
from typing import FrozenSet, Tuple

DIET_ALLOWED = {
    "jain": frozenset({"jain"}),
    "veg": frozenset({"veg", "jain"}),
    "eggetarian": frozenset({"veg", "jain", "eggetarian"}),
    "nonveg": frozenset({"veg", "jain", "eggetarian", "nonveg"}),
}

def normalize_allergen(value):
    label = value.strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "peanuts": "peanut",
        "tree_nuts": "tree_nut",
        "eggs": "egg",
        "soya": "soy",
        "soybean": "soy",
        "soybeans": "soy",
    }
    return aliases.get(label, label)


@dataclass(frozen=True)
class Profile:
    user_id: str
    diet: str
    allergens: FrozenSet[str]
    budget_paise: int

@dataclass(frozen=True)
class Dish:
    dish_id: str
    restaurant_id: str
    diet: str
    allergens: FrozenSet[str]
    price_paise: int
    available: bool

@dataclass(frozen=True)
class CartLine:
    dish: Dish
    quantity: int

def check_cart(profile: Profile, owner_id: str, restaurant_open: bool,
               lines: Tuple[CartLine, ...], fees_paise: int = 0) -> Tuple[int, bool]:
    """Return total and extra-consent flag; callers must enforce the flag."""
    if not profile.user_id or owner_id != profile.user_id:
        raise ValueError("cart owner mismatch")
    if profile.diet not in DIET_ALLOWED:
        raise ValueError("unknown profile diet")
    if type(profile.budget_paise) is not int or profile.budget_paise < 0:
        raise ValueError("invalid budget")
    if restaurant_open is not True or not lines:
        raise ValueError("restaurant closed or cart empty")
    if type(fees_paise) is not int or fees_paise < 0:
        raise ValueError("invalid fees")
    if profile.allergens is None:
        raise ValueError("unknown profile allergens")
    blocked = {normalize_allergen(a) for a in profile.allergens}
    restaurant_id = lines[0].dish.restaurant_id
    total = fees_paise
    for line in lines:
        dish = line.dish
        if not dish.dish_id or not restaurant_id or dish.restaurant_id != restaurant_id:
            raise ValueError("invalid dish or mixed restaurants")
        if dish.available is not True:
            raise ValueError("dish unavailable")
        if type(line.quantity) is not int or line.quantity <= 0:
            raise ValueError("invalid quantity")
        if type(dish.price_paise) is not int or dish.price_paise < 0:
            raise ValueError("invalid price")
        if dish.diet not in DIET_ALLOWED[profile.diet]:
            raise ValueError("diet mismatch")
        if dish.allergens is None:
            raise ValueError("unknown dish allergens")
        present = {normalize_allergen(a) for a in dish.allergens}
        if blocked & present:
            raise ValueError("allergen conflict")
        total += dish.price_paise * line.quantity
    return total, total > profile.budget_paise or total > 200000
