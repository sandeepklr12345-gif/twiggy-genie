"""Import the original assessment JSON into an empty catalogue."""
import argparse
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine

from twiggy.catalog import Catalog, Dish, Restaurant

CITIES = {"Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"}
ALLERGENS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}


def minutes(value):
    parsed = datetime.strptime(value, "%H:%M")
    return parsed.hour * 60 + parsed.minute


def load(folder, live_hours=False):
    def read(name):
        return json.loads((folder / name).read_text(encoding="utf-8-sig"))

    shops = []
    for r in read("restaurants.json"):
        start, end = map(minutes, r["open_hours"].split("-"))
        # Allowlist catalogue fields. Free-form descriptions never enter storage.
        shops.append(Restaurant(id=r["id"], name=r["name"], city=r["city"],
                                cuisines=[r["cuisine"]], lat=r["lat"], lon=r["lng"],
                                rating=r["rating"], price_band=r["price_band"],
                                opens=start, closes=end, active=r["is_open"],
                                snapshot=not live_hours))
    menu = []
    for d in read("dishes.json"):
        if not 0 <= d["spice_level"] <= 5 or set(d["allergens"]) - ALLERGENS:
            raise ValueError(f"Unexpected dish metadata for {d['id']}")
        menu.append(Dish(id=d["id"], restaurant=d["restaurant_id"], name=d["name"],
                         diet=d["veg_type"], jain=d["jain_friendly"], rating=d["rating"],
                         allergens=d["allergens"], price=d["price"], prep=d["prep_minutes"],
                         spice=d["spice_level"]))
    data = Catalog(restaurants=shops, dishes=menu)
    if Counter(r.city for r in shops) != {city: 20 for city in CITIES}:
        raise ValueError("Expected 20 restaurants in each v1 city")
    if Counter(d.restaurant for d in menu) != {f"R{i:03}": 25 for i in range(1, 121)}:
        raise ValueError("Expected 25 dishes per v1 restaurant")
    if {d.id for d in menu} != {f"D{i:04}" for i in range(1, 3001)}:
        raise ValueError("Unexpected dish IDs")
    intents = read("intents.json")
    if len(intents) != 40 or {i["id"] for i in intents} != set(range(1, 41)):
        raise ValueError("Expected all 40 evaluation intents")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--live-hours", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    dataset = load(args.folder, args.live_hours)
    print("Validated 120 restaurants, 3000 dishes, 40 intent IDs")
    if not args.check_only:
        dataset.seed(create_engine(os.environ["DATABASE_URL"], hide_parameters=True))
        print("Imported catalogue")
