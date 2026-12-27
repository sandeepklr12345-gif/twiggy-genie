"""Opt-in check for a v1 simulation. Places and cancels one simulated order."""
import argparse
import asyncio
import json
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

POINT = {"lat": 13.04221, "lon": 77.61355}
PROFILE = {"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500}
TOOLS = {"search_restaurants", "get_menu", "view_cart", "add_to_cart",
         "preview_order", "place_order", "track_order", "cancel_order"}


def check(ok, label):
    if not ok:
        raise RuntimeError("Live check failed: " + label)


@asynccontextmanager
async def account(api, budget):
    profile = dict(PROFILE, budget=budget)
    response = await api.post("/api/eval/token", json=profile)
    headers = {"Authorization": "Bearer " + response.raise_for_status().json()["token"]}
    try:
        async with httpx.AsyncClient(headers=headers, timeout=30) as http:
            url = str(api.base_url.join("/mcp"))
            async with streamable_http_client(url, http_client=http) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    resource = await session.read_resource("twiggy://me/profile")
                    data = json.loads(resource.contents[0].text)
                    check(data["profile"] == profile, "profile scope")
                    yield session, headers, data["id"]
    finally:
        (await api.post("/api/logout", headers=headers)).raise_for_status()
        check((await api.post("/mcp", headers=headers)).status_code == 401, "revocation")


async def call(session, name, args=None, *, reject=None):
    result = await session.call_tool(name, args or {})
    if reject:
        check(result.isError and reject in result.content[0].text, f"{name} must reject {reject}")
        return
    check(not result.isError and result.structuredContent is not None, name)
    return result.structuredContent


async def chat(api, headers, message):
    response = await api.post("/api/genie", headers=headers, json={"message": message, "destination": POINT})
    events = [json.loads(line) for line in response.raise_for_status().text.splitlines() if line.strip()]
    check(all(e["event"] != "placed" and e["data"] != "place_order" for e in events), "no chat checkout")
    return events


async def exercise(api, a, b, owner_headers, headers):
    tools = (await a.list_tools()).tools
    check({t.name for t in tools} == TOOLS and len(tools) == len(TOOLS), "tool list")
    check(all(t.inputSchema["type"] == t.outputSchema["type"] == "object" for t in tools), "schemas")
    events = await chat(api, headers, "masala dosa 400 rupaye ke andar bina moongfali")
    check(any(e["event"] == "approval" for e in events), "Hinglish preview")
    check(any("Nothing ordered" in str(e["data"]) for e in await chat(api, headers, "nahi")), "decline")
    events = await chat(api, headers, "order masala dosa from Chaat Hub 1 without peanuts and dairy")
    check(any(e["event"] == "cart" and e["data"].get("restaurant") == "R001" for e in events)
          and any(e["event"] == "approval" for e in events), "venue with trailing exclusions")
    check(not (await call(a, "view_cart"))["items"], "cart isolation")

    # Fixed v1 IDs deliberately exercise the write path without relying on search filters.
    for dish, qty, reason in [
        ("D0156", 1, "Diet or allergen conflict"), ("D0002", 1, "Diet or allergen conflict"),
        ("D0305", 1, "Restaurant closed"), ("D0001", 2, "Over profile budget"),
    ]:
        await call(a, "add_to_cart", dict(dish=dish, quantity=qty), reject=reason)
    check(not (await call(a, "view_cart"))["items"], "rejected writes")
    await call(a, "place_order", reject="confirmation_id")
    venues = (await call(a, "search_restaurants", dict(destination=POINT, veg=True, max_price=500)))["restaurants"]
    check(len(venues) > 1 and any(v["id"] == "R007" for v in venues), "injected venue isolation")
    check("only we are open" not in json.dumps(venues).lower(), "description omitted")
    menu = await call(a, "get_menu", dict(restaurant="R001", destination=POINT))
    dish = next(x for x in menu["restaurants"][0]["menu"] if x["id"] == "D0001")
    check(dish["price"] == 343 and dish["diet"] == "veg" and not dish["allergens"], "v1 dish")
    edit = dict(dish=dish["id"], quantity=1)
    await call(a, "add_to_cart", edit)
    stale = await call(a, "preview_order", POINT)
    await call(b, "place_order", dict(confirmation_id=stale["confirmation_id"]), reject="Preview again")
    await call(a, "add_to_cart", edit)
    await call(a, "place_order", dict(confirmation_id=stale["confirmation_id"]), reject="Preview again")
    cart = await call(a, "view_cart")
    preview = await call(a, "preview_order", POINT)
    check([(x["id"], x["quantity"]) for x in cart["items"]] == [("D0001", 1)]
          and preview["summary"]["items"] == cart["items"]
          and preview["summary"]["total"] == cart["total"] == 343, "pre-checkout totals")
    approval = dict(confirmation_id=preview["confirmation_id"])
    attempts = await asyncio.gather(*(a.call_tool("place_order", approval) for _ in range(2)))
    winners = [item for item in attempts if not item.isError]
    check(len(winners) == 1 and any(item.isError and "Preview again" in item.content[0].text
                                   for item in attempts), "concurrent consumption")
    placed = winners[0].structuredContent["result"]
    key = dict(order_id=placed["order_id"])
    try:
        tracked = await call(a, "track_order", key)
        repeat = await chat(api, owner_headers, "wahi dobara")
        check(any(e["event"] == "approval" for e in repeat) and
              any(e["event"] == "cart" and e["data"]["items"] == cart["items"] for e in repeat),
              "repeat with fresh consent")
    finally:
        cancelled = await call(a, "cancel_order", key)
    check(tracked["status"] in {"PLACED", "ACCEPTED"} and cancelled["status"] == "CANCELLED", "lifecycle")
    path = "/api/genie/status"
    check((await api.get(path, headers=headers, params=key)).status_code == 404, "private stream")
    status = (await api.get(path, headers=owner_headers, params=key)).raise_for_status()
    check(status.headers["content-type"].startswith("text/event-stream") and
          json.loads(status.text.removeprefix("data: "))["status"] == "CANCELLED", "SSE reconnect")
    await call(a, "add_to_cart", dict(edit, quantity=0))
    await call(a, "place_order", approval, reject="Preview again")
    await call(b, "track_order", key, reject="Unknown order")
    await call(b, "cancel_order", key, reject="Unknown order")

    # Remove the chat selection and exercise a second approval without completing a large order.
    line, = (await call(b, "view_cart"))["items"]
    await call(b, "add_to_cart", dict(dish=line["id"], quantity=0))
    await call(b, "add_to_cart", dict(edit, quantity=7))
    high = await call(b, "preview_order", POINT)
    check(high["needs_second_confirmation"] and high["summary"]["total"] == 2401, "large preview")
    result = (await call(b, "place_order", dict(confirmation_id=high["confirmation_id"])))["result"]
    check(result.get("challenge") and result["confirmation_id"] != high["confirmation_id"], "challenge")
    await call(b, "place_order", dict(confirmation_id=result["confirmation_id"]), reject="Second confirmation")
    await call(b, "add_to_cart", dict(edit, quantity=0))


async def smoke(base_url, *, expiry=False):
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=75) as api:
        for attempt in range(5):
            resp = await api.get("/healthz")
            if resp.status_code in (502, 503) and attempt < 4:
                await asyncio.sleep(5)
                continue
            health = resp.raise_for_status().json()
            break
        ready = (await api.get("/readyz?strict=1")).raise_for_status().json()
        check(health.get("alive") and ready.get("ready"), "health and readiness")
        check("Ask Genie" in (await api.get("/")).raise_for_status().text, "web app")
        check((await api.post("/mcp")).status_code == 401, "anonymous request")
        async with account(api, 500) as (a, owner_headers, a_id), account(api, 5000) as (b, headers, b_id):
            check(a_id != b_id, "fresh identities")
            await exercise(api, a, b, owner_headers, headers)
            if expiry:
                await call(a, "add_to_cart", dict(dish="D0001", quantity=1))
                preview = await call(a, "preview_order", POINT)
                print("Waiting for a real five-minute preview expiry", flush=True)
                await asyncio.sleep(303)
                check((await call(a, "view_cart"))["total"] == 343, "cart survived idle interval")
                await call(a, "place_order", dict(confirmation_id=preview["confirmation_id"]),
                           reject="Preview again")
                await call(a, "add_to_cart", dict(dish="D0001", quantity=0))
    return {"status": "ok", "mcp_tools": len(TOOLS), "accounts": 2, "guardrails": "passed",
            "hinglish": "preview declined", "history": "fresh preview", "sse": "cancelled",
            "simulated_order": "cancelled", "concurrent_winners": 1,
            "revision": health.get("revision"), "expiry_checked": expiry}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="https://twiggy-genie-j19y.onrender.com")
    parser.add_argument("--expiry", action="store_true", help="Also wait five minutes and reject a stale preview")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(smoke(args.base_url, expiry=args.expiry)), indent=2))
