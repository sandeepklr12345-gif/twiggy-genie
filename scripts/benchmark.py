"""Local, isolated v1 search benchmark. Never sends traffic to a deployed site."""
import asyncio
import json
import math
import os
import statistics
import tempfile
import time
from pathlib import Path

import _commerce_rs
import httpx
from sqlalchemy import event, select

from scripts.seed_v1 import load
from twiggy.catalog import dishes, restaurants, Dish, Restaurant, Point
from twiggy.identity import create_app
from twiggy.commerce import Search

POINT = dict(lat=13.04221, lon=77.61355)
PROFILE = dict(city="Bengaluru", diet="veg", budget=500, allergens=["peanut"])
QUERY = dict(destination=POINT)


def reference(rows, profile, query, now):
    """Independent typed Python reference for parity checks."""
    groups = {}
    destination = Point(**query["destination"])
    for shop, item in rows:
        r = Restaurant(**shop)
        if r.city.casefold() != profile["city"].casefold() or not r.available(now):
            continue
        if query["restaurant"] and r.id != query["restaurant"]:
            continue
        if r.rating < query["min_rating"] or (query["cuisine"] and
                query["cuisine"].casefold() not in map(str.casefold, r.cuisines)):
            continue
        d = Dish(**item)
        if not d.allowed(profile) or (query["veg"] and d.diet != "veg"):
            continue
        if d.spice < query["min_spice"] or d.price > min(profile["budget"], query["max_price"] or math.inf):
            continue
        eta = d.prep + r.travel(destination)
        if query["max_eta"] and eta > query["max_eta"]:
            continue
        group = groups.setdefault(r.id, dict(id=r.id, name=r.name, rating=r.rating, menu=[]))
        group["menu"].append(dict(item, eta=eta))
    return list(groups.values())


def compare(engine):
    with engine.connect() as db:
        rows = db.execute(select(restaurants.c.data, dishes.c.data).join(dishes)
                          .order_by(restaurants.c.id, dishes.c.id)).all()
    query = Search(**QUERY).model_dump()
    results = []
    for name, fn in [("python", reference), ("rust", _commerce_rs.filter_menu)]:
        samples = []
        for _ in range(11):
            start = time.perf_counter()
            output = fn(rows, PROFILE, query, 1800000000)
            samples.append((time.perf_counter()-start)*1000)
        results.append(output)
        print(name, "median ms", round(statistics.median(samples), 2))
    assert results[0] == results[1]


async def run(app):
    statements = []
    @event.listens_for(app.state.db_engine, "before_cursor_execute")
    def observe(conn, cursor, statement, parameters, context, executemany):
        statements.append((statement, parameters))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://bench") as client:
        tokens = [(await client.post("/api/eval/token", json=PROFILE)).raise_for_status().json()["token"]
                  for _ in range(8)]

        async def request(i, menu=False):
            name = "get_menu" if menu else "search_restaurants"
            payload = dict(QUERY, restaurant="R001") if menu else QUERY
            start = time.perf_counter()
            response = await client.post("/api/"+name, json=payload,
                headers={"Authorization": "Bearer "+tokens[i % len(tokens)], "Accept-Encoding": "br"})
            duration = 1000 * (time.perf_counter()-start)
            response.raise_for_status()
            assert response.json()
            return duration, int(response.headers["content-length"]), len(response.content)

        for menu in (False, True):
            statements.clear()
            await request(0, menu)
            print("menu" if menu else "search", "queries including auth", len(statements))
            sql, params = statements[-1]
            with app.state.db_engine.connect() as db:
                print([row[-1] for row in db.exec_driver_sql("EXPLAIN QUERY PLAN "+sql, params)])
                print("joined rows", db.exec_driver_sql("SELECT count(*) FROM ("+sql+")", params).scalar())
            for concurrency in ([1] if menu else [1, 4, 8]):
                samples = []
                start = time.perf_counter()
                for base in range(0, 24, concurrency):
                    samples.extend(await asyncio.gather(*(request(i, menu)
                        for i in range(base, base+concurrency))))
                elapsed = time.perf_counter()-start
                ms = sorted(s[0] for s in samples)
                print(json.dumps(dict(concurrency=concurrency, median_ms=round(statistics.median(ms), 2),
                    p95_ms=round(ms[math.ceil(.95*len(ms))-1], 2), rps=round(len(ms)/elapsed, 2),
                    wire=samples[0][1], decoded=samples[0][2])))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["DATABASE_URL"] = f"sqlite:///{tmp}/bench.db"
        app = create_app()
        engine = app.state.db_engine
        try:
            load(Path(os.environ["TWIGGY_DATA"])).seed(engine)
            compare(engine)
            asyncio.run(run(app))
        finally:
            engine.dispose()
