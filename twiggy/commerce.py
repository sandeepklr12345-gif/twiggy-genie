"""Commerce operations. All writes serialize on the authenticated user's row."""
import secrets
import time

from fastapi import HTTPException, Request
from pydantic import Field
from sqlalchemy import JSON, Column, ForeignKey, String, Table, select, update

from twiggy.catalog import Dish, Model, Point, Restaurant, dishes, restaurants, schema
from twiggy.search import install_indexes, page, rest_page


class Search(Model):
    destination: Point
    page_size: int = Field(500, ge=1, le=500, description="Eligible dishes per page")
    cursor: str | None = Field(None, max_length=1024)
    cuisine: str | None = None
    veg: bool = False
    max_price: int | None = Field(None, gt=0)
    min_rating: float = Field(0, ge=0, le=5)
    max_eta: int | None = Field(None, gt=0)
    min_spice: int = Field(0, ge=0, le=5)
    restaurant: str | None = None


class Edit(Model):
    replace_dish: str | None = None
    dish: str
    quantity: int = Field(ge=0, le=30)


class CheckoutLimits(Model):
    max_total: int | None = Field(None, gt=0)
    max_eta: int | None = Field(None, gt=0)
    veg: bool = False
    jain: bool = False
    avoid: list[str] = Field(default_factory=list, max_length=50)


class PreviewInput(Point):
    limits: CheckoutLimits | None = None


class Approval(Model):
    confirmation_id: str
    confirm_high_value: bool = False


class Tracking(Model):
    order_id: str


def clock():
    return int(time.time())


def require(condition, reason, status=409):
    if not condition:
        raise HTTPException(status, reason)


def stage(order, now):
    if order["cancelled"]:
        return "CANCELLED"
    elapsed = now - order["placed"]
    if elapsed >= order["eta"] * 60:
        return "DELIVERED"
    if elapsed >= max(30, order["prep"] * 60 - 30):
        return "OUT_FOR_DELIVERY"
    if elapsed >= 20:
        return "PREPARING"
    return "ACCEPTED" if elapsed >= 10 else "PLACED"


def quote(db, user, items, now, destination=None, limits=None):
    if not items:
        return dict(items=[], total=0)
    rows = db.execute(select(restaurants.c.data, dishes.c.data).join(dishes)
                      .where(dishes.c.id.in_(items)).order_by(dishes.c.id)).all()
    require(len(rows) == len(items), "Unknown dish", 404)
    restaurant = Restaurant(**rows[0][0])
    require(restaurant.city.casefold() == user.profile["city"].strip().casefold(), "Wrong city")
    require(restaurant.available(now), "Restaurant closed")
    lines, total, prep = [], 0, 0
    for _, data in rows:
        dish = Dish(**data)
        require(dish.restaurant == restaurant.id, "Choose one restaurant")
        require(dish.allowed(user.profile), "Diet or allergen conflict", 403)
        if limits:
            diet = "jain" if limits.jain else "veg" if limits.veg else "nonveg"
            require(dish.allowed({"diet": diet, "allergens": limits.avoid}),
                    "Cart conflicts with your requested diet or allergens", 403)
        qty = items[dish.id]
        total += qty * dish.price
        prep = max(prep, dish.prep)
        lines.append(dict(id=dish.id, name=dish.name, price=dish.price, quantity=qty))
    require(total <= user.profile["budget"], "Over profile budget")
    if limits and limits.max_total:
        require(total <= limits.max_total, "Cart exceeds your requested budget")
    result = dict(restaurant=restaurant.id, items=lines, total=total, prep=prep)
    if destination:
        result.update(destination=destination.model_dump(), eta=prep + restaurant.travel(destination))
        if limits and limits.max_eta:
            require(result["eta"] <= limits.max_eta, "Cart exceeds your requested delivery time")
    return result


