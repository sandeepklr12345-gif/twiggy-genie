import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import commerce
from catalog import Catalog
from identity import create_app

point = dict(lat=12.97, lon=77.59)
shop = dict(id="r", name="Cafe", city="Bengaluru", cuisines=["Indian"],
            opens=0, closes=1440, rating=4.5, **point)
dish = dict(id="d", restaurant="r", name="Rice", diet="veg", jain=True,
            allergens=[], price=150, prep=10, spice=3)
sample = Catalog(restaurants=[shop, dict(shop, id="closed", active=False)],
                 dishes=[dish, dict(dish, id="meat", diet="nonveg", jain=False),
                         dict(dish, id="egg", diet="egg", jain=False),
                         dict(dish, id="onion", jain=False),
                         dict(dish, id="nut", allergens=["Peanuts"]),
                         dict(dish, id="x", restaurant="closed")])
profile = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=500)


@pytest.fixture(scope="module")
def seeded_url(tmp_path_factory):
    folder = tmp_path_factory.mktemp("commerce")
    url = os.getenv("EMPTY_TEST_DATABASE_URL", f"sqlite:///{folder / 'test.db'}")
    sample.seed(create_engine(url))
    return url


@pytest.fixture
def api(seeded_url, monkeypatch):
    url = seeded_url
    monkeypatch.setenv("DATABASE_URL", url)
    now = [1800000000]
    monkeypatch.setattr(commerce, "clock", lambda: now[0])
    with TestClient(create_app()) as client:

        def login(**options):
            token = client.post("/api/eval/token", json={**profile, **options}).json()["token"]

            def call(name, body=None, expected=200):
                res = client.post("/api/" + name, json=body or {},
                                  headers={"Authorization": "Bearer " + token})
                assert res.status_code == expected, res.text
                return res.json()
            return call
        yield login, now


def test_search(api):
    call = api[0]()
    query = dict(destination=dict(point, lat=12.98), cuisine="indian", max_eta=14)
    groups = call("search_restaurants", query)
    assert len(groups) == 1
    assert [d["id"] for d in groups[0]["menu"]] == ["d", "onion"]
    assert groups[0]["menu"][0]["eta"] == 14
    for options in [dict(max_price=149), dict(min_rating=4.6), dict(max_eta=13),
                    dict(cuisine="Thai"), dict(min_spice=4)]:
        assert not call("search_restaurants", {**query, **options})
    assert call("get_menu", dict(query, restaurant="r")) == groups


def test_constraints(api):
    call = api[0](diet="jain")
    for key in ["meat", "nut", "onion", "egg"]:
        call("add_to_cart", dict(dish=key, quantity=1), 403)
    call("add_to_cart", dict(dish="x", quantity=1), 409)
    call("add_to_cart", dict(dish="d", quantity=4), 409)
    assert call("view_cart")["total"] == 0
    egg = api[0](diet="eggetarian")
    egg("add_to_cart", dict(dish="egg", quantity=1))
    egg("add_to_cart", dict(dish="meat", quantity=1), 403)


def checkout(call, qty=1):
    call("add_to_cart", dict(dish="d", quantity=qty))
    return dict(confirmation_id=call("preview_order", point)["confirmation_id"])


def test_checkout(api):
    login, now = api
    a, b = login(), login()
    approval = checkout(a)
    assert b("view_cart")["total"] == 0
    b("place_order", approval, 409)
    a("place_order", {}, 422)
    a("add_to_cart", dict(dish="d", quantity=2))
    a("place_order", approval, 409)
    approval = checkout(a)
    now[0] += 300
    a("place_order", approval, 409)
    approval = checkout(a)
    order = dict(order_id=a("place_order", approval)["order_id"])
    a("place_order", approval, 409)
    b("track_order", order, 404)
    b("cancel_order", order, 404)
    assert a("view_cart")["total"] == 0
    for step, status in [(0, "PLACED"), (10, "ACCEPTED"), (10, "PREPARING"),
                         (550, "OUT_FOR_DELIVERY"), (30, "DELIVERED")]:
        now[0] += step
        assert a("track_order", order)["status"] == status
    a("cancel_order", order, 409)


def test_high_value(api):
    call = api[0](budget=3000)
    approval = checkout(call, 14)
    challenge = call("place_order", dict(approval, confirm_high_value=True))
    assert challenge["needs_second_confirmation"]
    call("place_order", approval, 409)
    second = dict(confirmation_id=challenge["confirmation_id"])
    call("place_order", second, 409)
    order = call("place_order", dict(second, confirm_high_value=True))
    assert call("cancel_order", dict(order_id=order["order_id"]))["status"] == "CANCELLED"


def test_race(api):
    call = api[0]()
    approval = checkout(call)

    def attempt(_):
        try:
            return call("place_order", approval)["status"]
        except AssertionError as error:
            assert "Preview again" in str(error)
            return "REJECTED"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, range(2))) == ["PLACED", "REJECTED"]
