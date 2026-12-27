"""Independent IST time-of-day and optional city-level weather recommendation signals.

Ranks only already-eligible catalogue items and never relaxes diet, allergen, budget,
or restaurant-availability rules. Sends only the city name to any configured weather
provider (never street coordinates, user credentials, or profile preferences).
"""
import asyncio
from datetime import datetime, timedelta, timezone
import os
import re
import time
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field, SecretStr, ValidationError

from twiggy.catalog import Dish, Model

__all__ = [
    "ContextualSignal",
    "RecommendationBundle",
    "WeatherConfig",
    "WeatherProvider",
    "WeatherResult",
    "WeatherSnapshot",
    "meal_slot_for",
    "recommend_from_eligible",
]

IST = timezone(timedelta(hours=5, minutes=30))
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_MEAL_KEYWORDS = {
    "breakfast": {"dosa", "idli", "upma", "poha", "vada", "pongal", "paratha", "uttapam", "coffee", "chai", "tea"},
    "lunch": {"biryani", "thali", "rice", "pulao", "curry", "paneer", "dal", "roti", "meal", "bowl", "masala"},
    "snacks": {"samosa", "chaat", "puri", "bhaji", "vada", "momos", "sandwich", "pakora", "coffee", "chai", "tea", "juice"},
    "dinner": {"biryani", "curry", "paneer", "roti", "naan", "noodles", "pasta", "rice", "thali", "dosa", "pizza", "burger", "masala"},
}

_WEATHER_KEYWORDS = {
    "rain": {"soup", "chai", "tea", "coffee", "pakora", "samosa", "bhaji", "momos", "biryani", "masala"},
    "hot": {"cold", "iced", "lassi", "juice", "shake", "buttermilk", "soda", "lime", "mojito", "cooler", "salad", "ice"},
    "cold": {"soup", "chai", "tea", "coffee", "paratha", "curry", "biryani", "masala", "halwa"},
}

_WEATHER_AVOID = {
    "cold": {"ice", "iced", "cold", "chilled", "soda", "mojito", "cooler"},
    "hot": {"soup"},
}


class WeatherSnapshot(Model):
    city: str = Field(max_length=60)
    condition: Literal["rain", "hot", "cold", "mild"]
    temp_c: float = Field(ge=-30.0, le=60.0)
    observed_at: int = Field(gt=0)


class WeatherResult(Model):
    snapshot: WeatherSnapshot | None = None
    status: Literal["ok", "unconfigured", "unavailable", "stale", "insecure_url"]
    reason: str | None = None


class WeatherConfig(Model):
    url: str | None = None
    api_key: SecretStr | None = None
    timeout: float = Field(2.5, gt=0, le=10.0)
    ttl: int = Field(900, ge=0, le=3600)
    max_age: int = Field(1800, ge=60, le=7200)

    @classmethod
    def from_env(cls):
        raw_url = (os.getenv("GENIE_WEATHER_URL") or "").strip() or None
        raw_key = (os.getenv("GENIE_WEATHER_KEY") or "").strip()
        try:
            timeout = float(os.getenv("GENIE_WEATHER_TIMEOUT", "2.5"))
        except ValueError:
            timeout = 2.5
        try:
            ttl = int(os.getenv("GENIE_WEATHER_TTL", "900"))
        except ValueError:
            ttl = 900
        try:
            max_age = int(os.getenv("GENIE_WEATHER_MAX_AGE", "1800"))
        except ValueError:
            max_age = 1800
        return cls(
            url=raw_url,
            api_key=SecretStr(raw_key) if raw_key else None,
            timeout=max(0.05, min(10.0, timeout)),
            ttl=max(0, min(3600, ttl)),
            max_age=max(60, min(7200, max_age)),
        )

    def validate_transport(self):
        if not self.url:
            return "unconfigured"
        try:
            parts = urlsplit(self.url)
        except ValueError:
            return "unavailable"
        host = (parts.hostname or "").casefold()
        if parts.scheme not in {"http", "https"} or not host or parts.username or parts.query or parts.fragment:
            return "unavailable"
        if parts.scheme == "http" and host not in _LOCAL_HOSTS:
            return "insecure_url"
        return None


