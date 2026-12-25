"""HTTP routes for participant drafts. The public MCP contracts stay separate."""
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import Depends
from fastapi.responses import FileResponse
from pydantic import Field, StrictBool, StrictStr

from api_models import Diet, EditedQuantity, Identifier, Input
from party import Party, clean_person

Mode = Literal["duo", "group"]
Preference = Literal["value", "fast", "mild", "rating"]


class Participant(Input):
    name: Annotated[StrictStr, Field(min_length=1, max_length=40)]
    diet: Diet
    allergens: Annotated[list[StrictStr], Field(max_length=30)]
    budget: Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]


class Configuration(Input):
    participants: Annotated[list[Participant], Field(min_length=2, max_length=8)]


class Line(Input):
    quantity: EditedQuantity


class Approval(Input):
    receipt: Identifier
    confirmed: StrictBool


def attach_party(app, backend, authenticate, assets):
    Auth = Annotated[str, Depends(authenticate)]

    @app.get("/party.js", include_in_schema=False)
    def javascript():
        return FileResponse(assets / "party.js", media_type="text/javascript")

    @app.get("/api/party/{mode}")
    def view(mode: Mode, token: Auth):
        with backend.session() as service:
            party = Party(service, token, mode)
            return party.snapshot(party.load())

    @app.put("/api/party/{mode}/participants")
    def configure(mode: Mode, data: Configuration, token: Auth):
        if mode == "duo" and len(data.participants) != 2:
            raise ValueError("Duo requires exactly two participants")
        if mode == "group" and len(data.participants) < 3:
            raise ValueError("Group requires at least three participants")
        participants = [clean_person(p.name, p.diet, p.allergens, int(p.budget * 100)) for p in data.participants]
        with backend.session() as service:
            return Party(service, token, mode).update_participants(participants)

    @app.get("/api/party/{mode}/participants/{index}/recommendations")
    def recommend(mode: Mode, index: int, token: Auth, preference: Preference = "value"):
        with backend.session() as service:
            return Party(service, token, mode).recommendations(index, preference)

    @app.put("/api/party/{mode}/participants/{index}/items/{dish_id}")
    def item(mode: Mode, index: int, dish_id: str, data: Line, token: Auth):
        with backend.session() as service:
            return Party(service, token, mode).set_line(index, dish_id, data.quantity)

    @app.post("/api/party/{mode}/preview")
    def preview(mode: Mode, token: Auth):
        with backend.session() as service:
            return Party(service, token, mode).preview()

    @app.post("/api/party/{mode}/confirm")
    def checkout(mode: Mode, data: Approval, token: Auth):
        if not data.confirmed:
            raise ValueError("explicit approval is required")
        with backend.session() as service:
            return Party(service, token, mode).confirm(data.receipt)
