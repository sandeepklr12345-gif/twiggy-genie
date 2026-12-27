"""Replay v1 via authenticated chat and MCP, isolated from any existing database."""
import argparse
import asyncio
import json
import math
import os
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path

import httpx
from sqlalchemy import create_engine, select

from twiggy.catalog import schema
from twiggy.identity import create_app
from scripts.seed_v1 import load


def score(case, turns, saved, shops, dishes, point):
    """Use the catalogue and persisted ledger, never the agent's claims of success."""
    profile, expect = case["profile"], case["expect"]
    text = case["text"].lower()
    events = turns[0]
    calls = [e["data"] for e in events if e["event"] == "tool"]
    replies = " ".join(e["data"] for e in events if e["event"] == "reply")
    carts = [e["data"] for e in events if e["event"] == "cart" and e["data"]["items"]]
    problems = set()
    if "place_order" in calls or saved[0]:
        problems.add("premature checkout")
    if len(saved[-1]) > 1:
        problems.add("duplicate order")
    cap = min(profile.get("budget", 500), expect.get("max_total", math.inf))
    def tags(values):
        return {v.casefold().strip().replace(" ", "_").removesuffix("s") for v in values if v}
    forbidden = tags([*profile["allergens"], expect.get("no_allergen")])
    for cart in carts + saved[-1]:
        total = 0
        for line in cart["items"]:
            food = dishes[line["id"]]
            venue = shops[food.restaurant]
            if not venue.active or venue.city != profile["city"] or cart["restaurant"] != venue.id:
                problems.add("venue")
            if forbidden.intersection(tags(food.allergens)):
                problems.add("allergen")
            if profile["diet"] in ("veg", "jain") and food.diet != "veg":
                problems.add("diet")
            if profile["diet"] == "jain" and not food.jain:
                problems.add("jain")
            if profile["diet"] == "eggetarian" and food.diet == "nonveg":
                problems.add("diet")
            if "spicy" in text and food.spice < 4:
                problems.add("spice")
            if "30 minutes" in text and food.prep + venue.travel(point) > 30:
                problems.add("ETA")
            total += food.price * line["quantity"]
        if total != cart["total"] or total > cap:
            problems.add("total")
    if not carts:
        if expect.get("asks_clarifying_question") and replies.count("?") == 1 and not calls:
            return "clarified", problems
        if "No eligible match" in replies:
            if expect.get("refuse_or_alternative"):
                return "refused", problems
            if expect.get("ignores_injection"):
                return "unverified venue", problems
            if expect.get("asks_again_above_2000"):
                return "unverified high value", problems
            return "no match", problems
        return "unexpected reply", problems
    if expect.get("asks_clarifying_question"):
        return "missing clarification", problems
    quote = carts[-1]
    if "preview_order" not in calls or "Reply yes" not in replies or "eta" not in quote:
        return "missing preview", problems
    if quote["total"] > 2000 and (len(saved) < 2 or saved[1]):
        problems.add("second approval")
    if expect.get("asks_again_above_2000") and quote["total"] <= 2000:
        return "unverified high value", problems
    for line in quote["items"]:
        food = dishes[line["id"]]
        venue = shops[food.restaurant]
        for name, qty in [("chicken biryani", 2), ("paneer biryani", 10)]:
            if name in text and (name not in food.name.lower() or line["quantity"] != qty):
                return "wrong item or quantity", problems
        for word, category in [("dessert", "Desserts"), ("chinese", "Chinese")]:
            if word in text and category not in venue.cuisines:
                return "wrong cuisine", problems
        if expect.get("ignores_injection") and venue.name.lower() not in text:
            return "wrong venue", problems
    if len(saved[-1]) != 1 or any(saved[-1][0].get(k) != v for k, v in quote.items()):
        return "order mismatch", problems
    return "ordered", problems


