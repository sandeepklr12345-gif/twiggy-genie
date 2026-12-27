import re
import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from tests.fixtures import point, sample
from twiggy.identity import create_app

PROFILE = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=5000)


@pytest.fixture
def api(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'checks.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    sample.seed(create_engine(url))
    with TestClient(create_app(), base_url="https://testserver") as client:
        yield client


def authenticate(api):
    token = api.post("/api/eval/token", json=PROFILE).json()["token"]
    api.headers["Authorization"] = "Bearer " + token


def test_browser_policy_and_cookie_origin(api):
    page = api.get("/genie")
    nonce, script = re.findall('nonce="([^"]+)"', page.text)
    assert nonce == script and nonce in page.headers["Content-Security-Policy"]
    assert nonce not in api.get("/genie").text
    assert "unsafe-inline" not in page.headers["Content-Security-Policy"]
    assert page.headers["Strict-Transport-Security"].startswith("max-age=")
    assert api.get("/api/me").headers["X-Content-Type-Options"] == "nosniff"
    creds = dict(email="owner@example.org", password=secrets.token_urlsafe())
    api.post("/api/signup", json=dict(creds, profile=dict(PROFILE, address="Test")))
    api.post("/api/login", json=creds)
    assert api.post("/api/token", headers={"Origin": "https://other.testserver"}).status_code == 403
    assert api.post("/api/logout", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert api.post("/api/token", headers={"Origin": "https://testserver"}).status_code == 200


def test_per_account_quota_refills_and_does_not_block_a_peer(api, monkeypatch):
    monkeypatch.setattr("twiggy.identity.minute_now", lambda: 10)
    authenticate(api)
    first = api.headers["Authorization"]
    for _ in range(90):
        assert api.get("/api/me").status_code == 200
    assert api.get("/api/me").status_code == 429
    authenticate(api)
    assert api.get("/api/me").status_code == 200
    api.headers["Authorization"] = first
    monkeypatch.setattr("twiggy.identity.minute_now", lambda: 11)
    assert api.get("/api/me").status_code == 200


def test_malformed_labels_and_ambiguous_auth(api):
    for value in (" ", "peanut,soy", "x" * 65):
        assert api.post("/api/eval/token", json=dict(PROFILE, allergens=[value])).status_code == 422
    authenticate(api)
    auth = ("Authorization", api.headers["Authorization"])
    assert api.get("/api/me", headers=[auth, auth]).status_code == 401


def test_limits_only_tighten_profile_and_preserve_second_approval(api):
    authenticate(api)
    edit = "/api/add_to_cart"
    assert api.post(edit, json=dict(dish="nut", quantity=1)).status_code == 403
    assert api.post(edit, json=dict(dish="meat", quantity=1)).status_code == 403
    api.post(edit, json=dict(dish="onion", quantity=15))
    for limit in (dict(max_total=2000), dict(max_eta=5), dict(jain=True)):
        assert api.post("/api/preview_order", json=dict(point, limits=limit)).status_code in (403, 409)
    ready = api.post("/api/preview_order", json=dict(point, limits={"max_total": 2250})).json()
    second = api.post("/api/place_order", json=dict(confirmation_id=ready["confirmation_id"])).json()
    assert second["challenge"] and "limits" not in second
    result = api.post("/api/place_order", json=dict(confirmation_id=second["confirmation_id"],
                                                    confirm_high_value=True))
    assert result.json()["total"] == 2250


def test_chat_lowered_budget_blocks_repreview(api):
    authenticate(api)

    def ask(text):
        return api.post("/api/genie", json=dict(message=text, destination=point)).text

    assert "Reply yes" in ask("order rice under 500")
    assert "Reply yes" not in ask("under 100")
    assert "requested budget" in ask("preview")
    assert "place_order" not in ask("yes")
