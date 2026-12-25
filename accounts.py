"""Local account primitive for the synthetic prototype, not production auth."""
import hashlib
import hmac
import json
import secrets
import time

from domain import DIET_ALLOWED

SESSION_SECONDS = 86400

def init_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, email TEXT UNIQUE, salt BLOB, password_hash BLOB, profile TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL, FOREIGN KEY(owner) REFERENCES users(id))")
    
def clean_profile(diet, allergens, city, budget_paise, address=""):
    if not isinstance(diet, str) or diet not in DIET_ALLOWED: raise ValueError("unknown diet")
    if not isinstance(allergens, list) or any(not isinstance(a, str) or not a.strip() or len(a) > 64 for a in allergens): raise ValueError("invalid allergens")
    if not isinstance(city, str) or not city.strip() or len(city) > 100: raise ValueError("invalid city")
    if not isinstance(address, str) or len(address) > 500: raise ValueError("invalid address")
    if type(budget_paise) is not int or budget_paise < 0: raise ValueError("invalid budget")
    return {"diet": diet, "allergens": sorted({a.strip().casefold() for a in allergens}), "city": city.strip(), "address": address.strip(), "budget_paise": budget_paise}

def _hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 600000)

def _token_hash(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()

def issue_token(db, owner):
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (_token_hash(token), owner, time.time() + SESSION_SECONDS))
    return token

def resolve_token(db, token):
    if not isinstance(token, str) or not token.isascii() or len(token) > 256: return None
    row = db.execute("SELECT users.id, users.profile FROM sessions JOIN users ON users.id = sessions.owner WHERE sessions.token_hash = ? AND sessions.expires > ?", (_token_hash(token), time.time())).fetchone()
    if row is None: return None
    return row[0], json.loads(row[1])

def register(db, email, password, diet, allergens, city, budget_paise, address=""):
    profile = clean_profile(diet, allergens, city, budget_paise, address)
    if not isinstance(email, str) or "@" not in email or len(email) > 254: raise ValueError("invalid email")
    if not isinstance(password, str) or len(password) < 12 or len(password) > 256: raise ValueError("invalid password")
    owner = secrets.token_hex(16)
    salt = secrets.token_bytes(16)
    db.execute("INSERT INTO users VALUES (?, ?, ?, ?, ?)", (owner, email.strip().casefold(), salt, _hash_password(password, salt), json.dumps(profile)))
    return issue_token(db, owner)

def create_eval_user(db, diet, allergens, city, budget_paise, address=""):
    profile = clean_profile(diet, allergens, city, budget_paise, address)
    owner = secrets.token_hex(16)
    db.execute("INSERT INTO users VALUES (?, NULL, NULL, NULL, ?)", (owner, json.dumps(profile)))
    return issue_token(db, owner)

def login(db, email, password):
    if not isinstance(email, str) or not isinstance(password, str) or len(password) > 256: return None
    row = db.execute("SELECT id, salt, password_hash FROM users WHERE email = ?", (email.strip().casefold(),)).fetchone()
    if row is None or not hmac.compare_digest(_hash_password(password, row[1]), row[2]): return None
    return issue_token(db, row[0])

def revoke(db, token):
    if isinstance(token, str) and token.isascii() and len(token) <= 256: db.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
