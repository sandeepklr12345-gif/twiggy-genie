"""Real loopback HTTP with the official MCP client. No provider keys required."""
import asyncio
import json
import os
import socket
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import create_engine

from twiggy import commerce
from twiggy.identity import COOKIE, create_app
from scripts.seed_v1 import load
from tests.fixtures import sample

POINT = {"lat": 13.04221, "lon": 77.61355}


@pytest.fixture
def live(tmp_path, monkeypatch):
    url = os.getenv("EMPTY_MCP_DATABASE_URL", f"sqlite:///{tmp_path / 'live.db'}")
    monkeypatch.setenv("DATABASE_URL", url)
    folder = os.getenv("TWIGGY_DATA")
    data = load(Path(folder)) if folder else sample
    data.seed(create_engine(url))
    now = [1800000000]
    monkeypatch.setattr(commerce, "clock", lambda: now[0])
    config = uvicorn.Config(create_app(), log_level="warning", access_log=False, ws="none")
    server = uvicorn.Server(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.05)
            yield f"http://127.0.0.1:{port}", now, bool(folder)
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()


@asynccontextmanager
async def connect(base, token):
    async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token},
                                 trust_env=False, timeout=15) as http:
        async with streamable_http_client(base + "/mcp", http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def call(session, name, params=None, error=False):
    result = await session.call_tool(name, params or {})
    assert result.isError == error, result.content
    if not error:
        assert result.structuredContent is not None
        return result.structuredContent


async def exercise(base, now, real):
    profile = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=5000)
    shop, dish, nut = ("R001", "D0001", "D0156") if real else ("r", "d", "nut")
    async with httpx.AsyncClient(base_url=base, trust_env=False) as api:
        a, b = [(await api.post("/api/eval/token", json=profile)).json()["token"] for _ in range(2)]
        for headers in [{}, {"Cookie": f"{COOKIE}={a}"}, {"Authorization": "Bearer bad"}]:
            assert (await api.post("/mcp", headers=headers)).status_code == 401
        bearer = {"Authorization": "Bearer " + a}
        assert (await api.post("/mcp", headers={**bearer, "Origin": "https://invalid.example"})).status_code == 403
        async with connect(base, a) as first, connect(base, b) as second:
            tools = (await first.list_tools()).tools
            assert len(tools) == 8
            assert all(t.inputSchema["type"] == t.outputSchema["type"] == "object" for t in tools)
            resources = (await first.list_resources()).resources
            assert any(str(r.uri) == "twiggy://me/profile" for r in resources)
            prof_a = json.loads((await first.read_resource("twiggy://me/profile")).contents[0].text)
            prof_b = json.loads((await second.read_resource("twiggy://me/profile")).contents[0].text)
            assert prof_a["id"] != prof_b["id"] and prof_a["profile"]["city"] == "Bengaluru"
            assert set(prof_a["profile"]) == {"diet", "allergens", "budget", "city"}
            bad_qty = await first.call_tool("add_to_cart", {"dish": dish, "quantity": -1})
            assert bad_qty.isError and "quantity" in bad_qty.content[0].text
            query = dict(destination=POINT)
            assert (await call(first, "search_restaurants", query))["restaurants"]
            menu = await call(first, "get_menu", dict(query, restaurant=shop))
            assert menu["restaurants"][0]["id"] == shop
            small = dict(query, restaurant=shop, page_size=1)
            page = await call(first, "get_menu", small)
            continued = dict(small, cursor=page["next_cursor"])
            await call(second, "get_menu", continued, True)
            following = await call(first, "get_menu", continued)
            assert following["restaurants"][0]["menu"] == menu["restaurants"][0]["menu"][1:2]
            await call(first, "view_cart", {"owner": b}, True)
            await call(first, "add_to_cart", dict(dish=nut, quantity=1), True)
            edit = dict(dish=dish, quantity=1)
            await call(first, "add_to_cart", edit)
            assert not (await call(second, "view_cart"))["items"]
            assert (await api.post("/api/view_cart", headers=bearer)).json()["items"][0]["id"] == dish
            await call(first, "place_order", error=True)

            async def preview():
                value = await call(first, "preview_order", POINT)
                return {"confirmation_id": value["confirmation_id"]}

            approval = await preview()
            await call(second, "place_order", approval, True)
            await call(first, "add_to_cart", dict(edit, quantity=2))
            await call(first, "place_order", approval, True)
            expired = await preview()
            now[0] += 300
            await call(first, "place_order", expired, True)
            approval = await preview()
            placed = (await call(first, "place_order", approval))["result"]
            assert placed["status"] == "PLACED"
            await call(first, "place_order", approval, True)
            key = dict(order_id=placed["order_id"])
            await call(second, "track_order", key, True)
            await call(second, "cancel_order", key, True)
            assert (await call(first, "track_order", key))["status"] == "PLACED"
            assert (await call(first, "cancel_order", key))["status"] == "CANCELLED"
            await call(first, "add_to_cart", dict(edit, quantity=7 if real else 15))
            pending = (await call(first, "place_order", await preview()))["result"]
            assert pending["challenge"] and "order_id" not in pending
            challenge = dict(confirmation_id=pending["confirmation_id"])
            await call(first, "place_order", challenge, True)
            final = await call(first, "place_order", dict(challenge, confirm_high_value=True))
            assert final["result"]["total"] > 2000
        await api.post("/api/logout", headers=bearer)
        assert (await api.post("/mcp", headers=bearer)).status_code == 401


def test_streamable_http(live):
    asyncio.run(exercise(*live))
