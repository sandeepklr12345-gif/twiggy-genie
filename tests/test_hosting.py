import io
import os
import secrets
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from ops import serve
from twiggy.catalog import dishes
from twiggy.identity import create_app


def test_direct_postgres_settings():
    url = serve.postgres_url("postgresql://role:a%40b@db.example.org/app?sslmode=require")
    assert url.drivername == "postgresql+psycopg" and url.password == "a@b"
    assert url.query["sslmode"] == "verify-full" and url.query["channel_binding"] == "require"
    with pytest.raises(ValueError):
        serve.postgres_url("sqlite:///local.db")
    with pytest.raises(ValueError):
        serve.postgres_url("postgresql://user@ep-demo-pooler.example.org/app")


def test_startup_does_not_print_secrets(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "invalid-private-connection")
    with pytest.raises(SystemExit) as failure:
        serve.main()
    assert "invalid-private-connection" not in str(failure.value)


def test_reject_bad_seed_and_unknown_host(monkeypatch):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr("nested/restaurants.json", b"[]")
    with pytest.raises(ValueError, match="Unexpected catalogue"):
        serve.verified_catalogue(buf.getvalue())
    monkeypatch.setenv("TWIGGY_V1_URL", "https://untrusted.invalid/data.zip")
    with pytest.raises(ValueError):
        serve.download()


@pytest.mark.skipif(not (os.getenv("DRILL_SOURCE") and os.getenv("TWIGGY_DATA")),
                    reason="Requires disposable PostgreSQL and original catalogue")
def test_postgres_first_boot_and_restart(monkeypatch):
    folder = Path(os.environ["TWIGGY_DATA"])
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for name in serve.DIGESTS:
            archive.write(folder / name, "v1/" + name)
    monkeypatch.setattr(serve, "download", lambda: serve.verified_catalogue(buf.getvalue()))
    base = make_url(os.environ["DRILL_SOURCE"])
    admin = create_engine(base)
    namespace = "hosting_" + secrets.token_hex(8)
    with admin.begin() as db:
        db.execute(CreateSchema(namespace))
    url = base.update_query_dict({"options": "-csearch_path=" + namespace})
    # Keep the application's timeouts while restricting it to the disposable schema.
    def isolated_engine(url, **kwargs):
        kwargs["connect_args"]["options"] += " -csearch_path=" + namespace
        return create_engine(url, **kwargs)

    monkeypatch.setattr("twiggy.identity.create_engine", isolated_engine)
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    engine = create_engine(url)
    try:
        serve.initialize(engine)
        with engine.connect() as db:
            assert len(db.scalars(select(dishes.c.id)).all()) == 3000
        app = create_app()
        with TestClient(app) as api:
            assert api.get("/readyz").status_code == 200
            assert "Ask Genie" in api.get("/").text
            profile = dict(city="Bengaluru", diet="veg", budget=500, allergens=[])
            token = api.post("/api/eval/token", json=profile).json()["token"]
            headers = {"Authorization": "Bearer " + token}
            assert api.post("/api/add_to_cart", headers=headers,
                            json=dict(dish="D0001", quantity=1)).is_success
        app.state.db_engine.dispose()
        monkeypatch.setattr(serve, "download", lambda: pytest.fail("Unexpected second download"))
        serve.initialize(engine)
        restarted = create_app()
        with TestClient(restarted) as api:
            assert api.post("/api/view_cart", headers=headers).json()["total"] == 343
        restarted.state.db_engine.dispose()
        with engine.begin() as db:
            db.execute(delete(dishes).where(dishes.c.id == "D0001"))
        with pytest.raises(RuntimeError, match="Incomplete"):
            serve.initialize(engine)
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(DropSchema(namespace, cascade=True))
        admin.dispose()
