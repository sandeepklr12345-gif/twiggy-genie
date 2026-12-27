"""Typed Streamable HTTP tools backed by the same authenticated commerce handlers."""
from contextlib import asynccontextmanager
import json
from typing import Literal

from fastapi import HTTPException
from mcp import types
from mcp.server import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from twiggy.observability import span, failures
from twiggy.catalog import Dish, Model, Point
from twiggy.commerce import Approval, Edit, PreviewInput, Search, Tracking


class Empty(Model):
    pass


class Menu(Search):
    restaurant: str


class Item(Dish):
    eta: int


class Venue(Model):
    id: str
    name: str
    rating: float
    menu: list[Item]


class Results(Model):
    restaurants: list[Venue]
    next_cursor: str | None = Field(None, description="Repeat the same query with this cursor until omitted")


class Line(Model):
    id: str
    name: str
    price: int
    quantity: int


class Cart(Model):
    items: list[Line]
    total: int
    restaurant: str | None = None
    prep: int | None = None


class Quote(Cart):
    restaurant: str
    prep: int
    destination: Point
    eta: int


class Preview(Model):
    confirmation_id: str
    expires: int
    summary: Quote
    needs_second_confirmation: bool
    challenge: bool = False


class Order(Quote):
    order_id: str
    status: Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY",
                    "DELIVERED", "CANCELLED"]
    placed: int
    cancelled: bool


class Checkout(Model):
    result: Order | Preview = Field(description="Order or second approval challenge")


TOOLS = {
    "search_restaurants": (Search, Results, "Find open venues matching profile and filters. "
                            "Use destination lat/lon for ETA in minutes. Prices are INR."),
    "get_menu": (Menu, Results, "Get eligible items for restaurant ID and destination lat/lon."),
    "add_to_cart": (Edit, Cart, "Set absolute quantity for dish ID. Zero removes it. "
                   "Changes invalidate prior approval."),
    "view_cart": (Empty, Cart, "Read the authenticated user's current cart and total in INR."),
    "preview_order": (PreviewInput, Preview, "Use delivery lat/lon and optional stricter limits. Show the quote and ask for "
                      "explicit consent before placing. Expires is Unix time in seconds."),
    "place_order": (Approval, Checkout, "Use an approved preview ID once. If result.challenge "
                    "is true, ask again and use the NEW ID with confirm_high_value=true."),
    "track_order": (Tracking, Order, "Read the status of your order by order_id."),
    "cancel_order": (Tracking, Order, "Cancel your order before preparation begins."),
}


class Transport:
    def __init__(self, manager):
        self.manager = manager

    async def __call__(self, scope, receive, send):
        await self.manager.handle_request(scope, receive, send)


def attach(app, handlers, permissions):
    server = Server("twiggy-genie")
    if handlers.keys() != TOOLS.keys():
        raise RuntimeError("Commerce and MCP tools disagree")
    tools = [types.Tool(name=name, description=description,
                        inputSchema=source.model_json_schema(), outputSchema=target.model_json_schema())
             for name, (source, target, description) in TOOLS.items()]

    @server.list_tools()
    async def list_tools():
        return tools

    @server.list_resources()
    async def list_resources():
        return [types.Resource(
            name="profile",
            title="Authenticated User Profile",
            uri="twiggy://me/profile",
            description="Dietary, allergen, city, and budget limits for the authenticated user.",
            mimeType="application/json",
        )]

    @server.read_resource()
    async def read_resource(uri):
        if str(uri) != "twiggy://me/profile":
            raise ValueError("Unknown resource")
        user = server.request_context.request.state.user
        payload = dict(id=user.id, profile={key: user.profile[key]
                                           for key in ("diet", "allergens", "city", "budget")})
        return [ReadResourceContents(content=json.dumps(payload), mime_type="application/json")]

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        if name not in TOOLS:
            raise ValueError("Unknown tool")
        source, target, _ = TOOLS[name]
        try:
            params = source.model_validate(arguments)
        except ValidationError as exc:
            issues = "; ".join(
                f"{'.'.join(str(p) for p in err['loc']) or 'input'}: {err['msg']}"
                for err in exc.errors()[:3]
            )
            raise ValueError(f"Invalid arguments ({issues}).") from None
        request = server.request_context.request
        try:
            args = () if source is Empty else (params,)
            with span("commerce." + name):
                value = await run_in_threadpool(handlers[name], request, *args)
            if target is Checkout:
                value = {"result": value}
            return target.model_validate(value).model_dump(mode="json", exclude_unset=True)
        except HTTPException as exc:
            raise ValueError(exc.detail) from None
        except Exception:
            failures.labels("commerce").inc()
            # SDK reports exception messages to clients. Never pass through DB errors.
            raise RuntimeError("Commerce unavailable. Check cart or order before retrying.") from None

    manager = StreamableHTTPSessionManager(app=server, stateless=True, json_response=True)
    previous = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with previous(application), manager.run():
            yield

    app.router.lifespan_context = lifespan
    for method in ("GET", "POST", "DELETE"):
        permissions[method, "/mcp"] = {"customer", "evaluator"}
    app.router.routes.append(Route("/mcp", Transport(manager), methods=["GET", "POST", "DELETE"]))