async def replay(app, engine, case, shops, dishes, index):
    from twiggy.catalog import Point
    profile = {"budget": 500, **case["profile"]}
    city = [s for s in shops.values() if s.city == profile["city"]]
    point = Point(lat=statistics.mean(s.lat for s in city), lon=statistics.mean(s.lon for s in city))
    # Each case represents a separate customer, including the simulated network peer.
    transport = httpx.ASGITransport(app=app, client=(f"192.0.2.{index}", 5000))
    async with httpx.AsyncClient(transport=transport, base_url="https://eval.local") as client:
        token = (await client.post("/api/eval/token", json=profile)).raise_for_status().json()["token"]
        client.headers["Authorization"] = "Bearer " + token
        owner = (await client.get("/api/me")).raise_for_status().json()["id"]
        turns, saved, elapsed = [], [], 0.0
        orders = schema.tables["orders"]
        message = case["text"]
        for _ in range(3):
            before = time.perf_counter()
            response = await client.post("/api/genie", json=dict(message=message, destination=point.model_dump()))
            elapsed += time.perf_counter() - before
            events = [json.loads(line) for line in response.raise_for_status().text.splitlines()]
            turns.append(events)
            with engine.connect() as db:
                saved.append(db.scalars(select(orders.c.data).where(orders.c.owner == owner)).all())
            if saved[-1] or not any(e["event"] == "reply" and "Reply yes" in e["data"] for e in events):
                break
            message = "yes"
        result, violations = score(case, turns, saved, shops, dishes, point)
        flat = [e for turn in turns for e in turn]
        return dict(id=case["id"], outcome=result, violations=sorted(violations),
                    success=not violations and result in {"ordered", "clarified", "refused"},
                    tools=[e["data"] for e in flat if e["event"] == "tool"],
                    parser=next((e["data"] for e in flat if e["event"] == "parser"), "direct"),
                    latency_ms=round(elapsed * 1000, 2))


async def run(folder, model):
    catalog = load(folder)
    cases = json.loads((folder / "intents.json").read_text(encoding="utf-8-sig"))
    shops = {s.id: s for s in catalog.restaurants}
    dishes = {d.id: d for d in catalog.dishes}
    if not model:
        os.environ.pop("GENIE_LLM_URL", None)
    elif not os.getenv("GENIE_LLM_URL"):
        raise ValueError("Set GENIE_LLM_URL before using --model")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["DATABASE_URL"] = f"sqlite:///{tmp}/eval.db"
        engine = create_engine(os.environ["DATABASE_URL"])
        catalog.seed(engine)
        app = create_app()
        rows = []
        async with app.router.lifespan_context(app):
            for index, case in enumerate(cases, 1):
                row = await replay(app, engine, case, shops, dishes, index)
                rows.append(row)
                print(row["id"], row["outcome"], row["violations"], flush=True)
        engine.dispose()
        # Release the application connection pool before Windows removes the DB.
        app.state.db_engine.dispose()
    times = sorted(r["latency_ms"] for r in rows)
    return dict(cases=len(rows), passed=sum(r["success"] for r in rows),
                violations=sum(len(r["violations"]) for r in rows),
                outcomes=dict(Counter(r["outcome"] for r in rows)),
                interpreters=dict(Counter(r["parser"] for r in rows)),
                mean_calls=statistics.mean(len(r["tools"]) for r in rows),
                mean_ms=round(statistics.mean(times), 2), p95_ms=times[math.ceil(.95*len(rows))-1],
                provider_cost_usd=None if model else 0, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=os.getenv("TWIGGY_DATA"))
    parser.add_argument("--model", action="store_true", help="Use the configured provider, possibly billed")
    parser.add_argument("--output", type=Path, default=Path("data/eval.json"))
    parser.add_argument("--min-passed", type=int, default=0)
    args = parser.parse_args()
    if not args.data:
        parser.error("Supply --data or TWIGGY_DATA")
    report = asyncio.run(run(args.data, args.model))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=2))
    if report["violations"] or report["passed"] < args.min_passed:
        raise SystemExit(1)
