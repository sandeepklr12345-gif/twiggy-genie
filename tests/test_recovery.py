import os

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select

from twiggy.catalog import dishes, schema
from twiggy.identity import create_app, users
from scripts.recovery import backup, restore
from tests.fixtures import sample, point


def drill(tmp_path, monkeypatch, source, target):
    monkeypatch.setenv("DATABASE_URL", source)
    sample.seed(create_engine(source))
    app = create_app()
    with TestClient(app) as api:
        profile = dict(diet="veg", city="Bengaluru", budget=500, allergens=["peanut"])
        token = api.post("/api/eval/token", json=profile).json()["token"]
        api.headers["Authorization"] = "Bearer " + token
        assert api.post("/api/add_to_cart", json=dict(dish="d", quantity=2)).status_code == 200
        key = api.post("/api/preview_order", json=point).json()["confirmation_id"]
        order = api.post("/api/place_order", json=dict(confirmation_id=key)).json()
    app.state.db_engine.dispose()
    secret = Fernet.generate_key()
    archive = backup(source, tmp_path, secret)
    with pytest.raises(InvalidToken):
        restore(archive, target, Fernet.generate_key())
    restore(archive, target, secret)
    engine = create_engine(target)
    with engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(dishes)) == len(sample.dishes)
        assert db.scalar(select(func.count()).select_from(users)) == 1
        orders = schema.tables["orders"]
        assert db.scalar(select(orders.c.data).where(orders.c.id == order["order_id"]))["total"] == 300
    engine.dispose()
    with pytest.raises((ValueError, FileExistsError)):
        restore(archive, target, secret)


def test_sqlite_drill(tmp_path, monkeypatch):
    drill(tmp_path, monkeypatch, f"sqlite:///{tmp_path / 'a.db'}", f"sqlite:///{tmp_path / 'b.db'}")


@pytest.mark.skipif(not os.getenv("DRILL_SOURCE"), reason="Requires two disposable PostgreSQL databases")
def test_pg_drill(tmp_path, monkeypatch):
    drill(tmp_path, monkeypatch, os.environ["DRILL_SOURCE"], os.environ["DRILL_TARGET"])
