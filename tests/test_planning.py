import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from tests.fixtures import dish, point, shop
from twiggy.catalog import Catalog
from twiggy.identity import create_app


@pytest.fixture
def ask(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'plans.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    for key in ("GENIE_LLM_URL", "GENIE_WEATHER_URL"):
        monkeypatch.delenv(key, raising=False)
    engine = create_engine(url)
    Catalog(restaurants=[shop], dishes=[
        dict(dish, id="rice", spice=1, price=180, rating=4.8),
        dict(dish, id="dosa", name="Dosa", spice=4, prep=5, price=110, rating=4.0),
        dict(dish, id="soup", name="Soup", spice=1, price=90, rating=3.8),
        dict(dish, id="nuts", name="Deluxe Rice", allergens=["peanut"], price=30, rating=5.0),
    ]).seed(engine)
    engine.dispose()
    app = create_app()
    with TestClient(app) as client:
        token = client.post("/api/eval/token", json=dict(city="Bengaluru", diet="veg",
                            allergens=["peanut"], budget=500)).json()["token"]

        def turn(message):
            response = client.post("/api/genie", headers={"Authorization": "Bearer " + token},
                                   json=dict(message=message, destination=point))
            assert response.status_code == 200
            return [json.loads(line) for line in response.text.splitlines()]

        yield turn
    app.state.db_engine.dispose()


def items(events):
    return [(i["id"], i["quantity"]) for i in
            [e["data"] for e in events if e["event"] == "cart"][-1]["items"]]


@pytest.mark.parametrize("query,expected", [
    ("I skipped lunch and have ₹350, nothing too spicy", "rice"),
    ("something light under 200", "soup"),
    ("order the cheapest meal", "soup"),
    ("I'm in a rush", "dosa"),
    ("find the top rated meal", "rice"),
    ("cheapest rice", "rice"),
])
def test_soft_goals_only_rank_eligible_dishes(ask, query, expected):
    assert items(ask(query)) == [(expected, 1)]


def test_or_question_retains_budget_and_allergens(ask):
    reply = ask("order rice or dosa under 150 without milk or soy")
    assert str(reply).count("?") == 1 and "add_to_cart" not in str(reply)
    assert "No eligible match" in str(ask("rice"))
    assert "place_order" not in str(ask("yes"))


def test_failed_new_request_does_not_edit_the_previous_selection(ask):
    assert items(ask("order dosa")) == [("dosa", 1)]
    blocked = str(ask("order rice under 150"))
    assert "₹180" in blocked and "add_to_cart" not in blocked
    assert "add_to_cart" not in str(ask("make it two"))
    assert "place_order" not in str(ask("yes"))
    assert items(ask("view cart")) == [("dosa", 1)]


def test_alternatives_are_opt_in_and_revalidated(ask):
    assert "add_to_cart" not in str(ask("order pizza under 100"))
    offered = str(ask("show alternatives"))
    assert "Soup" in offered and "Rice" not in offered and "add_to_cart" not in offered
    assert items(ask("choose 1")) == [("soup", 1)]
    assert "place_order" not in str(ask("no"))


def test_recommendation_survives_weather_failure_and_waits_for_choice(ask, monkeypatch):
    from twiggy.agent.recommend import WeatherResult

    async def unavailable(self, city):
        assert city == "Bengaluru"
        return WeatherResult(status="unavailable")

    monkeypatch.setattr("twiggy.agent.recommend.WeatherProvider.fetch_city_weather", unavailable)
    options = str(ask("recommend something under 100"))
    assert "Soup" in options and "Rice" not in options and "add_to_cart" not in options
    assert items(ask("choose 1")) == [("soup", 1)]
