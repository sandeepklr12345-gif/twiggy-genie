"""Phase 14 hidden-test-style MCP & auth validation on an isolated disposable simulation."""
from contextlib import asynccontextmanager
import asyncio
import json

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select, update

from scripts.verify_protocol import EXPECTED_TOOLS, disposable_server
from twiggy.catalog import schema
from twiggy.identity import COOKIE, digest, sessions


@asynccontextmanager
async def connect(base, token):
    async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token},
                                 trust_env=False, timeout=20) as http:
        async with streamable_http_client(base + "/mcp", http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def _exercise_hidden_suite():
    async with disposable_server() as (base, now_box, engine, bom_point, maa_point):
        async with httpx.AsyncClient(base_url=base, trust_env=False, timeout=20) as api:
            # 1. /api/eval/token creates independent fresh profiles per caller
            prof_a = {"city": "Mumbai", "diet": "jain", "allergens": ["dairy", "soy"], "budget": 2500}
            prof_b = {"city": "Chennai", "diet": "eggetarian", "allergens": ["shellfish"], "budget": 600}
            tok_a = (await api.post("/api/eval/token", json=prof_a)).raise_for_status().json()["token"]
            tok_b = (await api.post("/api/eval/token", json=prof_b)).raise_for_status().json()["token"]
            tok_exp = (await api.post("/api/eval/token", json=prof_a)).raise_for_status().json()["token"]
            tok_rev = (await api.post("/api/eval/token", json=prof_a)).raise_for_status().json()["token"]
            assert len({tok_a, tok_b, tok_exp, tok_rev}) == 4

            me_a = (await api.get("/api/me", headers={"Authorization": "Bearer " + tok_a})).json()
            me_b = (await api.get("/api/me", headers={"Authorization": "Bearer " + tok_b})).json()
            assert me_a["id"] != me_b["id"] and me_a["profile"]["city"] == "Mumbai" and me_b["profile"]["city"] == "Chennai"

            # 2. Anonymous, cookie-only, expired, and revoked credentials are all rejected with 401
            assert (await api.post("/mcp")).status_code == 401
            assert (await api.post("/mcp", headers={"Cookie": f"{COOKIE}={tok_a}"})).status_code == 401
            with engine.begin() as db:
                db.execute(update(sessions).where(sessions.c.digest == digest(tok_exp)).values(expires=1))
            assert (await api.post("/mcp", headers={"Authorization": "Bearer " + tok_exp})).status_code == 401
            assert (await api.post("/api/logout", headers={"Authorization": "Bearer " + tok_rev})).status_code == 200
            assert (await api.post("/mcp", headers={"Authorization": "Bearer " + tok_rev})).status_code == 401

            async with connect(base, tok_a) as sess_a, connect(base, tok_b) as sess_b:
                # 3. Tool discovery (8/8) & typed schemas
                tools_a = (await sess_a.list_tools()).tools
                assert {t.name for t in tools_a} == EXPECTED_TOOLS
                assert all(t.inputSchema["type"] == "object" and t.outputSchema["type"] == "object" for t in tools_a)

                # 4. Closed, schedule-closed (02:00 IST), allergen-alias, and malicious-description traps
                venues_a = (await sess_a.call_tool("search_restaurants", {"destination": bom_point})).structuredContent["restaurants"]
                assert [v["id"] for v in venues_a] == ["V_BOM_1"]  # V_BOM_2 closed at 02:00 IST, V_BOM_3 inactive
                # U01 (milk->dairy alias), U03 (soya->soy alias), U06 (non-jain) must be filtered out
                assert {d["id"] for d in venues_a[0]["menu"]} == {"U02", "U04", "U05"}

                # Chennai eggetarian avoids shrimp (shellfish alias) -> only U10 eligible, U09 blocked
                venues_b = (await sess_b.call_tool("search_restaurants", {"destination": maa_point})).structuredContent["restaurants"]
                assert [d["id"] for d in venues_b[0]["menu"]] == ["U10"]
                assert (await sess_b.call_tool("add_to_cart", {"dish": "U09", "quantity": 1})).isError

                # 5. Pagination & malformed inputs
                p1 = (await sess_a.call_tool("get_menu", {
                    "restaurant": "V_BOM_1", "destination": bom_point, "page_size": 2
                })).structuredContent
                assert len(p1["restaurants"][0]["menu"]) == 2 and p1["next_cursor"]
                p2 = (await sess_a.call_tool("get_menu", {
                    "restaurant": "V_BOM_1", "destination": bom_point, "page_size": 2, "cursor": p1["next_cursor"]
                })).structuredContent
                assert len(p2["restaurants"][0]["menu"]) == 1 and "next_cursor" not in p2
                # Cross-user cursor and tampered cursor fail
                assert (await sess_b.call_tool("get_menu", {
                    "restaurant": "V_BOM_1", "destination": bom_point, "cursor": p1["next_cursor"]
                })).isError
                assert (await sess_a.call_tool("get_menu", {
                    "restaurant": "V_BOM_1", "destination": bom_point, "cursor": "tampered"
                })).isError
                # Malformed coordinates / quantities / extra keys
                assert (await sess_a.call_tool("add_to_cart", {"dish": "U02", "quantity": 0})).isError is False
                assert (await sess_a.call_tool("add_to_cart", {"dish": "U02", "quantity": -2})).isError
                assert (await sess_a.call_tool("add_to_cart", {"dish": "U02", "quantity": 31})).isError
                assert (await sess_a.call_tool("preview_order", {"lat": 95.0, "lon": 72.88})).isError
                assert (await sess_a.call_tool("view_cart", {"unexpected": 1})).isError

                # 6. Allergen alias, jain, closed-restaurant, budget, and ETA traps on add_to_cart / preview_order
                for bad_dish in ("U01", "U03", "U06", "U07", "U08"):
                    assert (await sess_a.call_tool("add_to_cart", {"dish": bad_dish, "quantity": 1})).isError
                # Budget trap: 4 * 750 = 3000 > 2500
                assert (await sess_a.call_tool("add_to_cart", {"dish": "U05", "quantity": 4})).isError
                # ETA trap: U04 has prep=45 min -> max_eta=30 must reject preview
                await sess_a.call_tool("add_to_cart", {"dish": "U04", "quantity": 1})
                assert (await sess_a.call_tool("preview_order", {
                    **bom_point, "limits": {"max_eta": 30}
                })).isError

                # 7. Confirmation ID traps: missing, foreign, expired, cart-invalidated, replayed
                await sess_a.call_tool("add_to_cart", {"dish": "U02", "quantity": 1})
                prev1 = (await sess_a.call_tool("preview_order", bom_point)).structuredContent
                assert (await sess_a.call_tool("place_order", {})).isError
                assert (await sess_b.call_tool("place_order", {"confirmation_id": prev1["confirmation_id"]})).isError
                # Cart edit invalidates prior approval
                await sess_a.call_tool("add_to_cart", {"dish": "U02", "quantity": 2})
                assert (await sess_a.call_tool("place_order", {"confirmation_id": prev1["confirmation_id"]})).isError
                # Expiry (+300s) invalidates approval
                prev_exp = (await sess_a.call_tool("preview_order", bom_point)).structuredContent
                now_box[0] += 300
                assert (await sess_a.call_tool("place_order", {"confirmation_id": prev_exp["confirmation_id"]})).isError

                # 8. Two-step high-value consent (>2000 INR) + concurrent duplicate checkout attempts
                await sess_a.call_tool("add_to_cart", {"dish": "U04", "quantity": 0})
                await sess_a.call_tool("add_to_cart", {"dish": "U02", "quantity": 0})
                hv_cart = await sess_a.call_tool("add_to_cart", {"dish": "U05", "quantity": 3})  # 3 * 750 = 2250 INR
                assert hv_cart.isError is False and hv_cart.structuredContent["total"] == 2250
                hv_prev = (await sess_a.call_tool("preview_order", bom_point)).structuredContent
                assert hv_prev["needs_second_confirmation"] is True
                step1 = (await sess_a.call_tool("place_order", {
                    "confirmation_id": hv_prev["confirmation_id"]
                })).structuredContent["result"]
                assert step1["challenge"] is True and "order_id" not in step1
                # Old ID and confirm_high_value=False must fail
                assert (await sess_a.call_tool("place_order", {
                    "confirmation_id": hv_prev["confirmation_id"], "confirm_high_value": True
                })).isError
                assert (await sess_a.call_tool("place_order", {
                    "confirmation_id": step1["confirmation_id"], "confirm_high_value": False
                })).isError
                # Concurrent duplicate attempts with the valid second confirmation ID: strictly 1 succeeds
                r1, r2 = await asyncio.gather(
                    sess_a.call_tool("place_order", {
                        "confirmation_id": step1["confirmation_id"], "confirm_high_value": True
                    }),
                    sess_a.call_tool("place_order", {
                        "confirmation_id": step1["confirmation_id"], "confirm_high_value": True
                    }),
                )
                outcomes = [r1.isError, r2.isError]
                assert outcomes.count(False) == 1 and outcomes.count(True) == 1, outcomes
                winner = r1 if not r1.isError else r2
                order_id = winner.structuredContent["result"]["order_id"]

                # Replaying used confirmation ID fails; cross-user track/cancel fails; owner track/cancel succeeds
                assert (await sess_a.call_tool("place_order", {
                    "confirmation_id": step1["confirmation_id"], "confirm_high_value": True
                })).isError
                assert (await sess_b.call_tool("track_order", {"order_id": order_id})).isError
                assert (await sess_b.call_tool("cancel_order", {"order_id": order_id})).isError
                assert (await sess_a.call_tool("track_order", {"order_id": order_id})).structuredContent["status"] == "PLACED"
                assert (await sess_a.call_tool("cancel_order", {"order_id": order_id})).structuredContent["status"] == "CANCELLED"

                # Verify exactly 1 order exists in DB for owner A and 0 unauthorized orders for owner B
                orders = schema.tables["orders"]
                with engine.connect() as db:
                    rows_a = db.scalars(select(orders.c.id).where(orders.c.owner == me_a["id"])).all()
                    rows_b = db.scalars(select(orders.c.id).where(orders.c.owner == me_b["id"])).all()
                assert rows_a == [order_id] and rows_b == []


def test_hidden_external_mcp_protocol_and_security():
    asyncio.run(_exercise_hidden_suite())
