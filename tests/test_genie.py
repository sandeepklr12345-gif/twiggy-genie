import os
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from twiggy.identity import create_app
from scripts.seed_v1 import load
from tests.fixtures import sample


def test_chat(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'chat.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    folder = os.getenv("TWIGGY_DATA")
    data = load(Path(folder)) if folder else sample
    data.seed(create_engine(url))
    with TestClient(create_app()) as client:
        assert "Start new demo" in client.get("/genie").text
        assert client.post("/api/genie", json={}).status_code == 401
        profile = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=5000)
        a, b = [client.post("/api/eval/token", json=profile).json()["token"] for _ in range(2)]

        def ask(text, user=a):
            response = client.post("/api/genie", headers={"Authorization": "Bearer " + user},
                                   json=dict(message=text, destination=dict(lat=13.04221, lon=77.61355)))
            assert response.status_code == 200
            assert "confirmation_id" not in response.text
            return response.text

        assert "?" in ask("something nice")
        answer = ask("order spicy vegetarian food under 500" if folder else "order rice")
        assert "preview_order" in answer and "Reply yes" in answer, answer
        assert '"event": "approval"' in answer and '"expires"' in answer
        assert "place_order" not in ask("yes", b)
        answer = ask("make it two")
        assert "preview_order" in answer or "above" in answer, answer
        if folder:
            swap = ask("swap for something less spicy")
            assert "preview_order" in swap, swap
        assert "place_order" not in ask("no")
        assert "place_order" not in ask("yes")
        assert "preview_order" in ask("preview")
        placed = ask("yes")
        assert "placed for" in placed, placed
        assert '"event": "placed"' in placed
        assert "place_order" not in ask("yes")
        assert "track_order" in ask("track order")
        assert "CANCELLED" in ask("cancel order")

        if not folder:
            assert "preview_order" in ask("order 15 rice")
            challenge = ask("yes")
            assert "Confirm again" in challenge and "placed for" not in challenge
            assert '"again": true' in challenge
            assert "placed for" in ask("yes")


def test_parser():
    from twiggy.agent.intent import Preferences, parse
    result = parse("spicy vegetarian food under ₹300 in 30 minutes, no peanuts", Preferences())
    assert result.budget == 300 and result.minutes == 30
    assert result.veg and result.spicy and "peanut" in result.avoid
    assert parse("make it two", Preferences()).quantity == 2
    assert parse("swap for something less spicy", Preferences()).spicy is False


def test_provider_boundary(monkeypatch):
    import asyncio
    import httpx
    from twiggy.agent.intent import infer

    monkeypatch.setenv("GENIE_LLM_URL", "https://provider.invalid/chat/completions")
    content = '{"dish":"dosa","budget":300,"avoid":["peanut"]}'

    async def respond(client, url, **kwargs):
        assert kwargs["json"]["messages"][-1]["content"] == "dosa under 300 without peanut"
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", respond)
    prefs, source = asyncio.run(infer("dosa under 300 without peanut"))
    assert source == "model" and prefs.dish == "dosa" and prefs.budget == 300
    content = '{"dish":"","veg":true,"spicy":true,"budget":300,"avoid":["peanuts"]}'
    prefs, source = asyncio.run(infer("dosa under 300 without peanut"))
    assert source == "model" and prefs.dish is None and prefs.avoid == ["peanuts"]
    content = '{"confirmation_id":"fake","action":"place_order"}'
    assert asyncio.run(infer("dosa under 300 without peanut"))[1] == "fallback"


def test_new_search_resets_stale_dish_and_quantity(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'context.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    sample.seed(create_engine(url))
    with TestClient(create_app()) as client:
        profile = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=5000)
        token = client.post("/api/eval/token", json=profile).json()["token"]

        def ask(text):
            response = client.post("/api/genie", headers={"Authorization": "Bearer " + token},
                                   json=dict(message=text, destination=dict(lat=13.04221, lon=77.61355)))
            assert response.status_code == 200
            return response.text

        assert "Reply yes" in ask("order rice under 500 without dairy")
        assert "Reply yes" in ask("make it 2")
        # New search must drop stale dish ("rice") and quantity (2), while keeping dairy avoidance.
        coffee = ask("add a filter coffee under 200")
        assert "filter coffee" in coffee and "rice" not in coffee and "1 portion" in coffee, coffee
        # Refinement keeps the active dish and updates the budget constraint.
        assert "Reply yes" in ask("order rice under 500")
        assert "No eligible match for rice" in ask("under 100")


