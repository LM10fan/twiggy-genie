"""Owner-scoped participant carts with independent dietary checks and hard caps."""
import hashlib
import json
import secrets
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import accounts
import commerce
import confirmation
import search
from domain import CartLine, DIET_ALLOWED, Profile, check_cart
from genie_intent import CITY_CENTRES

INVITE_TTL = 3600
MEALS = {
    "breakfast": ("idli", "upma", "dosa", "poha", "vada"),
    "lunch": ("thali", "biryani", "rice", "khichdi", "bowl"),
    "snack": ("chaat", "puri", "roll", "pav", "salad"),
    "dinner": ("thali", "biryani", "dal", "roti", "curry"),
}


def local_meal():
    hour = datetime.now(ZoneInfo("Asia/Kolkata")).hour
    return "breakfast" if hour < 11 else "lunch" if hour < 15 else "snack" if hour < 18 else "dinner"


def init_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS party_carts (
        owner TEXT REFERENCES users(id) NOT NULL,
        mode TEXT NOT NULL,
        draft TEXT NOT NULL,
        PRIMARY KEY (owner, mode)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS party_invites (
        owner TEXT REFERENCES users(id) NOT NULL,
        mode TEXT NOT NULL,
        participant INTEGER NOT NULL,
        digest TEXT NOT NULL UNIQUE,
        expires REAL NOT NULL,
        PRIMARY KEY (owner, mode, participant)
    )""")


class Party:
    def __init__(self, service, token, mode):
        owner, profile, _ = service.identity(token)
        self.bind(service, owner, profile, mode)

    def bind(self, service, owner, profile, mode):
        self.service, self.db = service, service.db
        self.owner, self.profile, self.mode = owner, profile, mode

    @classmethod
    def from_invite(cls, service, token):
        if not token or len(token) > 128 or not token.isascii():
            raise PermissionError("invalid or expired invite")
        digest = hashlib.sha256(token.encode("ascii")).hexdigest()
        row = service.db.execute(
            "SELECT i.owner, i.mode, i.participant, u.profile FROM party_invites i "
            "JOIN users u ON u.id = i.owner WHERE i.digest = ? AND i.expires > ?",
            (digest, time.time()),
        ).fetchone()
        if not row:
            raise PermissionError("invalid or expired invite")
        owner, mode, index, profile = row
        party = cls.__new__(cls)
        party.bind(service, owner, json.loads(profile), mode)
        return party, index

    def issue_invite(self, index):
        with commerce.atomic(self.db):
            draft = self.load()
            self.require_configured(draft)
            if index == 0:
                raise ValueError("the account owner's cart cannot be shared")
            self.participant(draft, index)
            token = secrets.token_urlsafe(32)
            expires = time.time() + INVITE_TTL
            self.db.execute(
                "INSERT INTO party_invites VALUES (?, ?, ?, ?, ?) ON CONFLICT(owner, mode, participant) "
                "DO UPDATE SET digest = excluded.digest, expires = excluded.expires",
                (self.owner, self.mode, index, hashlib.sha256(token.encode("ascii")).hexdigest(), expires),
            )
            return {"path": "/join#" + token, "expires": expires}

    def revoke_invites(self, index=None):
        if index is None:
            self.db.execute("DELETE FROM party_invites WHERE owner = ? AND mode = ?", (self.owner, self.mode))
        else:
            self.db.execute("DELETE FROM party_invites WHERE owner = ? AND mode = ? AND participant = ?",
                            (self.owner, self.mode, index))

    def assigned_cart(self, snapshot, index):
        person = snapshot["participants"][index]
        # This allowlist excludes the host profile, owner ID, other diners and all receipts.
        return {key: person[key] for key in ("name", "diet", "allergens", "budget_paise", "items", "total_paise")}

    def load(self):
        row = self.db.execute("SELECT draft FROM party_carts WHERE owner = ? AND mode = ?",
                              (self.owner, self.mode)).fetchone()
        if row:
            return json.loads(row[0])
        defaults = [
            {"name": "You", **{key: self.profile[key] for key in ("diet", "allergens", "budget_paise")}},
            {"name": "Guest 1", "diet": "veg", "allergens": [], "budget_paise": self.profile["budget_paise"]},
        ]
        if self.mode == "group":
            defaults.append(defaults[-1] | {"name": "Guest 2"})
        return {"participants": defaults, "lines": [{} for _ in defaults], "revision": None}

    def save(self, draft):
        self.db.execute(
            "INSERT INTO party_carts VALUES (?, ?, ?) "
            "ON CONFLICT(owner, mode) DO UPDATE SET draft = excluded.draft",
            (self.owner, self.mode, json.dumps(draft)),
        )

    def changed(self, draft):
        draft["revision"] = secrets.token_hex(16)
        draft.pop("approval", None)
        self.save(draft)

    def restrictions(self, index, person):
        diet = person["diet"]
        allergens = set(person["allergens"])
        if index == 0:
            # The account owner's participant can add restrictions, never relax them.
            saved = self.profile["diet"]
            if len(DIET_ALLOWED[saved]) < len(DIET_ALLOWED[diet]):
                diet = saved
            allergens.update(self.profile["allergens"])
        return Profile(self.owner, diet, frozenset(allergens), person["budget_paise"])

    def snapshot(self, draft):
        parties, all_items = [], []
        restaurant_id = None
        for index, (person, lines) in enumerate(zip(draft["participants"], draft["lines"], strict=True)):
            profile = self.restrictions(index, person)
            items, total = [], 0
            if lines:
                if any(dish_id not in self.service.dishes for dish_id in lines):
                    raise ValueError("unknown dish")
                cart_lines = tuple(CartLine(self.service.dishes[dish_id], count)
                                   for dish_id, count in sorted(lines.items()))
                rid = cart_lines[0].dish.restaurant_id
                restaurant = self.service.restaurants.get(rid)
                if not restaurant or restaurant["city"].casefold() != self.profile["city"].casefold():
                    raise ValueError("choose a restaurant in your city")
                if restaurant_id is not None and restaurant_id != rid:
                    raise ValueError("all participants must order from the same restaurant")
                restaurant_id = rid
                total, _ = check_cart(profile, self.owner, restaurant["is_open"], cart_lines)
                if total > profile.budget_paise:
                    raise ValueError(f"participant {index + 1} exceeds their budget")
                items = [{
                    "id": line.dish.dish_id, "restaurant": rid, "diet": line.dish.diet,
                    "allergens": sorted(line.dish.allergens), "price_paise": line.dish.price_paise,
                    "available": line.dish.available, "quantity": line.quantity,
                    "name": self.service.records[line.dish.dish_id]["name"], "participant": index,
                } for line in cart_lines]
            parties.append(person | {"effective_diet": profile.diet, "effective_allergens": sorted(profile.allergens),
                                     "items": items, "total_paise": total})
            all_items.extend(items)
        total = sum(person["total_paise"] for person in parties)
        return {
            "owner": self.owner, "profile": self.profile, "mode": self.mode, "revision": draft["revision"],
            "participants": parties, "items": all_items, "restaurant": restaurant_id, "open": bool(restaurant_id),
            "fees_paise": 0, "total_paise": total, "simulated": True,
            "extra_required": total > self.profile["budget_paise"] or total > 200000,
        }

    def update_participants(self, participants):
        with commerce.atomic(self.db):
            draft = self.load()
            if len(participants) < len(draft["lines"]) and any(draft["lines"][len(participants):]):
                raise ValueError("remove dishes before removing their participant")
            if participants != draft["participants"]:
                self.revoke_invites()
            draft["participants"] = participants
            draft["lines"] = (draft["lines"] + [{} for _ in participants])[:len(participants)]
            self.changed(draft)
            return self.snapshot(draft)

    @staticmethod
    def require_configured(draft):
        if draft["revision"] is None:
            raise ValueError("save each participant's preferences first")

    def set_line(self, index, dish_id, quantity):
        with commerce.atomic(self.db):
            return self.write_line(index, dish_id, quantity)

    def write_line(self, index, dish_id, quantity):
        """Update an assignment inside the caller's write transaction."""
        draft = self.load()
        self.require_configured(draft)
        self.participant(draft, index)
        if quantity:
            draft["lines"][index][dish_id] = quantity
        else:
            draft["lines"][index].pop(dish_id, None)
        self.changed(draft)
        return self.snapshot(draft)

    @staticmethod
    def participant(draft, index):
        if not 0 <= index < len(draft["participants"]):
            raise ValueError("unknown participant")
        return draft["participants"][index]

    def recommendations(self, index, preference, limit=6):
        draft = self.load()
        self.require_configured(draft)
        person = self.participant(draft, index)
        snapshot = self.snapshot(draft)
        profile = self.restrictions(index, person)
        remaining = person["budget_paise"] - snapshot["participants"][index]["total_paise"]
        city = self.profile["city"]
        coords = CITY_CENTRES.get(city.casefold(), (None, None))
        filters = {"lat": coords[0], "lng": coords[1], "max_price_paise": remaining}
        catalog = (self.service.restaurants, self.service.records, self.service.dishes)
        rid = snapshot["restaurant"]
        if rid:
            menus = [(rid, search.get_menu(rid, *catalog, profile, **filters))]
        else:
            shops = search.search_restaurants(*catalog, profile, city, limit=100, **filters)
            menus = [(shop["id"], shop["matches"]) for shop in shops]
        dishes = [(rid, item) for rid, menu in menus for item in menu
                  if item["id"] not in draft["lines"][index]]
        if preference == "mild":
            dishes = [(rid, item) for rid, item in dishes if item["spice_level"] <= 2]
        meal = local_meal() if preference == "meal" else None
        titles = {"value": "Lowest price first", "fast": "Shortest estimated delivery first",
                  "mild": "Mild dishes, highest rated first", "rating": "Highest dish rating first"}
        def meal_match(item):
            return meal is not None and any(word in item["name"].casefold() for word in MEALS[meal])

        def rank(entry):
            item = entry[1]
            if meal:
                return (not meal_match(item), -item["rating"])
            return (
                item["eta_minutes"] if item["eta_minutes"] is not None else item["prep_minutes"]
            ) if preference == "fast" else item["price_paise"] if preference == "value" else -item["rating"]
        dishes.sort(key=lambda pair: (rank(pair), pair[1]["price_paise"], pair[1]["id"]))
        options = []
        for rid, item in dishes[:limit]:
            if meal:
                rank_reason = (f"Dish name matches the {meal} shortlist for India time." if meal_match(item)
                               else f"Eligible fallback outside the {meal} shortlist.")
            else:
                rank_reason = titles[preference] + "."
            options.append({
                **item, "restaurant_name": self.service.restaurants[rid]["name"],
                "reason": f"Fits the {profile.diet} diet, saved allergen exclusions and remaining budget. {rank_reason}",
            })
        return options

    def preview(self):
        with commerce.atomic(self.db):
            draft = self.load()
            snapshot = self.snapshot(draft)
            if any(not person["items"] for person in snapshot["participants"]):
                raise ValueError("add an eligible dish for each participant before previewing")
            token = confirmation.issue(self.db, self.owner, confirmation.snapshot_digest(snapshot), snapshot["extra_required"])
            draft["approval"] = {"token": token, "stage": 1, "receipt": secrets.token_urlsafe(24),
                                 "expires": time.time() + confirmation.TTL_SECONDS}
            self.save(draft)
            return {"cart": snapshot, "receipt": draft["approval"]["receipt"], "stage": 1}

    def confirm(self, receipt):
        with commerce.atomic(self.db):
            draft = self.load()
            approval = draft.get("approval")
            if not approval or approval["receipt"] != receipt or time.time() >= approval["expires"]:
                raise ValueError("open a fresh checkout preview")
            snapshot = self.snapshot(draft)
            if approval["stage"] == 1 and snapshot["extra_required"]:
                approval.update(stage=2, receipt=secrets.token_urlsafe(24))
                self.save(draft)
                return {"cart": snapshot, "receipt": approval["receipt"], "stage": 2}
            if not confirmation.consume(self.db, self.owner, approval["token"],
                                        confirmation.snapshot_digest(snapshot), approval["stage"] == 2):
                raise ValueError("open a fresh checkout preview")
            order_id = secrets.token_hex(16)
            self.db.execute("INSERT INTO orders VALUES (?, ?, ?, ?, 0)",
                            (order_id, self.owner, json.dumps(snapshot), time.time()))
            draft["lines"] = [{} for _ in draft["participants"]]
            self.revoke_invites()
            self.changed(draft)
            return {"order_id": order_id, "status": "PLACED", "simulated": True}


def clean_person(name, diet, allergens, budget_paise):
    person = accounts.clean_profile(diet, allergens, "unused", budget_paise)
    if not name.strip():
        raise ValueError("participant name is required")
    return {"name": name.strip(), **{key: person[key] for key in ("diet", "allergens", "budget_paise")}}
