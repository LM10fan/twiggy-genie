"""Preview tokens for a local prototype; callers must own the transaction.

The authenticated owner and a server-built digest of ALL price, cart and profile
inputs must be re-derived under the same transaction used to create an order.
This module alone does not authenticate users or verify their consent.
"""

import hashlib
import json
import secrets
import time

TTL_SECONDS = 300

def snapshot_digest(snapshot):
    """Hash a JSON-compatible server-built snapshot, not a client claim."""
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()

def init_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS previews (
        token_hash TEXT PRIMARY KEY, owner TEXT NOT NULL,
        digest TEXT NOT NULL, expires REAL NOT NULL,
        extra_required INTEGER NOT NULL CHECK (extra_required IN (0, 1))
    )""")

def issue(db, owner, digest, extra_required, now=None):
    """Issue only after server-side validation and an itemized preview."""
    if not isinstance(owner, str) or not owner:
        raise ValueError("owner required")
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValueError("snapshot digest required")
    if type(extra_required) is not bool:
        raise ValueError("extra confirmation flag required")
    now = time.time() if now is None else now
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    db.execute("INSERT INTO previews VALUES (?, ?, ?, ?, ?)",
               (token_hash, owner, digest, now + TTL_SECONDS, int(extra_required)))
    return token

def consume(db, owner, token, digest, extra_confirmed=False, now=None):
    """Consume once; caller must atomically create the order before commit."""
    if not all(isinstance(v, str) and v for v in (owner, token, digest)):
        return False
    try:
        token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    except UnicodeEncodeError:
        return False
    now = time.time() if now is None else now
    result = db.execute("""DELETE FROM previews
        WHERE token_hash = ? AND owner = ? AND digest = ? AND expires > ?
        AND (extra_required = 0 OR ? = 1)""",
        (token_hash, owner, digest, now, int(extra_confirmed is True)))
    return result.rowcount == 1
