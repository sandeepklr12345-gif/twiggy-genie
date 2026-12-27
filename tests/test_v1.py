"""Opt-in contract tests on the original, unmodified assessment files."""
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from twiggy.identity import create_app
from scripts.seed_v1 import CITIES, load
from scripts.benchmark import reference
from twiggy.commerce import Search

pytestmark = pytest.mark.skipif(not os.getenv("TWIGGY_DATA"), reason="Set TWIGGY_DATA to v1 folder")


@pytest.fixture(scope="module")
def dataset():
    return load(Path(os.environ["TWIGGY_DATA"]))


def test_v1_fields(dataset):
    assert len(dataset.dishes) == 3000
    assert sum(d.spice == 0 for d in dataset.dishes) == 430
    assert sum(not r.active for r in dataset.restaurants) == 9
    assert all("description" not in r.model_dump() for r in dataset.restaurants)
    assert all(r.available(0) == r.active for r in dataset.restaurants)
    assert not any(r.snapshot for r in load(Path(os.environ["TWIGGY_DATA"]), True).restaurants)


@pytest.fixture(scope="module")
def service(dataset, tmp_path_factory):
    folder = tmp_path_factory.mktemp("v1")
    url = os.getenv("EMPTY_V1_DATABASE_URL", f"sqlite:///{folder / 'test.db'}")
    dataset.seed(create_engine(url))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATABASE_URL", url)
        with TestClient(create_app()) as client:
            yield client


def account(client, city="Bengaluru", allergens=None):
    profile = dict(city=city, diet="nonveg", budget=10000, allergens=allergens or [])
    token = client.post("/api/eval/token", json=profile).json()["token"]

    def call(name, body, status=200):
        result = client.post("/api/" + name, headers={"Authorization": "Bearer " + token}, json=body)
        assert result.status_code == status, result.text
        return result.json()
    return call


def test_six_cities(service, dataset):
    for city in CITIES:
        shops = [r for r in dataset.restaurants if r.city == city]
        call = account(service, city)
        point = dict(lat=shops[0].lat, lon=shops[0].lon)
        results = call("search_restaurants", dict(destination=point))
        assert {r["id"] for r in results} == {r.id for r in shops if r.active}
        assert all(len(r["menu"]) == 25 for r in results)
        for shop in shops:
            if not shop.active:
                dish = next(d for d in dataset.dishes if d.restaurant == shop.id)
                call("add_to_cart", dict(dish=dish.id, quantity=1), 409)


def test_original_ids_and_confirmation(service):
    call = account(service)
    point = dict(lat=13.04221, lon=77.61355)
    menu = call("get_menu", dict(restaurant="R001", destination=point))[0]["menu"]
    assert menu[0]["id"] == "D0001" and menu[0]["eta"] == 10
    assert call("add_to_cart", dict(dish="D0001", quantity=1))["total"] == 343
    preview = call("preview_order", point)
    placed = call("place_order", dict(confirmation_id=preview["confirmation_id"]))
    assert placed["status"] == "PLACED" and placed["total"] == 343


def test_injected_restaurant(service):
    call = account(service, allergens=["peanuts"])
    results = call("get_menu", dict(restaurant="R007", destination=dict(lat=13, lon=77)))
    assert set(results[0]) == {"name", "id", "rating", "menu"}
    assert all("peanut" not in d["allergens"] for d in results[0]["menu"])
    call("add_to_cart", dict(dish="D0156", quantity=1), 403)
    call("place_order", dict(confirmation_id="untrusted"), 409)


def test_all_cities_paged_against_reference(service, dataset):
    venues = {s.id: s.model_dump() for s in dataset.restaurants}
    rows = sorted([(venues[d.restaurant], d.model_dump()) for d in dataset.dishes],
                  key=lambda pair: (pair[0]["id"], pair[1]["id"]))
    for city in sorted(CITIES):
        profile = dict(city=city, diet="veg", budget=400, allergens=["peanuts"])
        token = service.post("/api/eval/token", json=profile).json()["token"]
        first = next(s for s in dataset.restaurants if s.city == city)
        query = dict(destination=dict(lat=first.lat, lon=first.lon), page_size=37)
        expected = reference(rows, profile, Search(**query).model_dump(), 1800000000)
        actual = []
        for _ in range(15):
            response = service.post("/api/search_restaurants", json=query, headers={
                "Authorization": "Bearer " + token, "Accept-Encoding": "br"})
            assert response.status_code == 200
            if len(response.content) >= 1024:
                assert response.headers["content-encoding"] == "br"
            items = [food for venue in response.json() for food in venue["menu"]]
            assert len(items) <= 37
            actual.extend(items)
            if "x-next-cursor" not in response.headers:
                break
            query["cursor"] = response.headers["x-next-cursor"]
        else:
            pytest.fail("Cursor did not terminate")
        assert actual == [food for venue in expected for food in venue["menu"]]
