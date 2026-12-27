"""Bounded catalogue reads shared by REST and MCP."""
import base64
import binascii
import hashlib
import json

import _commerce_rs
import brotli
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import literal_column, select, tuple_

from twiggy.catalog import dishes, restaurants


def install_indexes(engine):
    # Static expressions match the SQL below for existing and freshly seeded DBs.
    with engine.begin() as db:
        db.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_venue_city_id "
            "ON restaurants (lower(data ->> 'city'), id)"
        )
        db.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_menu_venue_id ON dishes (restaurant, id)"
        )


def fingerprint(query, owner):
    filters = query.model_dump(exclude={"cursor", "page_size"})
    return hashlib.sha256(json.dumps([owner, filters], sort_keys=True).encode()).hexdigest()[:24]


def encode_cursor(query, owner, venue, dish):
    data = json.dumps([fingerprint(query, owner), venue, dish]).encode()
    return base64.urlsafe_b64encode(data).decode()


def decode_cursor(query, owner):
    try:
        data = base64.b64decode(query.cursor, altchars=b"-_", validate=True)
        tag, venue, dish = json.loads(data)
        if tag == fingerprint(query, owner) and all(isinstance(v, str) and v for v in (venue, dish)):
            return venue, dish
    except (ValueError, TypeError, binascii.Error, RecursionError):
        pass
    raise HTTPException(422, "Invalid cursor for this search")


def page(db, user, query, now):
    profile = user.profile
    stmt = select(restaurants.c.data, dishes.c.data).join(dishes).where(
        literal_column("lower(restaurants.data ->> 'city')") == profile["city"].strip().lower(),
        restaurants.c.data["active"].as_boolean().is_(True),
    )
    if query.restaurant:
        stmt = stmt.where(restaurants.c.id == query.restaurant)
    if query.cursor:
        stmt = stmt.where(tuple_(dishes.c.restaurant, dishes.c.id) > decode_cursor(query, user.id))
    stmt = stmt.order_by(dishes.c.restaurant, dishes.c.id)
    limit = query.page_size
    groups = {}
    count = 0
    last = None
    filters = query.model_dump()
    # Eligibility depends on travel time and diet. Stop at the first additional
    # eligible item, not simply the next joined row.
    with db.execute(stmt.execution_options(yield_per=limit + 1)) as result:
        for batch in result.partitions(limit + 1):
            for group in _commerce_rs.filter_menu(batch, profile, filters, now):
                for dish in group["menu"]:
                    if count == limit:
                        return {"restaurants": list(groups.values()),
                                "next_cursor": encode_cursor(query, user.id, *last)}
                    venue = group["id"]
                    if venue not in groups:
                        groups[venue] = {**group, "menu": []}
                    groups[venue]["menu"].append(dish)
                    last = venue, dish["id"]
                    count += 1
    return {"restaurants": list(groups.values())}


def accepts_br(value):
    for encoding in value.lower().split(","):
        name, *parameters = encoding.strip().split(";")
        if name.strip() == "br":
            for parameter in parameters:
                key, _, weight = parameter.strip().partition("=")
                if key.strip() == "q":
                    try:
                        return 0 < float(weight) <= 1
                    except ValueError:
                        return False
            return True
    return False


def rest_page(request, result):
    headers = {"Vary": "Accept-Encoding"}
    if "next_cursor" in result:
        headers["X-Next-Cursor"] = result["next_cursor"]
    response = JSONResponse(result["restaurants"], headers=headers)
    if len(response.body) >= 1024 and accepts_br(request.headers.get("accept-encoding", "")):
        compressed = brotli.compress(response.body, quality=3)
        if len(compressed) < len(response.body):
            response.body = compressed
            response.headers["Content-Encoding"] = "br"
            response.headers["Content-Length"] = str(len(compressed))
    return response
