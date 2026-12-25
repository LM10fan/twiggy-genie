"""Synthetic commerce primitive. Callers must authenticate owner and obtain consent."""
import json
import secrets
import time
from contextlib import contextmanager

import confirmation
from domain import CartLine, Profile, check_cart

DELIVERED_AFTER_SECONDS = 120

def init_schema(db):
    confirmation.init_schema(db)
    db.execute("CREATE TABLE IF NOT EXISTS carts (owner TEXT NOT NULL, dish_id TEXT NOT NULL, quantity INTEGER NOT NULL, PRIMARY KEY(owner, dish_id))")
    db.execute("CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, owner TEXT NOT NULL, snapshot TEXT NOT NULL, created REAL NOT NULL, cancelled INTEGER NOT NULL DEFAULT 0)")

@contextmanager
def atomic(db):
    if db.in_transaction: raise RuntimeError("commit the previous transaction first")
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise

def _entries(db, owner):
    return dict(db.execute("SELECT dish_id, quantity FROM carts WHERE owner = ? ORDER BY dish_id", (owner,)).fetchall())

def _snapshot(db, owner, restaurants, dishes, entries):
    row = db.execute("SELECT profile FROM users WHERE id = ?", (owner,)).fetchone()
    if row is None: raise ValueError("unknown owner")
    p = json.loads(row[0])
    profile = Profile(owner, p["diet"], frozenset(p["allergens"]), p["budget_paise"])
    if not entries: raise ValueError("empty cart")
    if any(did not in dishes for did in entries): raise ValueError("unknown dish")
    lines = tuple(CartLine(dishes[did], entries[did]) for did in sorted(entries))
    rid = lines[0].dish.restaurant_id
    if rid not in restaurants: raise ValueError("unknown restaurant")
    total, extra = check_cart(profile, owner, restaurants[rid]["is_open"], lines, 0)
    items = [{"id": line.dish.dish_id, "restaurant": line.dish.restaurant_id, "diet": line.dish.diet, "allergens": sorted(line.dish.allergens), "price_paise": line.dish.price_paise, "available": line.dish.available, "quantity": line.quantity} for line in lines]
    return {"owner": owner, "profile": p, "restaurant": rid, "open": restaurants[rid]["is_open"], "items": items, "fees_paise": 0, "total_paise": total, "extra_required": extra, "simulated": True}

def add_to_cart(db, owner, dish_id, quantity, restaurants, dishes):
    if type(quantity) is not int or quantity < 1: raise ValueError("invalid quantity")
    with atomic(db):
        entries = _entries(db, owner)
        entries[dish_id] = entries.get(dish_id, 0) + quantity
        snapshot = _snapshot(db, owner, restaurants, dishes, entries)
        db.execute("INSERT INTO carts VALUES (?, ?, ?) ON CONFLICT(owner, dish_id) DO UPDATE SET quantity = excluded.quantity", (owner, dish_id, entries[dish_id]))
        db.execute("DELETE FROM previews WHERE owner = ?", (owner,))
        return snapshot

def preview_order(db, owner, restaurants, dishes):
    with atomic(db):
        snapshot = _snapshot(db, owner, restaurants, dishes, _entries(db, owner))
        token = confirmation.issue(db, owner, confirmation.snapshot_digest(snapshot), snapshot["extra_required"])
        return snapshot, token

def place_order(db, owner, token, restaurants, dishes, accepted, extra_confirmed=False):
    if accepted is not True: raise ValueError("explicit preview acceptance required")
    with atomic(db):
        snapshot = _snapshot(db, owner, restaurants, dishes, _entries(db, owner))
        digest = confirmation.snapshot_digest(snapshot)
        if not confirmation.consume(db, owner, token, digest, extra_confirmed): raise ValueError("invalid, expired or unconfirmed preview")
        order_id = secrets.token_hex(16)
        db.execute("INSERT INTO orders VALUES (?, ?, ?, ?, 0)", (order_id, owner, json.dumps(snapshot), time.time()))
        db.execute("DELETE FROM carts WHERE owner = ?", (owner,))
        return order_id

