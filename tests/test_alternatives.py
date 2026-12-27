"""A failed request must not authorize a substitution or checkout."""
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from scripts.seed_v1 import load
from tests.fixtures import dish, point, shop
from twiggy.catalog import Catalog, dishes
from twiggy.identity import create_app


@pytest.fixture
def session(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'alternatives.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    engine = create_engine(url)
    Catalog(restaurants=[dict(shop, name="Cafe 79")], dishes=[
        dish, dict(dish, id="nut", allergens=["peanut"], price=70),
        dict(dish, id="egg", diet="egg", jain=False, price=80),
        dict(dish, id="slow", prep=60, price=90),
        dict(dish, id="costly", price=151),
    ]).seed(engine)
    engine.dispose()
    app = create_app()
    with TestClient(app) as api:
        profile = dict(city="Bengaluru", diet="nonveg", allergens=[], budget=500)
        token = api.post("/api/eval/token", json=profile).json()["token"]
        api.headers["Authorization"] = "Bearer " + token

        def ask(text):
            result = api.post("/api/genie", json=dict(message=text, destination=point))
            assert result.status_code == 200
            return result.text

        yield api, ask
    app.state.db_engine.dispose()


def test_choices_retain_limits_and_require_fresh_preview(session):
    api, ask = session
    result = ask("order two vegetarian dosas under 300 in 30 minutes without peanuts")
    assert "No eligible match" in result and "add_to_cart" not in result
    options = ask("show alternatives")
    assert "2 × Rice" in options and "₹300" in options and "add_to_cart" not in options
    assert '"event": "alternatives", "data": 1' in options
    assert api.post("/api/view_cart").json()["items"] == []
    preview = ask("choose 1")
    assert "preview_order" in preview and "place_order" not in preview
    assert "place_order" not in ask("no")
    assert "place_order" not in ask("yes")


def test_no_prefix_venue_or_stale_choice(session):
    api, ask = session
    assert "No eligible match" in ask("order rice from Cafe 7")
    assert "choose 1" in ask("show alternatives")
    assert "place_order" not in ask("yes")
    assert "add_to_cart" not in ask("choose 1")
    assert api.post("/api/view_cart").json()["items"] == []


def test_reprice_requires_another_choice(session):
    api, ask = session
    ask("order vegetarian dosa without peanuts")
    assert "₹150" in ask("show alternatives")
    with api.app.state.db_engine.begin() as db:
        db.execute(dishes.update().where(dishes.c.id == "d").values(data=dict(dish, price=170)))
    result = ask("choose 1")
    assert "changed" in result and "add_to_cart" not in result
    assert api.post("/api/view_cart").json()["items"] == []


@pytest.mark.skipif(not os.getenv("TWIGGY_DATA"), reason="Requires original v1 files")
def test_catalogue_gaps_are_independent_of_agent():
    folder = Path(os.environ["TWIGGY_DATA"])
    catalogue = load(folder)
    cases = json.loads((folder / "intents.json").read_text(encoding="utf-8-sig"))
    for case in cases:
        city = case["profile"]["city"]
        shops = {s.id: s for s in catalogue.restaurants if s.city == city}
        if case["id"] in (5, 15, 29):
            name = "paneer biryani" if case["id"] == 5 else "chicken biryani"
            assert not any(name in d.name.casefold() for d in catalogue.dishes if d.restaurant in shops)
        elif case["id"] == 6:
            assert not any(s.name.casefold() == "spice house 7" for s in shops.values())
        elif case["id"] in (20, 34):
            assert not any("Desserts" in s.cuisines for s in shops.values())
