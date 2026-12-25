"""Server-sent events for chat turns and order-status updates."""
import asyncio
import json
from typing import Annotated

import httpx
from fastapi import Depends, Request
from fastapi.responses import FileResponse, StreamingResponse
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import Field

from api_models import Identifier, Input, Latitude, Longitude
from genie import Genie, ToolRejected


class ChatInput(Input):
    message: Annotated[str, Field(min_length=1, max_length=800)]
    receipt: Identifier | None = None
    coordinates: tuple[Latitude, Longitude] | None = None


def event(kind, data):
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def stream(iterator):
    return StreamingResponse(iterator, media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no",
    })


def attach_genie(app, backend, authenticate, assets):
    # Bounded lock striping serializes turns for a given owner on this worker.
    locks = [asyncio.Lock() for _ in range(64)]
    Auth = Annotated[str, Depends(authenticate)]

    @app.get("/", include_in_schema=False)
    async def home():
        return FileResponse(assets / "index.html", headers={
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            "X-Content-Type-Options": "nosniff",
        })

    @app.get("/genie.js", include_in_schema=False)
    async def javascript():
        return FileResponse(assets / "genie.js", media_type="text/javascript")

    @app.get("/genie.css", include_in_schema=False)
    async def stylesheet():
        return FileResponse(assets / "genie.css", media_type="text/css")

    @app.post("/api/genie/chat")
    async def chat(data: ChatInput, token: Auth, request: Request):
        with backend.session() as service:
            owner, _, _ = service.identity(token)

        async def events():
            queue = asyncio.Queue()

            async def emit(kind, payload):
                await queue.put((kind, payload))

            async def run():
                try:
                    async with locks[hash(owner) % len(locks)]:
                        # Use the same public MCP transport in-process. No loopback
                        # HTTP port, DNS, or second server is needed in deployment.
                        transport = httpx.ASGITransport(app=request.app)
                        async with httpx.AsyncClient(transport=transport, headers={
                            "Authorization": f"Bearer {token}",
                        }) as http:
                            async with streamable_http_client("http://localhost/mcp", http_client=http) as (reader, writer, _):
                                async with ClientSession(reader, writer) as session:
                                    await session.initialize()
                                    genie = Genie(backend.session, token, session, emit)
                                    try:
                                        await genie.turn(data.message, data.receipt, data.coordinates)
                                    except (ToolRejected, ValueError) as error:
                                        await genie.reply(str(error), "rejected")
                finally:
                    await queue.put(None)

            task = asyncio.create_task(run())
            try:
                while (entry := await queue.get()) is not None:
                    yield event(*entry)
                await task
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

        return stream(events())

    @app.get("/api/genie/orders/{order_id}/events")
    async def order_events(order_id: str, token: Auth):
        with backend.session() as service:
            service.track_order(token, order_id)

        async def changes():
            previous = None
            deadline = asyncio.get_running_loop().time() + 25
            while asyncio.get_running_loop().time() < deadline:
                try:
                    with backend.session() as service:
                        status = service.track_order(token, order_id)["status"]
                except PermissionError:
                    yield event("expired", {})
                    return
                if status != previous:
                    yield event("order_status", {"order_id": order_id, "status": status})
                    previous = status
                if status in {"DELIVERED", "CANCELLED"}:
                    return
                await asyncio.sleep(2)
            yield event("reconnect", {})

        return stream(changes())
