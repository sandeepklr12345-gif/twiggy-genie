"""Validated internal catalogue. Amounts are whole INR, hours are minutes in IST."""
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import JSON, Column, ForeignKey, MetaData, String, Table, create_engine

schema = MetaData()
restaurants = Table("restaurants", schema, Column("id", String, primary_key=True),
                    Column("data", JSON, nullable=False))
dishes = Table("dishes", schema, Column("id", String, primary_key=True),
               Column("restaurant", ForeignKey("restaurants.id"), index=True, nullable=False),
               Column("data", JSON, nullable=False))


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True,
                              str_min_length=1, allow_inf_nan=False)


class Point(Model):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class Restaurant(Point):
    id: str
    name: str
    city: str
    cuisines: list[str]
    rating: float = Field(ge=0, le=5)
    opens: int = Field(ge=0, lt=1440)
    closes: int = Field(ge=0, le=1440)
    active: bool = True
    snapshot: bool = False
    price_band: int | None = Field(None, ge=1, le=4)

    def available(self, now):
        if self.snapshot:
            return self.active
        local = datetime.fromtimestamp(now, timezone(timedelta(hours=5, minutes=30)))
        minute = local.hour * 60 + local.minute
        if self.opens > self.closes:
            return self.active and (minute >= self.opens or minute < self.closes)
        return self.active and self.opens <= minute < self.closes

    def travel(self, destination):
        a, b = map(math.radians, (self.lat, destination.lat))
        delta = math.radians(destination.lon - self.lon)
        h = math.sin((a-b)/2)**2 + math.cos(a)*math.cos(b)*math.sin(delta/2)**2
        km = 12742 * math.asin(math.sqrt(min(1, h)))
        return math.ceil(km * 60 / 20)


class Dish(Model):
    id: str
    restaurant: str
    name: str
    diet: Literal["veg", "egg", "nonveg"]
    jain: bool
    allergens: list[str]
    price: int = Field(gt=0)
    prep: int = Field(gt=0)
    rating: float | None = Field(None, ge=0, le=5)
    spice: int = Field(ge=0, le=5)

    def allowed(self, profile):
        diets = {"jain": self.jain and self.diet == "veg", "veg": self.diet == "veg",
                 "eggetarian": self.diet != "nonveg", "nonveg": True}
        def tags(values):
            aliases = {"milk": "dairy", "groundnut": "peanut", "soya": "soy",
                       "treenut": "tree_nut", "prawn": "shellfish", "shrimp": "shellfish"}
            result = set()
            for value in values:
                tag = value.strip().casefold().replace("-", "_").replace(" ", "_").removesuffix("s")
                if tag == "nut":
                    result.update({"peanut", "tree_nut"})
                result.add(aliases.get(tag, tag))
            return result
        return diets[profile["diet"]] and not tags(self.allergens) & tags(profile["allergens"])


class Catalog(Model):
    restaurants: list[Restaurant] = Field(min_length=1)
    dishes: list[Dish] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_ids(self):
        ids = {r.id for r in self.restaurants}
        if len(ids) != len(self.restaurants) or len({d.id for d in self.dishes}) != len(self.dishes):
            raise ValueError("Duplicate catalogue ID")
        if any(d.restaurant not in ids for d in self.dishes):
            raise ValueError("Unknown restaurant")
        return self

    def seed(self, engine):
        with engine.begin() as db:
            schema.create_all(db, tables=[restaurants, dishes])
            self.insert_into(db)

    def insert_into(self, db):
        db.execute(restaurants.insert(), [dict(id=r.id, data=r.model_dump()) for r in self.restaurants])
        db.execute(dishes.insert(), [dict(id=d.id, restaurant=d.restaurant, data=d.model_dump())
                                     for d in self.dishes])


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as src:
        catalog = Catalog.model_validate(json.load(src))
    catalog.seed(create_engine(os.environ["DATABASE_URL"], hide_parameters=True))
