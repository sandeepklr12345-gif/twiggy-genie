"""Tests for Phase 12B independent contextual recommendation component."""
import asyncio
from datetime import datetime
import json
import os
from pathlib import Path

import httpx
import pytest

from scripts.seed_v1 import load

from twiggy.agent.recommend import (
    IST,
    WeatherConfig,
    WeatherProvider,
    WeatherResult,
    WeatherSnapshot,
    meal_slot_for,
    recommend_from_eligible,
)


def ist_ts(year, month, day, hour, minute):
    return int(datetime(year, month, day, hour, minute, tzinfo=IST).timestamp())


def test_ist_time_boundaries_deterministic():
    assert meal_slot_for(ist_ts(2026, 12, 27, 4, 59)) == "dinner"
    assert meal_slot_for(ist_ts(2026, 12, 27, 5, 0)) == "breakfast"
    assert meal_slot_for(ist_ts(2026, 12, 27, 10, 59)) == "breakfast"
    assert meal_slot_for(ist_ts(2026, 12, 27, 11, 0)) == "lunch"
    assert meal_slot_for(ist_ts(2026, 12, 27, 15, 59)) == "lunch"
    assert meal_slot_for(ist_ts(2026, 12, 27, 16, 0)) == "snacks"
    assert meal_slot_for(ist_ts(2026, 12, 27, 18, 59)) == "snacks"
    assert meal_slot_for(ist_ts(2026, 12, 27, 19, 0)) == "dinner"
    assert meal_slot_for(ist_ts(2026, 12, 27, 0, 0)) == "dinner"


