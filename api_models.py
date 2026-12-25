"""Shared HTTP and MCP schemas. Budgets arrive in rupees, totals use paise."""
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Status = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
Identifier = Annotated[StrictStr, Field(min_length=1, max_length=256)]
Quantity = Annotated[StrictInt, Field(ge=1, le=10000)]
EditedQuantity = Annotated[StrictInt, Field(ge=0, le=10000)]
Price = Annotated[int, Field(ge=0)]
Spice = Annotated[int, Field(ge=0, le=5)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]
Rating = Annotated[float, Field(ge=0, le=5)]
Limit = Annotated[int, Field(ge=1, le=100)]

class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

class ProfileInput(Input):
    diet: Diet
    allergens: list[StrictStr]
    city: StrictStr
    budget: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
    address: StrictStr = ""

    def account_fields(self):
        return self.model_dump(exclude={"budget"}) | {"budget_paise": int(self.budget * 100)}

class Credentials(Input):
    email: StrictStr
    password: StrictStr

class Signup(ProfileInput, Credentials):
    pass

class Token(BaseModel):
    token: str

class ProfileData(BaseModel):
    diet: Diet
    allergens: list[str]
    city: str
    address: str
    budget_paise: int

class MenuFilters(Input):
    lat: Latitude | None = None
    lng: Longitude | None = None
    max_price_paise: Price | None = None
    max_eta: Price | None = None
    min_spice: Spice | None = None
    diet: Diet | None = None
    exclude_allergens: list[StrictStr] | None = None

class SearchFilters(MenuFilters):
    cuisine: str | None = None
    min_rating: Rating | None = None
    query: str | None = None
    limit: Limit = 20

class DishResult(BaseModel):
    id: str
    name: str
    diet: Diet
    allergens: list[str]
    price_paise: int
    spice_level: int
    prep_minutes: int
    eta_minutes: int | None
    rating: float

class RestaurantResult(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    matches: list[DishResult]

class CartEdit(Input):
    quantity: EditedQuantity

class CartAdd(Input):
    dish_id: Identifier
    quantity: Quantity = 1

class Checkout(Input):
    confirmation_id: Identifier
    confirmed: StrictBool = False
    extra_confirmed: StrictBool = False

class CartItem(BaseModel):
    id: str
    restaurant: str
    diet: Diet
    allergens: list[str]
    price_paise: int
    available: bool
    quantity: int

class CartSummary(BaseModel):
    items: list[CartItem]
    total_paise: int
    simulated: Literal[True]

class Snapshot(CartSummary):
    owner: str
    profile: ProfileData
    restaurant: str
    open: bool
    fees_paise: int
    extra_required: bool

class Preview(BaseModel):
    preview: Snapshot
    confirmation_id: str
    simulated: Literal[True]

class Placement(BaseModel):
    order_id: str
    status: Literal["PLACED"]
    simulated: Literal[True]

class Tracking(BaseModel):
    id: str
    status: Status
    snapshot: Snapshot
    simulated: Literal[True]

class Cancellation(BaseModel):
    status: Literal["CANCELLED"]
    simulated: Literal[True]
