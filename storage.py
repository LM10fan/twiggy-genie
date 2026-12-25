"""Select the database transport without changing the service's SQL."""
import os
import sqlite3
from contextlib import closing, contextmanager
from urllib.parse import urlsplit


@contextmanager
def open_database(path, remote_url=None, auth_token=None):
    if remote_url:
        import libsql

        connection = libsql.connect(remote_url, auth_token=auth_token or "")
    else:
        connection = sqlite3.connect(path)

    try:
        with closing(connection) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            yield db
    except ValueError as error:
        # The libSQL DB-API reports SQL constraint errors as ValueError.
        if remote_url and "UNIQUE constraint failed: users.email" in str(error):
            raise sqlite3.IntegrityError(str(error)) from error
        raise


def remote_settings():
    mode = os.environ.get("TWIGGY_STORAGE", "turso" if os.environ.get("VERCEL") == "1" else "sqlite")
    if mode == "sqlite":
        return None, None
    if mode != "turso":
        raise ValueError("TWIGGY_STORAGE must be sqlite or turso")
    url = os.environ.get("TURSO_DATABASE_URL", "")
    token = os.environ.get("TURSO_AUTH_TOKEN", "")
    parsed = urlsplit(url)
    if parsed.scheme not in {"libsql", "https"} or not parsed.hostname or parsed.username or parsed.password or not token:
        raise ValueError("Turso mode requires a secure TURSO_DATABASE_URL and TURSO_AUTH_TOKEN")
    return url, token