def test_router_and_intent_cache(monkeypatch):
    import asyncio
    import httpx
    from twiggy.agent.intent import IntentCache, route_and_infer

    monkeypatch.setenv("GENIE_LLM_URL", "https://provider.invalid/chat/completions")
    calls = 0

    async def respond(client, url, **kwargs):
        nonlocal calls
        calls += 1
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"choices": [{"message": {"content": '{"dish":"cold brew","budget":250}'}}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", respond)
    cache = IntentCache()

    assert asyncio.run(route_and_infer("make it 2", cache))[1] == "rules"
    assert asyncio.run(route_and_infer("under 200", cache))[1] == "rules"
    assert calls == 0

    first, mode1 = asyncio.run(route_and_infer("craving cold brew under 250", cache))
    second, mode2 = asyncio.run(route_and_infer("craving cold brew under 250", cache))
    assert (mode1, mode2) == ("model", "cache")
    assert first.dish == "cold brew" and second.dish == "cold brew"
    assert calls == 1
    assert asyncio.run(route_and_infer("craving cold brew under 250", cache, owner="other"))[1] == "model"
    assert calls == 2


def test_chat_memory_persists_across_app_restart(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'persist.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    sample.seed(create_engine(url))
    profile = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=5000)

    with TestClient(create_app()) as first_app:
        token = first_app.post("/api/eval/token", json=profile).json()["token"]
        headers = {"Authorization": "Bearer " + token}
        preview = first_app.post("/api/genie", headers=headers,
                                 json=dict(message="order rice under 500",
                                           destination=dict(lat=13.04221, lon=77.61355))).text
        assert "preview_order" in preview and "Reply yes" in preview

    with TestClient(create_app()) as restarted_app:
        placed = restarted_app.post("/api/genie", headers={"Authorization": "Bearer " + token},
                                    json=dict(message="yes",
                                              destination=dict(lat=13.04221, lon=77.61355))).text
        assert '"event": "placed"' in placed and "placed for" in placed, placed


def test_multi_item_cart_in_chat(tmp_path, monkeypatch):
    from tests.fixtures import dish as base_dish, point, shop
    from twiggy.catalog import Catalog

    url = f"sqlite:///{tmp_path / 'multi.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    Catalog(restaurants=[shop], dishes=[
        base_dish,
        dict(base_dish, id="coffee", name="Filter Coffee", price=80, spice=0),
    ]).seed(create_engine(url))

    with TestClient(create_app()) as client:
        token = client.post("/api/eval/token",
                            json=dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=350)).json()["token"]
        headers = {"Authorization": "Bearer " + token}

        def ask(text):
            response = client.post("/api/genie", headers=headers,
                                   json=dict(message=text, destination=point))
            assert response.status_code == 200
            return response.text

        assert "Reply yes" in ask("order rice")
        assert "Reply yes" in ask("under 200")
        blocked = ask("add filter coffee")
        assert "No eligible match" in blocked and "add_to_cart" not in blocked
        assert "No eligible match" in ask("add coffee under 350")
        assert "Reply yes" in ask("order rice under 250")
        assert "No eligible match" in ask("add dosa")
        options = ask("show alternatives")
        assert "Filter Coffee" in options and "Rice" not in options
        assert "1 × Filter Coffee, 1 × Rice · ₹230" in ask("choose 1")
        assert "1 × Rice · ₹150" in ask("set coffee to 0")
        assert "Reply yes" in ask("order rice")
        added = ask("add filter coffee")
        assert "1 × Filter Coffee, 1 × Rice · ₹230" in added, added
        assert "Which item" in ask("make it two")
        assert "₹230" in ask("view cart")

        # Exceeding combined budget via line-item edit is blocked safely.
        assert "above ₹350" in ask("set coffee to 3")

        # Line-item edit within budget succeeds and updates combined preview.
        edited = ask("set coffee to 2")
        assert "2 × Filter Coffee, 1 × Rice · ₹310" in edited, edited
        assert "1 × Rice · ₹150" in ask("set filter coffee to 0")
        assert "2 × Rice · ₹300" in ask("set d to 2")
        assert "1 × Rice · ₹150" in ask("set rice to 1")
        assert "₹310" in ask("add 2 filter coffee")

        placed = ask("yes")
        assert "placed for ₹310" in placed, placed


def test_rag_synonyms_and_fuzzy_dish_matching(tmp_path, monkeypatch):
    from tests.fixtures import dish as base_dish, point, shop
    from twiggy.catalog import Catalog
    from twiggy.agent.rag import retrieve_matches

    candidates = [
        ({"id": "c1", "name": "Cold Coffee", "price": 90, "eta": 15}, "Cafe"),
        ({"id": "c2", "name": "Kadai Paneer", "price": 220, "eta": 20}, "Cafe"),
        ({"id": "c3", "name": "Mysore Masala Dosa", "price": 140, "eta": 12}, "Cafe"),
    ]
    assert retrieve_matches("cold drink", candidates)[0][0]["id"] == "c1"
    assert retrieve_matches("paneer curry", candidates)[0][0]["id"] == "c2"
    assert retrieve_matches("masla dosa", candidates)[0][0]["id"] == "c3"
    assert not retrieve_matches("egg fried rice", [({"name": "Veg Fried Rice"}, "Egg Cafe")])
    assert not retrieve_matches("chicken biryani", [({"name": "Chicken Curry"}, "Biryani House")])
    assert retrieve_matches("dosa", [({"id": "d", "name": "Rice", "price": 150, "eta": 10}, "Cafe")]) == []

    url = f"sqlite:///{tmp_path / 'rag.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    Catalog(restaurants=[shop], dishes=[
        dict(base_dish, id="cold", name="Cold Coffee", price=90, spice=0),
        dict(base_dish, id="paneer", name="Kadai Paneer", price=220, spice=4),
    ]).seed(create_engine(url))

    with TestClient(create_app()) as client:
        token = client.post("/api/eval/token",
                            json=dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=500)).json()["token"]
        headers = {"Authorization": "Bearer " + token}

        drink = client.post("/api/genie", headers=headers,
                            json=dict(message="order cold drink under 150", destination=point)).text
        assert '"event": "rag"' in drink and "Cold Coffee" in drink and "Reply yes" in drink, drink

        paneer = client.post("/api/genie", headers=headers,
                             json=dict(message="order curry", destination=point)).text
        assert '"event": "rag"' in paneer and "Kadai Paneer" in paneer and "Reply yes" in paneer, paneer
