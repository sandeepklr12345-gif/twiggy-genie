"""Isolated tests for Phase 17 multi-city Genie UI and preference coordinates."""
import json
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from scripts.seed_v1 import load
from tests.fixtures import dish, shop
from twiggy.catalog import Catalog
from twiggy.identity import create_app


def extract_cities_from_js():
    source = (Path(__file__).resolve().parent.parent / "twiggy" / "web" / "genie.js").read_text(encoding="utf-8")
    match = re.search(r"const CITIES = (\{.*?\});", source, re.DOTALL)
    assert match, "Expected CITIES map in genie.js"
    body = re.sub(r"(\w+):", r'"\1":', match.group(1))
    body = re.sub(r",\s*\}", "}", body)
    return json.loads(body)


def test_genie_page_exposes_all_six_cities_and_csp(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'ui.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    create_engine(url).dispose()
    with TestClient(create_app()) as client:
        page = client.get("/genie")
        assert page.status_code == 200
        cities = extract_cities_from_js()
        assert set(cities) == {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"}
        for name in cities:
            assert f'<option value="{name}">{name}</option>' in page.text
        assert 'id="city"' in page.text and 'id="point-label"' in page.text
        assert "city:'Bengaluru'" not in page.text
        assert "unsafe-inline" not in page.headers["Content-Security-Policy"]


def test_multi_city_token_and_unavailable_city_guardrail(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'cities.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    cities = extract_cities_from_js()
    Catalog(restaurants=[
        dict(shop, id="blr", name="BLR Spot", city="Bengaluru", **cities["Bengaluru"]),
        dict(shop, id="bom", name="BOM Spot", city="Mumbai", **cities["Mumbai"]),
    ], dishes=[
        dict(dish, id="d_blr", restaurant="blr", name="Idli", price=120),
        dict(dish, id="d_bom", restaurant="bom", name="Vada Pav", price=90),
    ]).seed(create_engine(url))

    with TestClient(create_app()) as client:
        bom_tok = client.post("/api/eval/token", json=dict(
            city="Mumbai", diet="veg", allergens=["peanut"], budget=500
        )).json()["token"]
        bom_reply = client.post(
            "/api/genie",
            headers={"Authorization": "Bearer " + bom_tok},
            json=dict(message="order vegetarian food", destination=cities["Mumbai"]),
        ).text
        assert "BOM Spot" in bom_reply and "BLR Spot" not in bom_reply
        assert '"event": "approval"' in bom_reply

        # Unsupported city returns no match and never modifies cart or places order
        bad_tok = client.post("/api/eval/token", json=dict(
            city="Kolkata", diet="veg", allergens=[], budget=500
        )).json()["token"]
        bad_reply = client.post(
            "/api/genie",
            headers={"Authorization": "Bearer " + bad_tok},
            json=dict(message="order vegetarian food", destination={"lat": 22.5726, "lon": 88.3639}),
        ).text
        assert "No eligible match" in bad_reply
        assert '"event": "placed"' not in bad_reply


@pytest.mark.skipif(not os.getenv("TWIGGY_DATA"), reason="Requires original v1 files")
def test_all_six_v1_cities_order_with_ui_coordinates(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'v1_cities.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    load(Path(os.environ["TWIGGY_DATA"])).seed(create_engine(url))
    cities = extract_cities_from_js()

    with TestClient(create_app()) as client:
        for city, coords in cities.items():
            tok = client.post("/api/eval/token", json=dict(
                city=city, diet="veg", allergens=["peanut"], budget=500
            )).json()["token"]
            reply = client.post(
                "/api/genie",
                headers={"Authorization": "Bearer " + tok},
                json=dict(message="order vegetarian food", destination=coords),
            ).text
            assert '"event": "approval"' in reply and "Reply yes" in reply, f"{city}: {reply}"
