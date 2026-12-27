from datetime import datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError

from twiggy.catalog import Catalog, dishes, restaurants
from tests.fixtures import sample


def test_hours():
    shop = sample.restaurants[0].model_copy(update={"opens": 1320, "closes": 120})
    for hour, expected in [(21, False), (22, True), (0, True), (2, False)]:
        instant = datetime.fromisoformat(f"2026-12-27T{hour:02}:00:00+05:30")
        assert shop.available(instant.timestamp()) == expected


def test_invalid_catalog():
    for key, bad in [("restaurant", "unknown"), ("price", -1), ("allergens", None)]:
        raw = sample.model_dump()
        raw["dishes"][0][key] = bad
        with pytest.raises(ValidationError):
            Catalog.model_validate(raw)


def test_seed_rollback():
    engine = create_engine("sqlite://")
    sample.seed(engine)
    raw = sample.model_dump()
    raw["restaurants"].insert(0, dict(raw["restaurants"][0], id="new"))
    with pytest.raises(IntegrityError):
        Catalog.model_validate(raw).seed(engine)
    with engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(restaurants)) == 2
        assert db.scalar(select(func.count()).select_from(dishes)) == 6
