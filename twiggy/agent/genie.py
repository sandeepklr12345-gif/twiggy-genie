"""One LangGraph run per authenticated chat turn, with MCP as the commerce boundary."""
import asyncio
import json
import re
from contextlib import asynccontextmanager
from typing import TypedDict

import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import Field, ValidationError
from twiggy.agent.context import SessionContextStore, resolve_turn_context

from twiggy.catalog import Dish, Model, Point
from twiggy.browser import demo_page
from twiggy.agent.intent import IntentCache, normalize, parse, route_and_infer, dish_choice
from twiggy.agent.planning import rank, explanation
from twiggy.agent.recommend import WeatherProvider, recommend_from_eligible
from twiggy.agent.extras import attach_tracking, usual
from twiggy.agent.rag import retrieve_matches
from twiggy.observability import span, failures


class Turn(Model):
    message: str = Field(max_length=600)
    destination: Point


class State(TypedDict, total=False):
    text: str
    next_node: str
    quantity: int
    swap: bool
    repeat_id: str
    suggest: bool
    adding: bool
    choice: dict
    recommend: bool


@asynccontextmanager
async def connection(request):
    # In-process HTTP keeps credentials on this server, independent of incoming Host.
    async def internal(scope, receive, send):
        # This flag exists only on our in-process transport, never in HTTP headers.
        await request.app({**scope, "twiggy.internal_mcp": True}, receive, send)

    transport = httpx.ASGITransport(app=internal, client=request.client or ("unknown", 0))
    auth = request.headers.get("authorization")
    headers = {"Authorization": auth} if auth else {}
    async with httpx.AsyncClient(transport=transport, headers=headers, trust_env=False, timeout=15) as client:
        async with streamable_http_client("http://twiggy/mcp", http_client=client) as (read, write, _):
            async with ClientSession(read, write) as session:
                async with asyncio.timeout(8):
                    await session.initialize()
                yield session


class StopTurn(Exception):
    pass


