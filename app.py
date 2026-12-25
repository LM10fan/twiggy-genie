"""ASGI entrypoint for Vercel's Python runtime."""
from server import create_app

app = create_app()
