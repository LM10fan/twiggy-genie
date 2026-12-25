"""Genie's server-owned conversation state and deterministic ordering policy."""
import json
import re
from secrets import token_urlsafe

from domain import DIET_ALLOWED, normalize_allergen
from genie_intent import NUMBER, clean, normalize_hinglish, parse, quantity, tokens


def init_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS genie_state (owner TEXT PRIMARY KEY REFERENCES users(id), state TEXT NOT NULL)")


def money(paise):
    return f"₹{paise / 100:,.2f}"


class ToolRejected(ValueError):
    pass


class Genie:
    def __init__(self, service_factory, token, session, emit):
        self.service_factory = service_factory
        self.token = token
        self.session = session
        self.emit = emit
        with service_factory() as service:
            self.owner, self.profile, _ = service.identity(token)
            row = service.db.execute("SELECT state FROM genie_state WHERE owner = ?", (self.owner,)).fetchone()
            self.state = json.loads(row[0]) if row else {}
            self.records = service.records
            self.restaurants = service.restaurants
            self.names = {clean(record["name"].split(" (")[0]) for record in self.records.values()}

    def save(self):
        with self.service_factory() as service:
            service.db.execute(
                "INSERT INTO genie_state VALUES (?, ?) ON CONFLICT(owner) DO UPDATE SET state = excluded.state",
                (self.owner, json.dumps(self.state)),
            )

    def claim_approval(self, receipt):
        """Apply an approval transition only if this receipt is still current."""
        with self.service_factory() as service:
            changed = service.db.execute(
                "UPDATE genie_state SET state = ? WHERE owner = ? "
                "AND json_extract(state, '$.approval.receipt') = ?",
                (json.dumps(self.state), self.owner, receipt),
            )
            return changed.rowcount == 1

    async def call(self, name, **arguments):
        # Trace inputs except the bearer credential and one-use checkout ID.
        visible = {key: value for key, value in arguments.items() if key != "confirmation_id"}
        await self.emit("tool", {"name": name, "arguments": visible})
        result = await self.session.call_tool(name, arguments)
        if result.isError:
            await self.emit("tool_result", {"name": name, "ok": False})
            raise ToolRejected(" ".join(item.text for item in result.content if item.type == "text"))
        data = result.structuredContent
        await self.emit("tool_result", {"name": name, "ok": True})
        return data.get("result", data)

    async def cart_event(self, cart):
        items = [item | {"name": self.records[item["id"]]["name"]} for item in cart["items"]]
        await self.emit("cart", {"items": items, "total_paise": cart["total_paise"]})

    async def reply(self, text, outcome="reply"):
        # Emit complete clauses as they become available, followed by a typed outcome.
        await self.emit("text", {"text": text})
        await self.emit("outcome", {"kind": outcome})

    def apply_constraints(self, request):
        saved = self.state.setdefault("constraints", {})
        if request.maximum is not None:
            saved["maximum"] = min(request.maximum, saved.get("maximum", request.maximum))
        restrictions = request.filters
        saved["allergens"] = sorted(set(saved.get("allergens", [])) | set(restrictions.get("exclude_allergens", [])))
        diet = restrictions.get("diet")
        if diet is not None and len(DIET_ALLOWED[diet]) < len(DIET_ALLOWED.get(saved.get("diet"), DIET_ALLOWED["nonveg"])):
            saved["diet"] = diet
        restrictions["exclude_allergens"] = saved["allergens"]
        if "diet" in saved:
            restrictions["diet"] = saved["diet"]
        return saved

    def within_constraints(self, cart):
        rules = self.state.get("constraints", {})
        if cart["total_paise"] > rules.get("maximum", float("inf")):
            return False
        diet = rules.get("diet", "nonveg")
        excluded = set(rules.get("allergens", []))
        return all(item["diet"] in DIET_ALLOWED[diet] and
                   excluded.isdisjoint(map(normalize_allergen, item["allergens"]))
                   for item in cart["items"])

    async def quote(self):
        preview = await self.call("preview_order")
        cart = preview["preview"]
        await self.cart_event(cart)
        if not self.within_constraints(cart):
            return await self.reply("The cart exceeds your stated budget or includes a dish you've ruled out. Edit the cart before checkout.", "no_match")
        approval = {"receipt": token_urlsafe(18), "id": preview["confirmation_id"], "extra": cart["extra_required"], "stage": 1}
        self.state["approval"] = approval
        self.save()
        lines = ", ".join(f'{item["quantity"]} × {self.records[item["id"]]["name"]} at {money(item["price_paise"])} each' for item in cart["items"])
        await self.emit("approval", {"receipt": approval["receipt"], "stage": 1})
        await self.reply(f"Order preview · {lines}. Fees {money(cart['fees_paise'])}. Total {money(cart['total_paise'])}. Place this simulated order? Reply yes to approve this preview.", "preview")

    async def confirm(self, receipt):
        approval = self.state.get("approval")
        if not approval or receipt != approval["receipt"]:
            return await self.reply("Open a current preview before confirming.", "clarify")
        if approval["stage"] == 1 and approval["extra"]:
            approval.update(stage=2, receipt=token_urlsafe(18))
            if not self.claim_approval(receipt):
                return await self.reply("That approval has already changed. Open a current preview.", "clarify")
            await self.emit("approval", {"receipt": approval["receipt"], "stage": 2})
            return await self.reply("This total exceeds your profile budget or ₹2,000. Do you approve the extra spend? Reply yes again.", "extra_approval")

        self.state.pop("approval")
        if not self.claim_approval(receipt):
            return await self.reply("That approval has already changed. Open a current preview.", "clarify")
        try:
            order = await self.call("place_order", confirmation_id=approval["id"], confirmed=True,
                                    extra_confirmed=approval["stage"] == 2)
        except ToolRejected:
            return await self.reply("This preview expired or the cart changed. Ask for a fresh preview.", "checkout_rejected")
        self.state.pop("constraints", None)
        self.state["order_id"] = order["order_id"]
        self.save()
        await self.emit("order", order)
        await self.cart_event(await self.call("view_cart"))
        await self.reply(f"Simulated order placed. Order {order['order_id']}.", "placed")

    async def edit(self, name, **arguments):
        await self.emit("tool", {"name": name, "arguments": arguments})
        try:
            with self.service_factory() as service:
                cart = getattr(service, name)(self.token, **arguments)
        except ValueError:
            await self.emit("tool_result", {"name": name, "ok": False})
            raise
        await self.emit("tool_result", {"name": name, "ok": True})
        await self.cart_event(cart)

    async def change_cart(self, text, cart, request, rules):
        items = cart["items"]
        swap = re.match(r"^(?:swap|replace)\s+(?:the\s+)?(.+?)\s+(?:for|with)\s+(.+)", text)
        count = re.match(rf"^(?:make (?:it|that)|change (?:it|that) to|set quantity to)\s+({NUMBER})\b", text)
        remove = re.match(r"^remove(?: the)?(?: (.*))?$", text)
        if not (swap or count or remove):
            return False
        target = swap[1] if swap else (remove[1] if remove else None)
        matches = [item for item in items if not target or clean(target) in clean(self.records[item["id"]]["name"])]
        if len(matches) != 1:
            await self.reply("Which dish in your cart would you like to change?" if items else
                             "Which dish would you like to add first?", "clarify")
            return True
        item = matches[0]
        other_total = cart["total_paise"] - item["price_paise"] * item["quantity"]
        remaining = rules.get("maximum", float("inf")) - other_total
        if swap:
            replacement = parse(swap[2], self.profile, self.names)
            filters = {key: value for key, value in request.filters.items()
                       if key not in {"cuisine", "min_rating"}}
            if replacement.less_spicy:
                filters.pop("min_spice", None)
            menu = await self.call("get_menu", restaurant_id=item["restaurant"], **filters)
            candidates = [dish for dish in menu if dish["id"] != item["id"] and replacement.matches(dish)
                          and dish["price_paise"] * item["quantity"] <= remaining
                          and (not replacement.less_spicy
                               or dish["spice_level"] < self.records[item["id"]]["spice_level"])]
            if not candidates:
                await self.reply("I couldn't find a suitable replacement at this restaurant.", "no_match")
                return True
            await self.edit("replace_dish", old_id=item["id"], new_id=candidates[0]["id"])
        else:
            new_count = quantity(count[1]) if count else 0
            if new_count * item["price_paise"] > remaining:
                await self.reply("That quantity would exceed your stated budget.", "no_match")
                return True
            await self.edit("set_quantity", dish_id=item["id"], quantity=new_count)
        changed = await self.call("view_cart")
        if changed["items"]:
            await self.quote()
        else:
            self.state.pop("constraints", None)
            self.save()
            await self.reply("Your cart is empty.", "empty")
        return True

    async def suggest_usual(self, cart):
        with self.service_factory() as service:
            history = service.latest_delivered_items(self.token)
        if not history:
            return await self.reply("I don't have a delivered order to suggest yet. What dish or cuisine would you like?", "clarify")

        restaurant_id = history[0]["restaurant"]
        if cart["items"] and cart["items"][0]["restaurant"] != restaurant_id:
            return await self.reply("Your usual is from another restaurant. Keep your current cart or remove its dishes first?", "clarify")
        try:
            menu = await self.call("get_menu", restaurant_id=restaurant_id)
        except ToolRejected:
            menu = []
        menu_by_id = {item["id"]: item for item in menu}
        for previous in history:
            item = menu_by_id.get(previous["id"])
            if item is None:
                continue
            count = previous["quantity"]
            cost = count * item["price_paise"]
            projected = cart | {"items": [*cart["items"], item], "total_paise": cart["total_paise"] + cost}
            if self.within_constraints(projected):
                self.state["choices"] = [{"item": item, "count": count}]
                self.save()
                restaurant = self.restaurants[restaurant_id]["name"]
                return await self.reply(
                    f"From your last delivered order: {count} × {item['name']} from {restaurant} "
                    f"for {money(cost)}. Say “first one” to add it to your cart.",
                    "suggestions",
                )
        return await self.reply("I couldn't find an eligible dish from your last delivered order. What else would you like?", "no_match")

    async def turn(self, message, receipt, coords):
        text = normalize_hinglish(" ".join(message.casefold().split()).rstrip(".!"))
        if text in {"yes", "yes please", "confirm"}:
            return await self.confirm(receipt)
        if text in {"no", "no thanks"}:
            self.state.pop("approval", None)
            self.save()
            return await self.reply("Okay, the cart is still available.")
        self.state.pop("approval", None)
        self.save()

        if re.match(r"^(?:track|cancel)\b", text):
            order_id = next(iter(re.findall(r"\b[a-f0-9]{32}\b", text)), self.state.get("order_id"))
            if not order_id:
                return await self.reply("Which order ID should I use?", "clarify")
            operation = "cancel_order" if text.startswith("cancel") else "track_order"
            result = await self.call(operation, order_id=order_id)
            return await self.reply(f"Order {order_id} · {result['status']}.")

        cart = await self.call("view_cart")
        await self.cart_event(cart)
        selection = re.fullmatch(r"(?:add |choose |option )?(?:the )?(first|second|third)(?: one)?", text)
        choices = self.state.pop("choices", [])
        self.save()
        if selection:
            index = ("first", "second", "third").index(selection[1])
            if index >= len(choices):
                return await self.reply("Which dish or cuisine would you like me to look up?", "clarify")
            chosen = choices[index]
            projected = cart | {
                "items": [*cart["items"], chosen["item"]],
                "total_paise": cart["total_paise"] + chosen["item"]["price_paise"] * chosen["count"],
            }
            if not self.within_constraints(projected):
                return await self.reply("That option no longer fits the cart's constraints.", "no_match")
            await self.call("add_to_cart", dish_id=chosen["item"]["id"], quantity=chosen["count"])
            return await self.quote()
        if not cart["items"]:
            self.state.pop("constraints", None)
        if text in {"cart", "show cart", "view cart"}:
            return await self.reply(f"Cart total {money(cart['total_paise'])}.")
        if re.fullmatch(r"(?:(?:show|suggest|order) )?(?:my|the) usual", text):
            return await self.suggest_usual(cart)
        if text in {"checkout", "preview", "preview order", "place order"}:
            if not cart["items"]:
                return await self.reply("What would you like to add first?", "clarify")
            return await self.quote()

        request = parse(text, self.profile, self.names, coords)
        has_target = request.identified()
        rules = self.apply_constraints(request)
        self.save()
        if await self.change_cart(text, cart, request, rules):
            return
        if not has_target or re.search(r"\bor\b", text):
            return await self.reply("What dish or cuisine would you like?", "clarify")
        if request.filters.get("max_eta") is not None and "lat" not in request.filters:
            return await self.reply("Where should I estimate delivery to?", "clarify")
        if request.count < 1:
            return await self.reply("How many portions would you like?", "clarify")

        filters = request.filters.copy()
        remaining = rules.get("maximum")
        if remaining is not None:
            remaining -= cart["total_paise"]
            if remaining < 0:
                return await self.reply("Your cart is already over the stated budget.", "no_match")
            filters["max_price_paise"] = remaining // request.count
        if request.restaurant:
            filters["query"] = request.restaurant
        elif request.dish:
            filters["query"] = request.dish
        found = await self.call("search_restaurants", **filters, limit=100)
        candidates = [(restaurant, dish) for restaurant in found for dish in restaurant["matches"]
                      if request.matches(dish) and (not cart["items"] or restaurant["id"] == cart["items"][0]["restaurant"])]
        if not candidates:
            if request.dish and not request.restaurant:
                # Remove only the requested dish name. Keep all dietary, allergen,
                # price, ETA, spice and restaurant constraints on the alternatives.
                alternatives = await self.call("search_restaurants", **(filters | {"query": None}), limit=100)
                requested_terms = tokens(request.dish)
                request.dish = ""
                choices = [(shop, dish) for shop in alternatives for dish in shop["matches"]
                           if request.matches(dish) and (not cart["items"] or shop["id"] == cart["items"][0]["restaurant"])]
                choices.sort(key=lambda pair: (-len(tokens(pair[1]["name"]) & requested_terms),
                                               pair[1]["price_paise"], -pair[1]["rating"], pair[1]["id"]))
                if choices:
                    self.state["choices"] = [{"item": dish, "count": request.count} for _, dish in choices[:3]]
                    self.save()
                    options = "; ".join(f"{number}. {dish['name']} at {shop['name']} ({money(dish['price_paise'] * request.count)})"
                                        for number, (shop, dish) in enumerate(choices[:3], 1))
                    return await self.reply(
                        f"I couldn't find the requested dish with your constraints. Eligible alternatives: {options}. "
                        "Say “first one” to choose, or tell me what else you'd like.", "no_match",
                    )
            return await self.reply("I couldn't find a match for those constraints. What other dish or restaurant would you like to try?", "no_match")
        # For explicit dish requests, use the cheapest matching menu option.
        candidates.sort(key=lambda pair: (pair[1]["price_paise"], -pair[1]["rating"], pair[1]["id"]))
        restaurant, dish = candidates[0]
        if request.browse:
            choices = candidates[:3]
            self.state["choices"] = [{"item": dish, "count": request.count} for _, dish in choices]
            self.save()
            options = "\n".join(
                f"{index}. {option['name']} at {shop['name']} · {money(option['price_paise'])}"
                for index, (shop, option) in enumerate(choices, 1)
            )
            reasons = ["your saved diet and allergen preferences"]
            if request.less_spicy:
                reasons.append("a spice level of 2 or less")
            if remaining is not None:
                reasons.append("your remaining budget")
            if filters.get("max_eta") is not None:
                reasons.append(f"an estimated delivery time of {filters['max_eta']} minutes or less")
            why = ", ".join(reasons)
            return await self.reply(
                f"{options}\nThese fit {why}. Options are sorted by price."
                "\nWhich would you like to add? You can say “first one”.",
                "suggestions",
            )
        updated = await self.call("add_to_cart", dish_id=dish["id"], quantity=request.count)
        await self.cart_event(updated)
        eta = f" Estimated delivery is {dish['eta_minutes']} minutes from the reference location." if dish["eta_minutes"] is not None else ""
        await self.emit("selection", {
            "dish_id": dish["id"], "restaurant_id": restaurant["id"], "eta_minutes": dish["eta_minutes"],
        })
        await self.emit("text", {"text": f"Added {request.count} × {dish['name']} from {restaurant['name']}.{eta}"})
        await self.quote()
