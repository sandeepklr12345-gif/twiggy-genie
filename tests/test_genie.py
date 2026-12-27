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
