import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from tests.fixtures import dish, point, shop
from twiggy.catalog import Catalog
from twiggy.identity import create_app


@pytest.fixture
def api(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'pages.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    items = [dict(dish, id=f"d{i:03}", prep=1 if i == 500 else 10) for i in range(501)]
    Catalog(restaurants=[shop], dishes=items).seed(create_engine(url))
    with TestClient(create_app()) as client:
        data = dict(city="Bengaluru", diet="veg", budget=500, allergens=[])
        token = client.post("/api/eval/token", json=data).json()["token"]
        client.headers["Authorization"] = "Bearer " + token
        yield client


def test_keyset_and_compression(api):
    url = "/api/search_restaurants"
    query = {"destination": point}
    first = api.post(url, json=query, headers={"Accept-Encoding": "br"})
    assert first.headers["content-encoding"] == "br"
    assert first.headers["vary"] == "Accept-Encoding"
    assert len(first.json()[0]["menu"]) == 500
    plain = api.post(url, json=query, headers={"Accept-Encoding": "br;q=0, gzip"})
    assert "content-encoding" not in plain.headers
    assert plain.content == first.content
    after = dict(query, cursor=first.headers["x-next-cursor"])
    final = api.post(url, json=after)
    assert "x-next-cursor" not in final.headers
    assert [d["id"] for d in final.json()[0]["menu"]] == ["d500"]
    for bad in (dict(query, cursor="bad"), dict(after, max_price=50),
                dict(query, page_size=0), dict(query, page_size=501)):
        assert api.post(url, json=bad).status_code == 422


def test_genie_selects_fastest_on_last_page(api):
    response = api.post("/api/genie", json=dict(message="order rice", destination=point),
                        headers={"Accept-Encoding": "br"})
    assert "content-encoding" not in response.headers
    events = [json.loads(line) for line in response.text.splitlines()]
    calls = [e["data"] for e in events if e["event"] == "tool"]
    assert calls.count("search_restaurants") == 2
    assert "place_order" not in calls
    assert api.post("/api/view_cart").json()["items"][0]["id"] == "d500"
