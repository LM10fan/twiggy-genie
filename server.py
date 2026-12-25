"""Run with uvicorn server:create_app --factory."""
import os
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

import accounts
import commerce
import genie
from genie_routes import attach_genie
from party import init_schema as init_party_schema
from party_routes import attach_party
from api_models import (
    Cancellation, CartAdd, CartEdit, CartSummary, Checkout, Credentials,
    DishResult, MenuFilters, Placement, Preview, ProfileData, ProfileInput,
    RestaurantResult, SearchFilters, Signup, Snapshot, Token, Tracking,
)
from dataset import load_catalog
from mcp_tools import build_mcp
from service import Service
from storage import open_database, remote_settings

ROOT = Path(__file__).resolve().parent
AUTH_HEADERS = {"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"}
bearer = HTTPBearer(auto_error=False)

def unauthorized():
    return HTTPException(401, "invalid or expired bearer token", headers=AUTH_HEADERS)

def bearer_token(header):
    scheme, _, token = header.partition(" ")
    return token if scheme.casefold() == "bearer" else ""

class Backend:
    def __init__(self, database, remote_url=None, auth_token=None):
        self.database = database
        self.remote_url = remote_url
        self.auth_token = auth_token
        self.catalog = load_catalog(ROOT / "twiggy_genie_v1")

    @contextmanager
    def session(self):
        with open_database(self.database, self.remote_url, self.auth_token) as db:
            yield Service(db, *self.catalog)

def env_list(name):
    return [value.strip() for value in os.environ.get(name, "").split(",") if value.strip()]

def create_app(database=None, *, backend=None):
    if backend is None:
        remote_url, auth_token = remote_settings() if database is None else (None, None)
        path = database or os.environ.get("TWIGGY_DATABASE", ROOT / "twiggy.sqlite3")
        backend = Backend(path, remote_url, auth_token)
    allowed_origins = env_list("TWIGGY_MCP_ORIGINS")
    local_hosts = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "[::1]", "[::1]:*"]
    vercel_hosts = []
    if os.environ.get("VERCEL") == "1":
        vercel_hosts = [os.environ[key] for key in ("VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL")
                        if os.environ.get(key)]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=local_hosts + vercel_hosts + env_list("TWIGGY_MCP_HOSTS"),
        allowed_origins=allowed_origins,
    )
    mcp = build_mcp(backend, security)
    transport = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app):
        with backend.session() as service:
            accounts.init_schema(service.db)
            commerce.init_schema(service.db)
            genie.init_schema(service.db)
            init_party_schema(service.db)
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Twiggy Genie", lifespan=lifespan)

    @app.middleware("http")
    async def prevent_private_caching(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/") or request.url.path == "/mcp":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ValueError)
    async def invalid_operation(request, error):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.exception_handler(PermissionError)
    async def invalid_identity(request, error):
        return JSONResponse({"detail": "invalid or expired bearer token"}, 401, AUTH_HEADERS)

    def authenticate(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if credentials is None:
            raise unauthorized()
        with backend.session() as service:
            service.identity(credentials.credentials)
        return credentials.credentials

    Auth = Annotated[str, Depends(authenticate)]

    @app.get("/healthz", include_in_schema=False)
    def health():
        with backend.session() as service:
            service.db.execute("SELECT 1 FROM users LIMIT 1")
        return {"status": "ok"}

    @app.post("/api/eval/token", response_model=Token)
    def eval_token(profile: ProfileInput):
        with backend.session() as service:
            return Token(token=accounts.create_eval_user(service.db, **profile.account_fields()))

    @app.post("/api/auth/signup", response_model=Token, status_code=201)
    def signup(data: Signup):
        profile = ProfileInput.model_validate(data.model_dump(exclude={"email", "password"}))
        try:
            with backend.session() as service:
                token = accounts.register(service.db, data.email, data.password, **profile.account_fields())
        except sqlite3.IntegrityError as error:
            raise HTTPException(409, "account already exists") from error
        return Token(token=token)

    @app.post("/api/auth/login", response_model=Token)
    def login(data: Credentials):
        with backend.session() as service:
            token = accounts.login(service.db, data.email, data.password)
        if token is None:
            raise unauthorized()
        return Token(token=token)

    @app.get("/api/profile", response_model=ProfileData)
    def profile(token: Auth):
        with backend.session() as service:
            return service.identity(token)[1]

    @app.get("/api/restaurants", response_model=list[RestaurantResult])
    def restaurants(token: Auth, filters: Annotated[SearchFilters, Query()]):
        with backend.session() as service:
            return service.search_restaurants(token, **filters.model_dump())

    @app.get("/api/restaurants/{restaurant_id}/menu", response_model=list[DishResult])
    def menu(restaurant_id: str, token: Auth, filters: Annotated[MenuFilters, Query()]):
        with backend.session() as service:
            return service.get_menu(token, restaurant_id, **filters.model_dump())

    @app.get("/api/cart", response_model=Snapshot | CartSummary)
    def cart(token: Auth):
        with backend.session() as service:
            return service.view_cart(token)

    @app.post("/api/cart/items", response_model=Snapshot)
    def add(data: CartAdd, token: Auth):
        with backend.session() as service:
            return service.add_to_cart(token, data.dish_id, data.quantity)

    @app.patch("/api/cart/items/{dish_id}", response_model=Snapshot | CartSummary)
    def edit(dish_id: str, data: CartEdit, token: Auth):
        with backend.session() as service:
            return service.set_quantity(token, dish_id, data.quantity)

    @app.post("/api/orders/preview", response_model=Preview)
    def preview(token: Auth):
        with backend.session() as service:
            return service.preview_order(token)

    @app.post("/api/orders", response_model=Placement, status_code=201)
    def place(data: Checkout, token: Auth):
        with backend.session() as service:
            return service.place_order(token, **data.model_dump())

    @app.get("/api/orders/{order_id}", response_model=Tracking)
    def track(order_id: str, token: Auth):
        with backend.session() as service:
            return service.track_order(token, order_id)

    @app.post("/api/orders/{order_id}/cancel", response_model=Cancellation)
    def cancel(order_id: str, token: Auth):
        with backend.session() as service:
            return service.cancel_order(token, order_id)

    async def authenticated_mcp(scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/mcp":
            await transport(scope, receive, send)
            return

        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if origin is not None and origin not in allowed_origins:
            await JSONResponse({"detail": "origin not allowed"}, 403)(scope, receive, send)
            return

        # Check identity on initialization, discovery, and every tool request.
        def verify():
            with backend.session() as service:
                service.identity(bearer_token(headers.get("authorization", "")))

        try:
            await run_in_threadpool(verify)
        except PermissionError:
            await JSONResponse({"detail": "invalid or expired bearer token"}, 401, AUTH_HEADERS)(
                scope, receive, send
            )
            return
        await transport(scope, receive, send)

    # The SDK already routes /mcp. Mount at the root after the explicit REST routes.
    attach_genie(app, backend, authenticate, ROOT / "web")
    attach_party(app, backend, authenticate, ROOT / "web")
    app.mount("/", authenticated_mcp)
    return app