def workflow(session, memory, profile, destination, history, intent_cache=None, weather=None):
    def emit(kind, value):
        get_stream_writer()({"event": kind, "data": value})

    async def tool(name, **args):
        emit("tool", name)
        with span("genie." + name):
            async with asyncio.timeout(15):
                result = await session.call_tool(name, args)
        if result.isError:
            raise StopTurn(result.content[0].text)
        if not isinstance(result.structuredContent, dict):
            raise StopTurn("I couldn't verify that result. Check your cart and order status before retrying.")
        return result.structuredContent

    def finish(text):
        emit("reply", text)
        return {"next_node": END}

    async def decide(state):
        text = normalize(state["text"])
        text = re.sub(r"^(?:make that|set it to|change it to)\b", "make it", text)
        clarification = memory.pop("clarification", None)
        offers = memory.pop("offers", [])
        can_browse = memory.pop("can_browse", False)
        additive_options = memory.pop("additive_options", False)
        if text in {"yes", "confirm", "haan", "yes please"}:
            if memory.get("pending") and memory.get("destination") == destination:
                return {"next_node": "checkout"}
            memory.pop("pending", None)
            return finish("There is no current approval. Would you like to preview the cart?")
        memory.pop("pending", None)
        choice = re.fullmatch(r"choose (\d+)", text)
        if text == "show alternatives" or choice:
            if choice:
                index = int(choice[1]) - 1
                if not 0 <= index < len(offers):
                    return finish("That list is no longer current. What would you like to find?")
            elif not can_browse:
                return finish("What dish would you like an alternative to?")
            return {"next_node": "select", "quantity": memory["prefs"].get("quantity", 1),
                    "adding": additive_options,
                    "swap": False, "suggest": not choice, "choice": offers[index] if choice else {}}
        if text in {"no", "stop", "no thanks", "nahi", "nahin"}:
            return finish("Nothing ordered. Your cart is unchanged.")
        if text in {"my usual", "order my usual", "same as last time", "wahi dobara"}:
            last = await asyncio.to_thread(usual, *history)
            if not last:
                return finish("I need a previous single-dish order. What would you like instead?")
            dish, quantity = last
            return {"next_node": "select", "quantity": quantity, "repeat_id": dish, "swap": False}
        if text in {"track", "track order", "where is my order", "cancel order"}:
            if not memory.get("order"):
                return finish("There is no recent order in this session.")
            name = "cancel_order" if text == "cancel order" else "track_order"
            order = await tool(name, order_id=memory["order"])
            return finish(f"Order {order['order_id']} · {order['status']}")
        if text in {"cart", "view cart", "preview", "checkout"}:
            cart = await tool("view_cart")
            emit("cart", cart)
            if not cart["items"] or text in {"cart", "view cart"}:
                return finish(f"Cart total ₹{cart['total']}.")
            return {"next_node": "preview"}
        if line_edit := re.fullmatch(r"set (.+) to (\d+)", text):
            dish_id, new_qty = line_edit[1], int(line_edit[2])
            if not 0 <= new_qty <= 30:
                return finish("Quantity must be between 0 and 30.")
            cart = await tool("view_cart")
            items = [x for x in cart["items"] if x["id"].casefold() == dish_id]
            if not items:
                items = [x for x in cart["items"] if dish_id in x["name"].casefold()]
            if len(items) > 1:
                return finish("Which item do you mean? Use its full dish name.")
            if not items:
                return finish("That item is no longer in your cart.")
            item = items[0]
            prefs = memory.get("prefs", {})
            budget = min(profile["budget"], prefs.get("budget", profile["budget"]))
            new_total = cart["total"] + (new_qty - item["quantity"]) * item["price"]
            if new_total > budget:
                return finish(f"That would cost ₹{new_total}, above ₹{budget}. Would you like fewer portions?")
            updated = await tool("add_to_cart", dish=item["id"], quantity=new_qty)
            memory["cart_ids"] = [x["id"] for x in updated["items"]]
            if item["id"] == memory.get("selected", {}).get("id"):
                if new_qty:
                    prefs["quantity"] = new_qty
                else:
                    memory.pop("selected", None)
                    for field in ("dish", "venue", "quantity", "cuisine", "spicy"):
                        prefs.pop(field, None)
            emit("cart", updated)
            if not updated["items"]:
                memory.pop("selected", None)
                return finish("Cart is now empty.")
            return {"next_node": "preview"}
        swap = bool(re.search(r"\b(swap|replace)\b", text) or
                    (memory.get("selected") and re.search(r"\b(less spicy|milder)\b", text)))
        if swap and not memory.get("selected"):
            return finish("Which dish should I replace?")
        if text in {"hi", "hello", "something nice", "anything", "order food", "surprise me"}:
            return finish("What dish or cuisine would you like?")
        try:
            with span("genie.interpret"):
                guess, mode = await route_and_infer(text, intent_cache, owner=history[1])
            change = parse(text, guess).model_dump(exclude_unset=True)
        except ValidationError:
            return finish("Could you check the quantity, budget and delivery time?")
        if mode == "fallback":
            failures.labels("provider").inc()
        emit("parser", mode)
        if text in {"one more", "another one", "add another"}:
            selected = memory.get("selected")
            if not selected:
                return finish("Which dish would you like more of?")
            cart = await tool("view_cart")
            if len(cart["items"]) != 1 or cart["items"][0]["id"] != selected["id"]:
                return finish("Which cart item would you like to increase?")
            change["quantity"] = cart["items"][0]["quantity"] + 1
            if change["quantity"] > 30:
                return finish("Quantity must be between 1 and 30.")
            text = "make it " + str(change["quantity"])
        recommend = bool(re.search(r"\b(?:recommend|suggest|recommendations|suggestions)\b", text)
                         and not re.match(r"^(?:please )?(?:order|add|get me)\b", text))
        if not recommend and not swap and not any(v for v in change.values()) and change.get("spicy") is not False:
            return finish("Would you like to search for a dish, edit the cart or preview it?")
        answering = bool(clarification and change.get("dish") in clarification["dishes"])
        plan = resolve_turn_context(text, change, memory, has_cart=bool(memory.get("cart_ids")),
                                    answering=answering, additive=answering and clarification["adding"])
        if plan.clarify_message:
            return finish(plan.clarify_message)
        adding = plan.kind == "add_dish"
        prefs = plan.prefs
        if plan.kind == "quantity_edit":
            text = "make it " + str(prefs["quantity"])
        if swap:
            prefs.pop("dish", None)
            if " for " in text or " with " in text:
                target = re.split(r" for | with ", text)[-1]
                replacement = parse(target, type(guess)()).dish
                if replacement:
                    prefs["dish"] = replacement
                elif not re.search(r"\b(?:something|anything|milder|less spicy)\b", target):
                    return finish(f"I couldn't identify {target} as a replacement. Which dish should I use?")
            if "milder" in text:
                prefs["spicy"] = False
        memory["prefs"] = prefs
        if plan.kind == "new_order":
            memory.pop("selected", None)
        if choices := dish_choice(text):
            memory["clarification"] = {"dishes": choices, "adding": adding}
            prefs.pop("dish", None)
            return finish(f"Which would you prefer, {choices[0]} or {choices[1]}?")
        if re.match(r"make it\b", text) and not memory.get("selected"):
            return finish("Which dish should I add?")
        if not recommend and not (any(prefs.get(k) for k in ("dish", "venue", "cuisine", "jain", "veg"))
                or "spicy" in prefs or prefs.get("budget") or prefs.get("goal")):
            return finish("What dish or cuisine would you like?")
        return {"next_node": "select", "quantity": prefs.get("quantity", 1), "swap": swap,
                "text": text, "adding": adding, "recommend": recommend}

    async def select(state):
        prefs = dict(memory.get("prefs", {}))
        choice = state.get("choice")
        browsing = state.get("suggest", False)
        if browsing or choice:
            # Only relax the named target after explicit opt-in. Preserve all limits.
            for field in ("dish", "venue", "cuisine"):
                prefs.pop(field, None)
        if state.get("repeat_id"):
            prefs.pop("dish", None)
            prefs.setdefault("avoid", [])
            prefs["quantity"] = state["quantity"]
        current = memory.get("selected")
        qty = state["quantity"]
        budget = min(profile["budget"], prefs.get("budget", profile["budget"]))
        if current and state["text"].startswith("make it"):
            total = qty * current["price"]
            if total > budget:
                return finish(f"That would cost ₹{total}, above ₹{budget}. Would you like fewer portions?")
            prefs["dish"] = current["name"]
        cart = await tool("view_cart")
        expected_ids = memory.get("cart_ids") or ([current["id"]] if current else [])
        if cart["items"] and sorted(x["id"] for x in cart["items"]) != sorted(expected_ids):
            emit("cart", cart)
            return finish("Your cart changed elsewhere. Would you like to preview it?")
        keep_cart = bool(cart["items"] and state.get("adding"))
        if len(cart["items"]) > 1 and not keep_cart:
            return finish("Which item should I edit? Say “set [dish name] to 2” or use 0 to remove it.")
        if keep_cart:
            results = await tool("get_menu", restaurant=cart["restaurant"], destination=destination,
                                 veg=bool(prefs.get("veg") or prefs.get("jain")),
                                 min_spice=4 if prefs.get("spicy") else 0,
                                 **({"max_eta": prefs["minutes"]} if prefs.get("minutes") else {}),
                                 **({"cuisine": prefs["cuisine"]} if prefs.get("cuisine") else {}))
            venues = results["restaurants"]
        else:
            query = dict(destination=destination, veg=bool(prefs.get("veg") or prefs.get("jain")),
                         min_spice=4 if prefs.get("spicy") else 0)
            if prefs.get("minutes"):
                query["max_eta"] = prefs["minutes"]
            if prefs.get("cuisine"):
                query["cuisine"] = prefs["cuisine"]
            results = await tool("search_restaurants", **query)
            venues = results["restaurants"]
            seen = set()
            while cursor := results.get("next_cursor"):
                if cursor in seen or len(seen) >= 12:
                    raise StopTurn("Search interrupted. Please try again.")
                seen.add(cursor)
                results = await tool("search_restaurants", **query, cursor=cursor)
                venues.extend(results["restaurants"])
        allowed = {"diet": "jain" if prefs.get("jain") else profile["diet"],
                   "allergens": profile["allergens"] + prefs["avoid"]}
        remaining = max(0, budget - cart["total"]) if keep_cart else budget
        existing = {x["id"]: x["quantity"] for x in cart["items"]}
        eligible_pool = []
        over_budget = []
        dish_query = prefs.get("dish", "").casefold()
        phrase = re.compile(r"(?<!\w)" + re.escape(dish_query) + r"(?!\w)")
        for restaurant in venues:
            if prefs.get("venue") and prefs["venue"].strip().casefold() != restaurant["name"].casefold():
                continue
            for row in restaurant["menu"]:
                food = Dish(**{k: v for k, v in row.items() if k != "eta"})
                if choice and (food.id, food.price, food.name, food.restaurant) != tuple(choice["identity"]):
                    continue
                if state.get("repeat_id") and food.id != state["repeat_id"]:
                    continue
                if not food.allowed(allowed):
                    continue
                if keep_cart and existing.get(food.id, 0) + qty > 30:
                    continue
                if state["swap"] and food.id == current["id"]:
                    continue
                if prefs.get("spicy") is False and food.spice > (
                        current["spice"] - 1 if current and state["swap"] else 2):
                    continue
                if current and state["text"].startswith("make it") and food.id != current["id"]:
                    continue
                if food.price * qty > remaining:
                    if dish_query and phrase.search(food.name.casefold()):
                        over_budget.append(food.price * qty)
                    continue
                eligible_pool.append((row, restaurant["name"]))
        matches = [(row, name) for row, name in eligible_pool
                   if not dish_query or phrase.search(row["name"].casefold())]
        if (not matches and dish_query and not state.get("repeat_id")
                and not choice and not state["text"].startswith("make it")):
            matches = retrieve_matches(dish_query, eligible_pool)
            if matches:
                emit("rag", {"query": dish_query, "hits": len(matches)})
        if not matches:
            if state.get("repeat_id"):
                return finish("Your last dish is unavailable within your limits. What else should I try?")
            if choice:
                return finish("That option changed or is unavailable. What should I look for instead?")
            target = " at ".join(str(prefs[k]) for k in ("dish", "venue") if prefs.get(k))
            target = target or prefs.get("cuisine") or "your request"
            scope = " at your current restaurant" if keep_cart else f" in {profile['city']}"
            cap_label = f"remaining ₹{remaining}" if keep_cart else f"₹{budget}"
            reason = (f"No eligible match for {target}{scope} "
                      f"within {cap_label} for {qty} portion{'s' if qty != 1 else ''}.")
            if over_budget:
                reason += f" The lowest matching price I found for that quantity was ₹{min(over_budget)}."
            elif prefs.get("minutes"):
                reason += f" I kept your {prefs['minutes']}-minute limit."
            if not browsing and any(prefs.get(k) for k in ("dish", "venue", "cuisine")):
                memory["can_browse"] = True
                memory["additive_options"] = keep_cart
                emit("alternatives", 0)
                scope = "other items here" if keep_cart else "other dishes and restaurants"
                return finish(reason + f" Search {scope} with the same limits? Say “show alternatives”.")
            return finish(reason + " What would you like to change?")
        # Explicit goals outrank contextual hints. Never broaden a named search.
        if state.get("recommend") and not prefs.get("goal") and not dish_query:
            forecast = await weather.fetch_city_weather(profile["city"]) if weather else None
            bundle = recommend_from_eligible(matches, weather=forecast, limit=len(matches))
            by_id = {row["id"]: (row, venue) for row, venue in matches}
            boosted = [by_id.pop(signal.dish_id) for signal in bundle.items]
            matches = boosted + rank(by_id.values(), None)
        elif prefs.get("goal") or not dish_query or phrase.search(matches[0][0]["name"].casefold()):
            matches = rank(matches, prefs.get("goal"))
        if browsing or state.get("recommend"):
            options, lines = [], []
            for item, venue in matches[:3]:
                options.append({"identity": (item["id"], item["price"], item["name"], item["restaurant"])})
                lines.append(f"{len(options)}. {qty} × {item['name']} at {venue} · {item['diet']} · "
                             f"₹{qty * item['price']} · {item['eta']} min")
            memory["offers"] = options
            memory["additive_options"] = keep_cart
            emit("alternatives", len(options))
            edit = "replace the cart item" if cart["items"] and not keep_cart else "add to your cart"
            return finish("\n".join(lines) + f"\nWhich option should I use to {edit}? Say “choose 1” for the first.")
        item, venue = matches[0]
        if keep_cart:
            updated = await tool("add_to_cart", dish=item["id"], quantity=existing.get(item["id"], 0) + qty)
        else:
            args = dict(dish=item["id"], quantity=qty)
            if cart["items"]:
                args["replace_dish"] = cart["items"][0]["id"]
            updated = await tool("add_to_cart", **args)
        memory.update(selected=item, venue=venue, prefs=prefs,
                      cart_ids=[x["id"] for x in updated["items"]])
        emit("cart", updated)
        emit("reply", explanation(prefs.get("goal"), item) +
             f"{venue} · {item['diet']} · spice {item['spice']}/5. "
             f"Cart total ₹{updated['total']} within ₹{budget}.")
        return {"next_node": "preview"}

    def prompt(pending):
        summary = pending["summary"]
        memory.update(pending=pending, destination=destination)
        emit("cart", summary)
        emit("approval", {"expires": pending["expires"], "again": pending.get("challenge", False)})
        lines = ", ".join(f"{x['quantity']} × {x['name']}" for x in summary["items"])
        question = "Above ₹2,000. Confirm again" if pending.get("challenge") else "Place this order"
        return finish(f"{lines} · ₹{summary['total']} · {summary['eta']} min. {question}? Reply yes or no.")

    async def preview(state):
        prefs = memory.get("prefs", {})
        limits = dict(max_total=prefs.get("budget"), max_eta=prefs.get("minutes"),
                      veg=prefs.get("veg", False), jain=prefs.get("jain", False),
                      avoid=prefs.get("avoid", []))
        return prompt(await tool("preview_order", **destination, limits=limits))

    async def checkout(state):
        pending = memory.pop("pending")
        result = (await tool("place_order", confirmation_id=pending["confirmation_id"],
                             confirm_high_value=pending.get("challenge", False)))["result"]
        if result.get("challenge"):
            return prompt(result)
        safety = {key: memory.get("prefs", {}).get(key, False) for key in ("veg", "jain")}
        safety["avoid"] = memory.get("prefs", {}).get("avoid", [])
        memory.clear()
        memory["prefs"] = safety
        memory["order"] = result["order_id"]
        emit("placed", result["order_id"])
        emit("cart", {"items": [], "total": 0})
        return finish(f"Order {result['order_id']} placed for ₹{result['total']}.")

    graph = StateGraph(State)
    for node in (decide, select, preview, checkout):
        graph.add_node(node.__name__, node)
        graph.add_conditional_edges(node.__name__, lambda state: state["next_node"])
    graph.add_edge(START, "decide")
    return graph.compile()