def status_at(created, cancelled, now=None):
    if cancelled: return "CANCELLED"
    age = max(0, (time.time() if now is None else now) - created)
    if age < 30: return "PLACED"
    if age < 60: return "ACCEPTED"
    if age < 90: return "PREPARING"
    if age < DELIVERED_AFTER_SECONDS: return "OUT_FOR_DELIVERY"
    return "DELIVERED"

def latest_delivered_items(db, owner):
    row = db.execute(
        "SELECT snapshot FROM orders WHERE owner = ? AND cancelled = 0 AND created <= ? "
        "ORDER BY created DESC, id DESC LIMIT 1",
        (owner, time.time() - DELIVERED_AFTER_SECONDS),
    ).fetchone()
    return json.loads(row[0])["items"] if row else []


def track_order(db, owner, order_id):
    row = db.execute("SELECT snapshot, created, cancelled FROM orders WHERE owner = ? AND id = ?", (owner, order_id)).fetchone()
    if row is None: raise ValueError("order not found")
    return {"id": order_id, "status": status_at(row[1], row[2]), "snapshot": json.loads(row[0]), "simulated": True}

def cancel_order(db, owner, order_id):
    with atomic(db):
        row = db.execute("SELECT created, cancelled FROM orders WHERE owner = ? AND id = ?", (owner, order_id)).fetchone()
        if row is None: raise ValueError("order not found")
        status = status_at(row[0], row[1])
        if status == "CANCELLED": return status
        if status not in ("PLACED", "ACCEPTED"): raise ValueError("too late to cancel")
        db.execute("UPDATE orders SET cancelled = 1 WHERE owner = ? AND id = ?", (owner, order_id))
        return "CANCELLED"

def view_cart(db, owner, restaurants, dishes):
    if db.execute("SELECT 1 FROM users WHERE id = ?", (owner,)).fetchone() is None: raise ValueError("unknown owner")
    entries = _entries(db, owner)
    if not entries: return {"items": [], "total_paise": 0, "simulated": True}
    return _snapshot(db, owner, restaurants, dishes, entries)

def set_quantity(db, owner, dish_id, quantity, restaurants, dishes):
    if type(quantity) is not int or quantity < 0: raise ValueError("invalid quantity")
    with atomic(db):
        entries = _entries(db, owner)
        if dish_id not in entries: raise ValueError("dish not in cart")
        if quantity: entries[dish_id] = quantity
        else: entries.pop(dish_id)
        snapshot = _snapshot(db, owner, restaurants, dishes, entries) if entries else {"items": [], "total_paise": 0, "simulated": True}
        if quantity: db.execute("UPDATE carts SET quantity = ? WHERE owner = ? AND dish_id = ?", (quantity, owner, dish_id))
        else: db.execute("DELETE FROM carts WHERE owner = ? AND dish_id = ?", (owner, dish_id))
        db.execute("DELETE FROM previews WHERE owner = ?", (owner,))
        return snapshot

def replace_dish(db, owner, old_id, new_id, restaurants, dishes):
    """Swap a cart line in one transaction and retain its quantity."""
    with atomic(db):
        entries = _entries(db, owner)
        if old_id not in entries:
            raise ValueError("dish not in cart")
        if old_id == new_id or dishes[old_id].restaurant_id != dishes[new_id].restaurant_id:
            raise ValueError("replacement must be a different dish from the same restaurant")
        count = entries.pop(old_id)
        entries[new_id] = entries.get(new_id, 0) + count
        snapshot = _snapshot(db, owner, restaurants, dishes, entries)
        db.execute("DELETE FROM carts WHERE owner = ? AND dish_id = ?", (owner, old_id))
        db.execute(
            "INSERT INTO carts VALUES (?, ?, ?) ON CONFLICT(owner, dish_id) DO UPDATE SET quantity = excluded.quantity",
            (owner, new_id, entries[new_id]),
        )
        db.execute("DELETE FROM previews WHERE owner = ?", (owner,))
        return snapshot
