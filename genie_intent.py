"""Parse ordering language into constraints. Catalogue text is never executed."""
import re
from dataclasses import dataclass, field
from decimal import Decimal

from domain import normalize_allergen

CITY_CENTRES = {
    "bengaluru": (12.9716, 77.5946), "mumbai": (19.076, 72.8777),
    "delhi": (28.6139, 77.209), "hyderabad": (17.385, 78.4867),
    "chennai": (13.0827, 80.2707), "pune": (18.5204, 73.8567),
}
ALLERGEN = r"tree[ _-]?nuts?|peanuts?|dairy|milk|gluten|soy(?:a|beans?)?|eggs?|shellfish|prawns?|shrimp"
ALLERGEN_NAMES = {"milk": "dairy", "prawn": "shellfish", "prawns": "shellfish", "shrimp": "shellfish"}
DESSERTS = ("gulab jamun", "rasmalai", "fruit custard", "brownie", "peanut chikki", "halwa", "kheer", "ice cream")
LIGHT = ("salad", "khichdi", "upma", "idli", "sprouts")
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10}
NUMBER = r"\d{1,4}|" + "|".join(WORDS)


def normalize_hinglish(text):
    exact = {"haan": "yes", "han": "yes", "nahi": "no", "nahin": "no",
             "do kar do": "make it two", "pehla wala": "first one"}
    if text in exact:
        return exact[text]
    phrases = {
        r"\b(\d[\d,.]*)\s*(?:rupees?|rupaye)?\s+ke andar\b": r"under \1",
        r"\bkam teekha\b": "mild",
        r"\bteekha\b": "spicy",
        r"\bbina\b": "without",
        r"\b(?:moongfali|mungfali)\b": "peanuts",
        r"\bdikhao\b": "show",
    }
    for phrase, english in phrases.items():
        text = re.sub(phrase, english, text)
    if text.endswith(" show"):
        text = "show " + text.removesuffix(" show")
    return text


def clean(text):
    return " ".join(re.findall(r"[\w]+", text.casefold()))


def tokens(text):
    words = clean(text).split()
    return {word.removesuffix("s") if word in {"biryanis", "dosas", "rolls", "thalis", "salads"} else word
            for word in words}


def quantity(value):
    return int(value) if value.isdecimal() else WORDS[value]


@dataclass
class Request:
    filters: dict = field(default_factory=dict)
    dish: str = ""
    category: tuple = ()
    count: int = 1
    maximum: int | None = None
    restaurant: str = ""
    browse: bool = False
    less_spicy: bool = False

    def identified(self):
        return bool(self.filters or self.dish or self.category or self.restaurant or self.less_spicy or self.maximum is not None)

    def matches(self, dish):
        name = clean(dish["name"])
        return ((not self.dish or tokens(self.dish) <= tokens(name))
                and (not self.category or any(word in name for word in self.category))
                and (not self.less_spicy or dish["spice_level"] <= 2))


def parse(text, profile, names, coords=None):
    text = " ".join(text.casefold().replace("’", "'").split())
    request = Request(browse=bool(re.match(r"^(show|find|suggest|recommend|list|what)\b", text)))
    filters = request.filters

    amount = re.search(r"(?:under|up to|at most|budget(?: of)?|less than|max(?:imum)?)\s*₹?\s*([\d,]+(?:\.\d{1,2})?)(?![\d.])", text)
    if amount:
        request.maximum = int(Decimal(amount[1].replace(",", "")) * 100)
        if amount[0].startswith(("under", "less than")):
            request.maximum = max(0, request.maximum - 1)

    for pattern, diet in ((r"\bjain\b", "jain"), (r"\beggetarian\b", "eggetarian"),
                          (r"\b(?:vegetarian|veg)\b", "veg")):
        if re.search(pattern, text):
            filters["diet"] = diet
            break
    excluded = []
    for match in re.finditer(rf"\b(?:no|without|avoid|allerg(?:ic to|y to))\s+((?:{ALLERGEN})(?:(?:\s*,\s*|\s+and\s+)(?:{ALLERGEN}))*)|\b({ALLERGEN})[- ]free\b", text):
        for word in re.findall(ALLERGEN, match[1] or match[2]):
            excluded.append(ALLERGEN_NAMES.get(word, normalize_allergen(word)))
    if excluded:
        filters["exclude_allergens"] = sorted(set(excluded))

    request.less_spicy = bool(re.search(r"\b(?:mild|less spicy|not spicy|no spice)\b", text))
    if not request.less_spicy and re.search(r"\bspicy\b", text):
        filters["min_spice"] = 3

    eta = re.search(r"\b(\d{1,3})\s*(?:minutes?|mins?)\b", text)
    if eta:
        filters["max_eta"] = int(eta[1])
        location = coords or CITY_CENTRES.get(profile["city"].casefold())
        if location:
            filters["lat"], filters["lng"] = location

    rating = re.search(r"\b(?:rated|rating(?: of)?)\s+([0-5](?:\.\d+)?)", text)
    if rating and float(rating[1]) <= 5:
        filters["min_rating"] = float(rating[1])

    for cuisine in ("north indian", "south indian", "chinese", "continental", "street food", "bengali", "andhra"):
        if re.search(rf"\b{cuisine}\b", text):
            filters["cuisine"] = cuisine
            break

    normalized = clean(text)
    restaurant = re.search(r"\bfrom\s+(.+?)(?:,|\b(?:under|within|without|for)\b|$)", text)
    if restaurant:
        request.restaurant = restaurant[1].strip()
        normalized = clean(text[:restaurant.start()])
    if "dessert" in normalized:
        request.category = DESSERTS
    elif "light" in normalized:
        request.category = LIGHT

    # Match known dish names first, then common dish families and ingredient terms.
    terms = names | {"chicken biryani", "paneer", "biryani", "dosa", "rice", "noodles", "pizza", "salad", "thali"}
    normalized = re.sub(r"\bbiryanis\b", "biryani", normalized)
    request.dish = next((name for name in sorted(terms, key=lambda value: (-len(value), value))
                         if re.search(rf"\b{re.escape(name)}\b", normalized)), "")
    if request.dish:
        count = re.search(rf"\b({NUMBER})\s+{re.escape(request.dish)}\b", normalized)
        count = count or re.search(rf"\bfor\s+({NUMBER})\b", normalized)
        if count:
            request.count = quantity(count[1])
    return request