def attach_chat(app, permissions, public):
    attach_tracking(app, permissions)
    store = SessionContextStore(app.state.db_engine)
    busy = set()
    intent_cache = IntentCache()
    weather = WeatherProvider()
    public.add(("GET", "/genie"))
    public.add(("GET", "/"))
    permissions["POST", "/api/genie"] = {"customer", "evaluator"}

    @app.get("/")
    @app.get("/genie")
    def page():
        return demo_page()

    @app.post("/api/genie")
    async def chat(request: Request, turn: Turn):
        key = request.state.key

        async def events():
            if key in busy:
                yield {"event": "reply", "data": "Please finish the previous turn first."}
                return
            busy.add(key)
            memory = None
            try:
                memory, pending = await asyncio.to_thread(store.load, key, request.state.user.id)
                if pending:
                    memory["pending"] = pending
                async with connection(request) as session:
                    agent = workflow(session, memory, request.state.user.profile,
                                     turn.destination.model_dump(), (app.state.db_engine, request.state.user.id),
                                     intent_cache, weather)
                    try:
                        async for event in agent.astream(
                                {"text": turn.message.casefold().strip(" .!?")},
                                stream_mode="custom", config={"recursion_limit": 10}):
                            yield event
                    except StopTurn as exc:
                        memory.pop("pending", None)
                        yield {"event": "reply", "data": str(exc)}
            except Exception:
                failures.labels("chat").inc()
                if memory is not None:
                    memory.pop("pending", None)
                yield {"event": "reply", "data": "Connection interrupted. Check order status before retrying."}
            finally:
                try:
                    if memory is not None:
                        await asyncio.to_thread(store.save, key, request.state.user.id,
                                                memory, memory.get("pending"))
                finally:
                    busy.discard(key)

        async def stream():
            async for event in events():
                yield json.dumps(event, ensure_ascii=False) + "\n"

        return StreamingResponse(stream(), media_type="application/x-ndjson",
                                 headers={"X-Accel-Buffering": "no"})
