"""Post-deploy live smoke test for the public Twiggy Genie HTTP + MCP deployment."""
import argparse
import asyncio
import json

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

POINT = {"lat": 13.04221, "lon": 77.61355}


async def smoke(base_url):
    base = base_url.rstrip("/")
    async with httpx.AsyncClient(base_url=base, timeout=45) as api:
        health = None
        for attempt in range(5):
            resp = await api.get("/healthz")
            if resp.status_code in (502, 503) and attempt < 4:
                await asyncio.sleep(5)
                continue
            health = resp.raise_for_status().json()
            break
        ready = (await api.get("/readyz")).raise_for_status().json()
        page = (await api.get("/")).raise_for_status()
        assert health.get("alive") is True and ready.get("ready") is True
        assert "Ask Genie" in page.text

        tok = (await api.post("/api/eval/token", json={
            "city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500
        })).raise_for_status().json()["token"]
        headers = {"Authorization": "Bearer " + tok}

        # Verify Genie chat turn
        chat_resp = (await api.post("/api/genie", headers=headers, json={
            "message": "order dosa under 400", "destination": POINT
        })).raise_for_status()
        events = [json.loads(line) for line in chat_resp.text.splitlines() if line.strip()]
        assert any(e["event"] == "approval" for e in events), events

        # Use a fresh account so a failed cart edit cannot order the chat preview.
        (await api.post("/api/logout", headers=headers)).raise_for_status()
        tok = (await api.post("/api/eval/token", json={
            "city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500
        })).raise_for_status().json()["token"]
        headers = {"Authorization": "Bearer " + tok}
        async with httpx.AsyncClient(headers=headers, timeout=30) as http:
            async with streamable_http_client(base + "/mcp", http_client=http) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    assert {tool.name for tool in tools} == {
                        "search_restaurants", "get_menu", "view_cart", "add_to_cart",
                        "preview_order", "place_order", "track_order", "cancel_order",
                    }
                    venues = (await session.call_tool("search_restaurants", {
                        "destination": POINT, "veg": True, "max_price": 500
                    })).structuredContent["restaurants"]
                    dish_id = venues[0]["menu"][0]["id"]
                    menu = (await session.call_tool("get_menu", {
                        "restaurant": venues[0]["id"], "destination": POINT
                    })).structuredContent["restaurants"]
                    assert any(d["id"] == dish_id for d in menu[0]["menu"])
                    edit = await session.call_tool("add_to_cart", {"dish": dish_id, "quantity": 1})
                    if edit.isError:
                        raise RuntimeError("MCP cart mutation failed")
                    cart = (await session.call_tool("view_cart", {})).structuredContent
                    prev = (await session.call_tool("preview_order", POINT)).structuredContent
                    if ([(x["id"], x["quantity"]) for x in cart["items"]] != [(dish_id, 1)]
                            or prev["summary"]["items"] != cart["items"]
                            or prev["summary"]["total"] != cart["total"]):
                        raise RuntimeError("Unexpected cart or preview. Checkout stopped.")
                    placed = (await session.call_tool("place_order", {
                        "confirmation_id": prev["confirmation_id"]
                    })).structuredContent["result"]
                    order_id = placed["order_id"]
                    tracked = (await session.call_tool("track_order", {"order_id": order_id})).structuredContent
                    cancelled = (await session.call_tool("cancel_order", {"order_id": order_id})).structuredContent
                    assert tracked["status"] in {"PLACED", "ACCEPTED"} and cancelled["status"] == "CANCELLED"

        await api.post("/api/logout", headers=headers)
    return {"base_url": base, "health": health, "ready": ready, "mcp_tools": 8, "status": "ok"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="https://twiggy-genie-j19y.onrender.com")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(smoke(args.base_url)), indent=2))