class WeatherProvider:
    """City-level weather client with caching, staleness checks, and zero PII leakage."""

    def __init__(self, config=None):
        self.config = config or WeatherConfig.from_env()
        self._cache = {}

    async def fetch_city_weather(self, city, now=None):
        ts = int(time.time()) if now is None else int(now)
        issue = self.config.validate_transport()
        if issue is not None:
            return WeatherResult(status=issue, reason=issue)

        key = city.strip().casefold()
        if key not in {"bengaluru", "chennai", "delhi", "hyderabad", "mumbai", "pune"}:
            return WeatherResult(status="unavailable", reason="unknown_city")
        cached = self._cache.get(key)
        if cached and cached[0] > ts:
            snap = cached[1]
            if ts - snap.observed_at <= self.config.max_age and snap.observed_at <= ts + 300:
                return WeatherResult(snapshot=snap, status="ok")

        headers = {}
        if self.config.api_key is not None:
            headers["Authorization"] = "Bearer " + self.config.api_key.get_secret_value()
        try:
            async with asyncio.timeout(self.config.timeout):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(self.config.timeout, connect=min(self.config.timeout, 2.0)),
                    trust_env=False,
                ) as client:
                    # Strictly send city name only; never send coordinates, address, or user profile.
                    resp = await client.get(self.config.url, params={"city": city.strip()}, headers=headers)
                    resp.raise_for_status()
                    snap = WeatherSnapshot.model_validate(resp.json())
        except (ValidationError, ValueError, TypeError, TimeoutError, httpx.InvalidURL,
                httpx.HTTPError, RecursionError):
            return WeatherResult(status="unavailable", reason="provider_error")

        if snap.city.casefold() != key:
            return WeatherResult(status="unavailable", reason="city_mismatch")
        if ts - snap.observed_at > self.config.max_age or snap.observed_at > ts + 300:
            return WeatherResult(status="stale", reason="expired_observation")

        if self.config.ttl > 0:
            self._cache[key] = (ts + self.config.ttl, snap)
        return WeatherResult(snapshot=snap, status="ok")


class ContextualSignal(Model):
    dish_id: str
    dish_name: str
    venue_name: str
    meal_slot: Literal["breakfast", "lunch", "snacks", "dinner"]
    time_score: float = Field(0.0, ge=0.0)
    weather_score: float = Field(0.0, ge=0.0)
    total_boost: float = Field(0.0, ge=0.0)
    reasons: list[str] = Field(default_factory=list)


class RecommendationBundle(Model):
    meal_slot: Literal["breakfast", "lunch", "snacks", "dinner"]
    opt_out: bool = False
    weather_status: str = "unconfigured"
    weather_condition: str | None = None
    signals: dict[str, ContextualSignal] = Field(default_factory=dict)
    items: list[ContextualSignal] = Field(default_factory=list)


def meal_slot_for(now=None):
    """Map Unix timestamp (seconds) to deterministic IST meal window."""
    ts = int(time.time()) if now is None else int(now)
    hour = datetime.fromtimestamp(ts, IST).hour
    if 5 <= hour < 11:
        return "breakfast"
    if 11 <= hour < 16:
        return "lunch"
    if 16 <= hour < 19:
        return "snacks"
    return "dinner"


def _tokens(text):
    return set(re.findall(r"[a-z0-9]+", text.casefold()))


def _is_still_eligible(row, profile, max_budget):
    if profile is not None:
        food = Dish(**{k: v for k, v in row.items() if k != "eta"})
        if not food.allowed(profile):
            return False
    if max_budget is not None and row["price"] > max_budget:
        return False
    return True


def recommend_from_eligible(
    candidates,
    *,
    now=None,
    weather=None,
    profile=None,
    max_budget=None,
    opt_out=False,
    limit=3,
):
    """Compute structured contextual signals & recommendations over already-eligible dishes."""
    ts = int(time.time()) if now is None else int(now)
    slot = meal_slot_for(ts)
    if opt_out:
        return RecommendationBundle(
            meal_slot=slot,
            opt_out=True,
            weather_status="disabled",
        )

    active_weather = None
    weather_status = weather.status if weather is not None else "unconfigured"
    if weather is not None and weather.status == "ok" and weather.snapshot is not None:
        snap = weather.snapshot
        if ts - snap.observed_at <= 1800 and snap.observed_at <= ts + 300:
            active_weather = snap
        else:
            weather_status = "stale"

    meal_words = _MEAL_KEYWORDS[slot]
    weather_words = _WEATHER_KEYWORDS.get(active_weather.condition, set()) if active_weather else set()
    avoid_words = _WEATHER_AVOID.get(active_weather.condition, set()) if active_weather else set()

    signals = {}
    ranked = []
    for row, venue_name in candidates:
        if not _is_still_eligible(row, profile, max_budget):
            continue
        words = _tokens(row["name"])
        reasons = []

        meal_hits = len(words & meal_words)
        time_score = round(min(1.0, 0.5 + 0.25 * (meal_hits - 1)), 2) if meal_hits else 0.0
        if time_score:
            reasons.append(f"ist_{slot}")

        weather_score = 0.0
        if active_weather and not (words & avoid_words):
            weather_hits = len(words & weather_words)
            if weather_hits:
                weather_score = round(min(0.6, 0.4 + 0.1 * (weather_hits - 1)), 2)
                reasons.append(f"weather_{active_weather.condition}")

        total_boost = round(time_score + weather_score, 2)
        sig = ContextualSignal(
            dish_id=row["id"],
            dish_name=row["name"],
            venue_name=venue_name,
            meal_slot=slot,
            time_score=time_score,
            weather_score=weather_score,
            total_boost=total_boost,
            reasons=reasons,
        )
        signals[row["id"]] = sig
        if total_boost > 0:
            ranked.append((sig, row.get("eta", 999), row["price"], row["id"]))

    ranked.sort(key=lambda item: (-item[0].total_boost, item[1], item[2], item[3]))
    return RecommendationBundle(
        meal_slot=slot,
        opt_out=False,
        weather_status=weather_status,
        weather_condition=active_weather.condition if active_weather else None,
        signals=signals,
        items=[item[0] for item in ranked[:limit]],
    )
