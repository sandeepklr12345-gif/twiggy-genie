import secrets
import sqlite3

import pytest
from fastapi.testclient import TestClient

from twiggy.identity import COOKIE, create_app

profile = dict(city="Bengaluru", budget=500, allergens=["peanut"], diet="veg")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    with TestClient(create_app(), base_url="https://testserver") as session:
        yield session


def bearer(token):
    return {"Authorization": "Bearer " + token}


def test_login(client, tmp_path):
    creds = dict(email="user@example.org", password=secrets.token_urlsafe())
    data = dict(**creds, profile=dict(profile, address="12 Main Road"))
    assert client.post("/api/signup", json=data).status_code == 201
    assert client.post("/api/signup", json=data).status_code == 409
    with sqlite3.connect(tmp_path / "test.db") as db:
        assert db.execute("SELECT password_hash FROM users").fetchone()[0].startswith("$argon2id$")
    assert client.post("/api/login", json=dict(creds, password="x"*20)).status_code == 401
    res = client.post("/api/login", json=creds)
    for flag in ("Secure", "HttpOnly", "SameSite=strict", "Max-Age=3600"):
        assert flag in res.headers["set-cookie"]
    key = res.cookies[COOKIE]
    assert client.get("/api/me").json()["profile"] == data["profile"]
    assert client.post("/api/token").json()["token"] != key
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/me", headers=bearer(key)).status_code == 401


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval(client, diet):
    body = dict(profile, diet=diet)
    a, b = [client.post("/api/eval/token", json=body).json()["token"] for _ in range(2)]
    assert a != b
    first, second = [client.get("/api/me", headers=bearer(k)).json() for k in (a, b)]
    assert first["id"] != second["id"]
    assert first["profile"]["diet"] == diet
    assert client.post("/api/token", headers=bearer(a)).status_code == 403
    client.post("/api/logout", headers=bearer(a))
    assert client.get("/api/me", headers=bearer(b)).status_code == 200


def test_expiry(client, tmp_path):
    key = client.post("/api/eval/token", json=profile).json()["token"]
    with sqlite3.connect(tmp_path / "test.db") as db:
        db.execute("UPDATE sessions SET expires = 0")
    assert client.get("/api/me", headers=bearer(key)).status_code == 401


def test_default_deny(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/admin").status_code == 404
    assert client.post("/api/eval/token", json=dict(profile, role="admin")).status_code == 422
    assert client.post("/api/login", json={"password": "short"}).text.find("short") == -1
    assert client.post("/api/eval/token", json=profile, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403


def test_limits(client, monkeypatch):
    monkeypatch.setattr('twiggy.identity.minute_now', lambda: 1)
    for _ in range(10):
        assert client.post("/api/login", json={}).status_code == 422
    assert client.post("/api/signup", json={}).status_code == 429
    for _ in range(109):
        client.get("/api/me")
    assert client.post("/api/eval/token", json=profile).status_code == 429
    assert client.post("/mcp", headers={"twiggy.internal_mcp": "true"}).status_code == 429