def test_weather_privacy_missing_stale_and_offline_fallback(monkeypatch):
    now = ist_ts(2026, 12, 27, 17, 0)  # snacks window

    # 1. Unconfigured weather gracefully falls back without failing
    monkeypatch.delenv("GENIE_WEATHER_URL", raising=False)
    unconf = asyncio.run(WeatherProvider().fetch_city_weather("Bengaluru", now=now))
    assert unconf.status == "unconfigured" and unconf.snapshot is None

    # 2. Fresh weather request sends ONLY city name (no street coordinates, address, or profile)
    monkeypatch.setenv("GENIE_WEATHER_URL", "https://weather.invalid/v1/current")

    async def valid_weather(client, url, **kwargs):
        assert kwargs.get("params") == {"city": "Bengaluru"}
        serialized = json.dumps(kwargs)
        for forbidden in ("lat", "lon", "address", "peanut", "veg", "budget", "bearer"):
            assert forbidden not in serialized.casefold()
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"city": "Bengaluru", "condition": "rain", "temp_c": 21.5, "observed_at": now - 120},
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", valid_weather)
    ok = asyncio.run(WeatherProvider().fetch_city_weather("Bengaluru", now=now))
    assert ok.status == "ok" and ok.snapshot.condition == "rain"

    # 3. Stale weather (>30 min old) is rejected rather than fabricated
    async def stale_weather(client, url, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"city": "Bengaluru", "condition": "hot", "temp_c": 36.0, "observed_at": now - 3600},
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", stale_weather)
    stale = asyncio.run(WeatherProvider().fetch_city_weather("Bengaluru", now=now))
    assert stale.status == "stale" and stale.snapshot is None

    # 4. Network/provider error degrades cleanly
    async def broken_weather(client, url, **kwargs):
        raise httpx.ConnectError("down", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", broken_weather)
    err = asyncio.run(WeatherProvider().fetch_city_weather("Bengaluru", now=now))
    assert err.status == "unavailable" and err.snapshot is None

    # 5. Insecure cleartext non-local URL rejected without network call
    cfg = WeatherConfig(url="http://weather.example.com/current")
    insecure = asyncio.run(WeatherProvider(cfg).fetch_city_weather("Bengaluru", now=now))
    assert insecure.status == "insecure_url"


def test_recommendations_never_relax_safety_and_avoid_irrelevant_items():
    now_morning = ist_ts(2026, 12, 27, 8, 30)  # breakfast
    profile = {"diet": "veg", "allergens": ["peanut"]}
    candidates = [
        ({"id": "dosa_nut", "restaurant": "r", "name": "Peanut Masala Dosa", "diet": "veg",
          "jain": False, "allergens": ["peanut"], "price": 120, "prep": 10, "spice": 2, "eta": 15}, "Cafe"),
        ({"id": "meat_dosa", "restaurant": "r", "name": "Chicken Keema Dosa", "diet": "nonveg",
          "jain": False, "allergens": [], "price": 180, "prep": 10, "spice": 3, "eta": 15}, "Cafe"),
        ({"id": "costly_idli", "restaurant": "r", "name": "Gold Idli Platter", "diet": "veg",
          "jain": True, "allergens": [], "price": 600, "prep": 10, "spice": 1, "eta": 12}, "Cafe"),
        ({"id": "idli", "restaurant": "r", "name": "Steamed Idli", "diet": "veg",
          "jain": True, "allergens": [], "price": 80, "prep": 10, "spice": 1, "eta": 12}, "Cafe"),
        ({"id": "ice", "restaurant": "r", "name": "Vanilla Ice Cream", "diet": "veg",
          "jain": True, "allergens": [], "price": 90, "prep": 5, "spice": 0, "eta": 10}, "Cafe"),
    ]

    cold_weather = WeatherResult(
        snapshot=WeatherSnapshot(city="Bengaluru", condition="cold", temp_c=13.0, observed_at=now_morning - 60),
        status="ok",
    )
    bundle = recommend_from_eligible(
        candidates, now=now_morning, weather=cold_weather, profile=profile, max_budget=300
    )
    # Unsafe (peanut/nonveg) and over-budget items are strictly excluded
    assert set(bundle.signals) == {"idli", "ice"}
    # Irrelevant off-slot / cold-weather-unfriendly Vanilla Ice Cream is omitted from top picks
    assert [item.dish_id for item in bundle.items] == ["idli"]
    assert bundle.items[0].reasons == ["ist_breakfast"]

    # Opt-out suppresses contextual ranking completely
    opted_out = recommend_from_eligible(candidates, now=now_morning, weather=cold_weather, opt_out=True)
    assert opted_out.opt_out is True and opted_out.items == [] and opted_out.signals == {}

    # Cold weather + snacks prefers hot chai over cold ice cream; stale morning weather is ignored
    now_evening = ist_ts(2026, 12, 27, 17, 30)
    snack_candidates = [
        ({"id": "chai", "restaurant": "r", "name": "Masala Chai", "diet": "veg",
          "jain": True, "allergens": [], "price": 40, "prep": 5, "spice": 1, "eta": 10}, "Cafe"),
        ({"id": "ice", "restaurant": "r", "name": "Vanilla Ice Cream", "diet": "veg",
          "jain": True, "allergens": [], "price": 90, "prep": 5, "spice": 0, "eta": 10}, "Cafe"),
    ]
    stale_snacks = recommend_from_eligible(snack_candidates, now=now_evening, weather=cold_weather, profile=profile)
    assert stale_snacks.weather_status == "stale" and stale_snacks.weather_condition is None

    evening_cold = WeatherResult(
        snapshot=WeatherSnapshot(city="Bengaluru", condition="cold", temp_c=13.0, observed_at=now_evening - 60),
        status="ok",
    )
    snacks = recommend_from_eligible(snack_candidates, now=now_evening, weather=evening_cold, profile=profile)
    assert [item.dish_id for item in snacks.items] == ["chai"]
    assert snacks.items[0].reasons == ["ist_snacks", "weather_cold"]


@pytest.mark.skipif(not os.getenv("TWIGGY_DATA"), reason="Requires original v1 files")
def test_recommendations_only_use_real_v1_catalogue_items():
    cat = load(Path(os.environ["TWIGGY_DATA"]))
    shops = {r.id: r for r in cat.restaurants if r.city == "Bengaluru"}
    candidates = [
        ({**d.model_dump(), "eta": 15}, shops[d.restaurant].name)
        for d in cat.dishes if d.restaurant in shops
    ]
    profile = {"diet": "veg", "allergens": ["peanut"]}
    bundle = recommend_from_eligible(
        candidates, now=ist_ts(2026, 12, 27, 8, 30), profile=profile, max_budget=400, limit=5
    )
    valid_ids = {d.id for d in cat.dishes}
    assert bundle.items and all(item.dish_id in valid_ids for item in bundle.items)
    assert all(d.price <= 400 and d.diet == "veg" and "peanut" not in d.allergens
               for d in cat.dishes if d.id in {item.dish_id for item in bundle.items})
