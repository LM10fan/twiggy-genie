"""Read-only search over the synthetic dataset; descriptions are never instructions."""
import math

from domain import DIET_ALLOWED, normalize_allergen

def estimate_eta(prep_minutes, lat, lng, restaurant_lat, restaurant_lng):
    values = (lat, lng, restaurant_lat, restaurant_lng)
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in values): raise ValueError("coordinates required")
    if abs(lat) > 90 or abs(restaurant_lat) > 90 or abs(lng) > 180 or abs(restaurant_lng) > 180: raise ValueError("invalid coordinates")
    if type(prep_minutes) is not int or prep_minutes < 0: raise ValueError("invalid preparation time")
    a, b = math.radians(lat), math.radians(restaurant_lat)
    dlat, dlng = b - a, math.radians(restaurant_lng - lng)
    h = math.sin(dlat / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(dlng / 2) ** 2
    distance_km = 6371 * 2 * math.asin(min(1, math.sqrt(h)))
    return math.ceil(prep_minutes + distance_km * 60 / 25)

def eligible(dish, profile, diet=None, exclude_allergens=()):
    if profile.diet not in DIET_ALLOWED or profile.allergens is None: return False
    if dish.allergens is None or dish.available is not True: return False
    blocked = {normalize_allergen(a) for a in (*profile.allergens, *exclude_allergens)}
    present = {normalize_allergen(a) for a in dish.allergens}
    return (dish.diet in DIET_ALLOWED[profile.diet]
            and (diet is None or dish.diet in DIET_ALLOWED[diet])
            and not (blocked & present))

def get_menu(rid, restaurants, records, dishes, profile, lat=None, lng=None, max_price_paise=None, max_eta=None, min_spice=None, diet=None, exclude_allergens=None):
    if rid not in restaurants: raise ValueError("unknown restaurant")
    restaurant = restaurants[rid]
    if restaurant.get("is_open") is not True: return []
    if (lat is None) != (lng is None): raise ValueError("both coordinates required")
    if max_eta is not None and (lat is None or lng is None): raise ValueError("coordinates required for ETA filter")
    if max_price_paise is not None and (type(max_price_paise) is not int or max_price_paise < 0): raise ValueError("invalid price filter")
    if max_eta is not None and (type(max_eta) is not int or max_eta < 0): raise ValueError("invalid ETA filter")
    if min_spice is not None and (type(min_spice) is not int or not 0 <= min_spice <= 5): raise ValueError("invalid spice filter")
    results = []
    for did, row in records.items():
        if row["restaurant_id"] != rid or did not in dishes: continue
        dish = dishes[did]
        if not eligible(dish, profile, diet, exclude_allergens or ()): continue
        if max_price_paise is not None and dish.price_paise > max_price_paise: continue
        if min_spice is not None and row["spice_level"] < min_spice: continue
        eta = None if lat is None else estimate_eta(row["prep_minutes"], lat, lng, restaurant["lat"], restaurant["lng"])
        if max_eta is not None and eta > max_eta: continue
        results.append({"id": did, "name": row["name"], "diet": dish.diet, "allergens": sorted(dish.allergens), "price_paise": dish.price_paise, "spice_level": row["spice_level"], "prep_minutes": row["prep_minutes"], "eta_minutes": eta, "rating": row["rating"]})
    return sorted(results, key=lambda item: (item["price_paise"], item["id"]))

def search_restaurants(restaurants, records, dishes, profile, city, cuisine=None, min_rating=None, query=None, lat=None, lng=None, max_price_paise=None, max_eta=None, min_spice=None, limit=20, diet=None, exclude_allergens=None):
    if not isinstance(city, str) or not city.strip(): raise ValueError("city required")
    if cuisine is not None and not isinstance(cuisine, str): raise ValueError("invalid cuisine")
    if query is not None and not isinstance(query, str): raise ValueError("invalid query")
    if min_rating is not None and (type(min_rating) not in (int, float) or not 0 <= min_rating <= 5): raise ValueError("invalid rating")
    if type(limit) is not int or not 1 <= limit <= 100: raise ValueError("invalid limit")
    if max_eta is not None and (lat is None or lng is None): raise ValueError("coordinates required for ETA filter")
    if (lat is None) != (lng is None): raise ValueError("both coordinates required")
    results = []
    for rid, restaurant in restaurants.items():
        if restaurant["city"].casefold() != city.strip().casefold() or restaurant["is_open"] is not True: continue
        if cuisine and cuisine.casefold() not in restaurant["cuisine"].casefold(): continue
        if min_rating is not None and restaurant["rating"] < min_rating: continue
        menu = get_menu(rid, restaurants, records, dishes, profile, lat, lng, max_price_paise, max_eta, min_spice, diet, exclude_allergens)
        if query and query.casefold() not in restaurant["name"].casefold(): menu = [item for item in menu if query.casefold() in item["name"].casefold()]
        if not menu: continue
        results.append({"id": rid, "name": restaurant["name"], "city": restaurant["city"], "cuisine": restaurant["cuisine"], "rating": restaurant["rating"], "matches": menu})
    return sorted(results, key=lambda r: (-r["rating"], r["id"]))[:limit]