def install(app, engine, users, permissions):
    carts = Table("carts", schema, Column("owner", ForeignKey(users.c.id), primary_key=True),
                  Column("items", JSON, nullable=False), Column("preview", JSON), keep_existing=True)
    orders = Table("orders", schema, Column("id", String, primary_key=True),
                   Column("owner", ForeignKey(users.c.id), index=True, nullable=False),
                   Column("data", JSON, nullable=False), keep_existing=True)
    schema.create_all(engine)
    install_indexes(engine)

    def route(name):
        path = "/api/" + name
        permissions["POST", path] = {"customer", "evaluator"}
        return app.post(path)

    def lock(db, owner):
        db.execute(update(users).where(users.c.id == owner).values(role=users.c.role))
        row = db.execute(select(carts).where(carts.c.owner == owner)).first()
        if not row:
            db.execute(carts.insert().values(owner=owner, items={}))
            return {}, None
        return row.items, row.preview

    def search(request: Request, query: Search):
        with engine.connect() as db:
            return page(db, request.state.user, query, clock())

    def menu(request: Request, query: Search):
        require(query.restaurant, "Specify restaurant", 422)
        return search(request, query)

    @route("search_restaurants")
    def search_http(request: Request, query: Search):
        return rest_page(request, search(request, query))

    @route("get_menu")
    def menu_http(request: Request, query: Search):
        return rest_page(request, menu(request, query))

    @route("add_to_cart")
    def edit(request: Request, change: Edit):
        user = request.state.user
        with engine.begin() as db:
            items, _ = lock(db, user.id)
            if change.replace_dish:
                require(change.replace_dish in items and change.quantity, "Invalid replacement")
                items.pop(change.replace_dish)
            if change.quantity:
                items[change.dish] = change.quantity
            else:
                items.pop(change.dish, None)
            result = quote(db, user, items, clock())
            db.execute(carts.update().where(carts.c.owner == user.id).values(items=items, preview=None))
            return result

    @route("view_cart")
    def view(request: Request):
        user = request.state.user
        with engine.connect() as db:
            items = db.scalar(select(carts.c["items"]).where(carts.c.owner == user.id))
            return quote(db, user, items, clock())

    @route("preview_order")
    def preview(request: Request, destination: PreviewInput):
        user = request.state.user
        with engine.begin() as db:
            items, _ = lock(db, user.id)
            require(items, "Empty cart")
            now = clock()
            point = Point(lat=destination.lat, lon=destination.lon)
            result = quote(db, user, items, now, point, destination.limits)
            pending = dict(confirmation_id=secrets.token_urlsafe(32), expires=now+300,
                           summary=result, needs_second_confirmation=result["total"] > 2000)
            stored = dict(pending, limits=destination.limits.model_dump() if destination.limits else None)
            db.execute(carts.update().where(carts.c.owner == user.id).values(preview=stored))
            return pending

    @route("place_order")
    def place(request: Request, approval: Approval):
        user = request.state.user
        with engine.begin() as db:
            items, pending = lock(db, user.id)
            now = clock()
            require(pending and pending["confirmation_id"] == approval.confirmation_id
                    and pending["expires"] > now, "Preview again")
            old = pending["summary"]
            limits = CheckoutLimits.model_validate(pending["limits"]) if pending.get("limits") else None
            result = quote(db, user, items, now, Point(**old["destination"]), limits)
            require(result == old, "Quote changed")
            if pending["needs_second_confirmation"]:
                if "challenge" not in pending:
                    pending.update(challenge=True, confirmation_id=secrets.token_urlsafe(32))
                    db.execute(carts.update().where(carts.c.owner == user.id).values(preview=pending))
                    return {key: value for key, value in pending.items() if key != "limits"}
                require(approval.confirm_high_value, "Second confirmation required")
            key = secrets.token_hex(16)
            result.update(placed=now, cancelled=False)
            db.execute(orders.insert().values(id=key, owner=user.id, data=result))
            db.execute(carts.update().where(carts.c.owner == user.id).values(items={}, preview=None))
            return dict(order_id=key, status="PLACED", **result)

    def read_order(user, key, cancel):
        with engine.begin() as db:
            if cancel:
                lock(db, user.id)
            owned = (orders.c.id == key) & (orders.c.owner == user.id)
            data = db.scalar(select(orders.c.data).where(owned))
            require(data, "Unknown order", 404)
            now = clock()
            if cancel:
                require(stage(data, now) in ("PLACED", "ACCEPTED"), "Cancellation window closed")
                data["cancelled"] = True
                db.execute(orders.update().where(owned).values(data=data))
            return dict(order_id=key, status=stage(data, now), **data)

    @route("track_order")
    def track(request: Request, order: Tracking):
        return read_order(request.state.user, order.order_id, False)

    @route("cancel_order")
    def cancel(request: Request, order: Tracking):
        return read_order(request.state.user, order.order_id, True)

    return {
        "search_restaurants": search, "get_menu": menu, "add_to_cart": edit,
        "view_cart": view, "preview_order": preview, "place_order": place,
        "track_order": track, "cancel_order": cancel,
    }
