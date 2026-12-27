"""Personal history and a read-only, bounded stream of simulator updates."""
from asyncio import sleep
import json

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from twiggy import commerce
from twiggy.catalog import schema


def usual(engine, owner):
    orders = schema.tables["orders"]
    query = (select(orders.c.data).where(orders.c.owner == owner,
             orders.c.data["cancelled"].as_boolean().is_(False))
             .order_by(orders.c.data["placed"].as_integer().desc(), orders.c.id.desc())
             .limit(1))
    with engine.connect() as db:
        data = db.scalar(query)
    if data and len(data["items"]) == 1:
        item = data["items"][0]
        return item["id"], item["quantity"]
    return None


def snapshot(engine, owner, key):
    orders = schema.tables["orders"]
    with engine.connect() as db:
        data = db.scalar(select(orders.c.data).where(orders.c.owner == owner, orders.c.id == key))
    if not data:
        raise HTTPException(404, "Unknown order")
    now = commerce.clock()
    return {"status": commerce.stage(data, now),
            "minutes": max(0, (data["placed"] + data["eta"] * 60 - now + 59) // 60)}


def attach_tracking(app, permissions):
    path = "/api/genie/status"
    permissions["GET", path] = {"customer", "evaluator"}

    @app.get(path)
    async def status(request: Request, order_id: str):
        args = (app.state.db_engine, request.state.user.id, order_id)
        first = await run_in_threadpool(snapshot, *args)

        async def events():
            previous = None
            # End each connection so reconnects revalidate the bearer and quota.
            for tick in range(12):
                if tick:
                    await sleep(5)
                current = await run_in_threadpool(snapshot, *args) if tick else first
                if current != previous:
                    yield "data: " + json.dumps(current) + "\n\n"
                    previous = current
                else:
                    yield ": heartbeat\n\n"
                if current["status"] in {"CANCELLED", "DELIVERED"}:
                    return

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"X-Accel-Buffering": "no"})
