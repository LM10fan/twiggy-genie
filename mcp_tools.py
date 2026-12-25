"""Typed tools on the official MCP Streamable HTTP transport."""
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from api_models import (
    Cancellation, CartSummary, Diet, DishResult, Identifier, Latitude, Limit,
    Longitude, Placement, Preview, Price, Quantity, Rating, RestaurantResult,
    Snapshot, Spice, Tracking,
)
from pydantic import StrictBool


def build_mcp(backend, transport_security):
    mcp = FastMCP(
        "Twiggy Genie", streamable_http_path="/mcp", stateless_http=True,
        json_response=True, transport_security=transport_security,
    )

    def invoke(ctx, operation, **arguments):
        # The ASGI gate has already checked the header. Service resolves it
        # again when applying the operation, including checking its expiry.
        request = ctx.request_context.request
        token = request.headers["authorization"].partition(" ")[2]
        try:
            with backend.session() as service:
                return getattr(service, operation)(token, **arguments)
        except (ValueError, PermissionError) as error:
            raise ToolError(str(error)) from error

    @mcp.tool()
    def search_restaurants(
        ctx: Context, cuisine: str | None = None, min_rating: Rating | None = None,
        query: str | None = None, lat: Latitude | None = None, lng: Longitude | None = None,
        max_price_paise: Price | None = None, max_eta: Price | None = None,
        min_spice: Spice | None = None, limit: Limit = 20,
        diet: Diet | None = None, exclude_allergens: list[str] | None = None,
    ) -> list[RestaurantResult]:
        """Find open restaurants in your city with matching dishes. Supply lat and lng for ETA."""
        return invoke(
            ctx, "search_restaurants", cuisine=cuisine, min_rating=min_rating, query=query,
            lat=lat, lng=lng, max_price_paise=max_price_paise, max_eta=max_eta,
            min_spice=min_spice, limit=limit, diet=diet, exclude_allergens=exclude_allergens,
        )

    @mcp.tool()
    def get_menu(
        ctx: Context, restaurant_id: Identifier, lat: Latitude | None = None,
        lng: Longitude | None = None, max_price_paise: Price | None = None,
        max_eta: Price | None = None, min_spice: Spice | None = None,
        diet: Diet | None = None, exclude_allergens: list[str] | None = None,
    ) -> list[DishResult]:
        """List suitable dishes at a restaurant. Prices are paise and ETA is minutes."""
        return invoke(
            ctx, "get_menu", restaurant_id=restaurant_id, lat=lat, lng=lng,
            max_price_paise=max_price_paise, max_eta=max_eta, min_spice=min_spice,
            diet=diet, exclude_allergens=exclude_allergens,
        )

    @mcp.tool()
    def add_to_cart(ctx: Context, dish_id: Identifier, quantity: Quantity = 1) -> Snapshot:
        """Add dishes to your simulated cart after checking your diet and allergens."""
        return invoke(ctx, "add_to_cart", dish_id=dish_id, quantity=quantity)

    @mcp.tool()
    def view_cart(ctx: Context) -> Snapshot | CartSummary:
        """Read your current cart and total."""
        return invoke(ctx, "view_cart")

    @mcp.tool()
    def preview_order(ctx: Context) -> Preview:
        """Show the itemized preview to the user and ask for explicit approval before placing."""
        return invoke(ctx, "preview_order")

    @mcp.tool()
    def place_order(
        ctx: Context, confirmation_id: Identifier, confirmed: StrictBool = False,
        extra_confirmed: StrictBool = False,
    ) -> Placement:
        """Place only after user accepts the current preview. If extra_required, ask again and wait."""
        return invoke(
            ctx, "place_order", confirmation_id=confirmation_id,
            confirmed=confirmed, extra_confirmed=extra_confirmed,
        )

    @mcp.tool()
    def track_order(ctx: Context, order_id: Identifier) -> Tracking:
        """Read the simulated status of your order."""
        return invoke(ctx, "track_order", order_id=order_id)

    @mcp.tool()
    def cancel_order(ctx: Context, order_id: Identifier) -> Cancellation:
        """Cancel your simulated order before preparation starts."""
        return invoke(ctx, "cancel_order", order_id=order_id)

    return mcp
