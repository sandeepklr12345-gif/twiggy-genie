import json
import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from tests.fixtures import point, sample
from tests.test_identity import bearer, profile
from twiggy import commerce
from twiggy.agent.intent import normalize, parse, Preferences
from twiggy.catalog import dishes
from twiggy.identity import create_app


@pytest.fixture
def api(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'extras.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    engine = create_engine(url)
    sample.seed(engine)
    engine.dispose()
    app = create_app()
    with TestClient(app, base_url="https://testserver") as client:
        yield client
    app.state.db_engine.dispose()


def ask(api, auth, text):
    return api.post("/api/genie", headers=auth, json=dict(message=text, destination=point)).text


def test_hinglish():
    mixed = "teekha shakahari 300 rupaye ke andar 30 minute mein moongfali nahi"
    english = "spicy vegetarian under 300 in 30 minutes no peanuts"
    assert parse(normalize(mixed), Preferences()) == parse(english, Preferences())
    assert normalize("do kar do") == "make it two"


def test_usual_across_tokens(api):
    creds = dict(email="repeat@example.org", password=secrets.token_urlsafe())
    api.post("/api/signup", json=dict(**creds, profile=dict(profile, address="Home")))
    api.post("/api/login", json=creds)
    first, second = [bearer(api.post("/api/token").json()["token"]) for _ in range(2)]
    stranger = bearer(api.post("/api/eval/token", json=profile).json()["token"])
    assert "preview_order" in ask(api, first, "rice 500 ke andar bina moongfali")
    assert "₹300" in ask(api, first, "do kar do")
    assert "placed for" in ask(api, first, "haan")
    assert "previous single-dish" in ask(api, stranger, "my usual")

    def change(**values):
        with api.app.state.db_engine.begin() as db:
            data = db.scalar(dishes.select().with_only_columns(dishes.c.data).where(dishes.c.id == "d"))
            db.execute(dishes.update().where(dishes.c.id == "d").values(data={**data, **values}))

    for values in (dict(allergens=["peanut"]), dict(allergens=[], price=260)):
        change(**values)
        reply = ask(api, second, "my usual")
        assert "unavailable" in reply and "add_to_cart" not in reply
    change(price=160)
    reply = ask(api, second, "wahi dobara")
    assert "₹320" in reply and "preview_order" in reply and "place_order" not in reply
    assert "Nothing ordered" in ask(api, second, "nahi")


def test_tracking_is_owned_and_reconnectable(api):
    a, b = [bearer(api.post("/api/eval/token", json=profile).json()["token"]) for _ in range(2)]
    assert "preview_order" in ask(api, a, "order rice")
    events = [json.loads(line) for line in ask(api, a, "yes").splitlines()]
    order = next(e["data"] for e in events if e["event"] == "placed")
    path = "/api/genie/status?order_id=" + order
    assert api.get(path).status_code == 401
    assert api.get(path, headers=b).status_code == 404
    assert api.post("/api/cancel_order", headers=a, json=dict(order_id=order)).is_success
    for _ in range(2):
        result = api.get(path, headers=a)
        assert result.headers["content-type"].startswith("text/event-stream")
        assert json.loads(result.text.removeprefix("data: "))["status"] == "CANCELLED"
    assert "previous single-dish" in ask(api, a, "my usual")


def test_live_stages_and_delivery_reconnect(api, monkeypatch):
    from twiggy.agent import extras

    auth = bearer(api.post("/api/eval/token", json=profile).json()["token"])
    now = commerce.clock()
    monkeypatch.setattr(commerce, "clock", lambda: now)
    ask(api, auth, "order rice")
    rows = [json.loads(row) for row in ask(api, auth, "yes").splitlines()]
    order = next(row["data"] for row in rows if row["event"] == "placed")
    path = "/api/genie/status?order_id=" + order
    jumps = iter([10, 10, 550, 3600])

    async def advance(_):
        nonlocal now
        now += next(jumps)

    monkeypatch.setattr(extras, "sleep", advance)

    def stages():
        return [json.loads(line[6:])["status"] for line in api.get(path, headers=auth).text.splitlines()
                if line.startswith("data: ")]

    assert stages() == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert stages() == ["DELIVERED"]
