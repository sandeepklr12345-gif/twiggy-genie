"""Tests for Phase 12A standalone Hinglish normalization and browser voice safety/fallback."""
import re

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from tests.fixtures import point, sample
from twiggy.agent.hinglish import normalize, normalize_hinglish
from twiggy.agent.intent import Preferences, normalize as intent_normalize, parse
from twiggy.identity import create_app


def test_standalone_hinglish_preserves_original_and_parses_variants():
    raw = "Shuddh Shakahari Masaledar Paneer 300 rupaye ke andar 25 mins mein singdana ke bina"
    res = normalize_hinglish(raw)
    assert res.original == raw
    assert res.normalized == intent_normalize(raw)
    parsed = parse(res.normalized, Preferences())
    assert parsed.veg is True and parsed.spicy is True and parsed.dish == "paneer"
    assert parsed.budget == 300 and parsed.minutes == 25 and "peanut" in parsed.avoid

    # Quantity and exclusion variants
    assert parse(normalize("teen plate rice"), Preferences()).quantity == 3
    assert parse(normalize("4 kar do"), Preferences()).quantity == 4
    assert "tree nut" in parse(normalize("rice bina kaju"), Preferences()).avoid
    assert "dairy" in parse(normalize("doodh nahi chahiye"), Preferences()).avoid or "milk" in parse(
        normalize("doodh nahi chahiye"), Preferences()
    ).avoid
    assert parse(normalize("kam teekha rice budget 250 ka"), Preferences()).spicy is False
    assert parse(normalize("kam teekha rice budget 250 ka"), Preferences()).budget == 250


def test_ambiguous_agreement_never_maps_to_checkout_consent(tmp_path, monkeypatch):
    for phrase in ("ok", "okay", "theek hai", "thik hai", "achha", "sahi hai", "chalo", "hmm", "haan shayad"):
        out = normalize(phrase)
        assert out not in {"yes", "confirm", "haan", "yes please"}, phrase

    url = f"sqlite:///{tmp_path / 'hinglish_consent.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    sample.seed(create_engine(url))

    with TestClient(create_app()) as client:
        tok = client.post("/api/eval/token",
                          json=dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=5000)).json()["token"]
        headers = {"Authorization": "Bearer " + tok}

        def ask(msg):
            resp = client.post("/api/genie", headers=headers, json=dict(message=msg, destination=point))
            assert resp.status_code == 200
            return resp.text

        assert "preview_order" in ask("rice 500 ke andar bina moongfali")
        for ambiguous in ("theek hai", "achha", "ok", "haan shayad", "hmm"):
            reply = ask(ambiguous)
            assert '"event": "placed"' not in reply and "place_order" not in reply, ambiguous

        # Explicit Hinglish decline leaves cart unsubmitted
        assert "Nothing ordered" in ask("rehne do")
        assert '"event": "placed"' not in ask("haan ji")

        # High-value (>2000 INR) still requires two explicit consents even in Hinglish
        assert "preview_order" in ask("15 rice mangwa do")
        first = ask("haan ji")
        assert "Confirm again" in first and '"event": "placed"' not in first
        second = ask("haan")
        assert '"event": "placed"' in second and "placed for" in second


def test_voice_ui_contract_review_before_send_and_text_fallback(tmp_path, monkeypatch):
    """Static/DOM contract test (distinct from physical microphone hardware verification)."""
    url = f"sqlite:///{tmp_path / 'voice_ui.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    create_engine(url).dispose()

    with TestClient(create_app()) as client:
        html = client.get("/genie").text
        assert 'id="mic"' in html and 'aria-pressed="false"' in html
        assert 'id="speaker"' in html
        assert "mic.hidden = !Recognition;" in html
        assert "Review your words, then press Send." in html
        assert "Microphone permission unavailable. Type your request instead." in html
        assert "Voice unavailable. Type your request instead." in html

        # Ensure input.onresult never submits the form or calls send() directly
        onresult_match = re.search(r"input\.onresult\s*=\s*event\s*=>\s*\{(.*?)\};", html, re.DOTALL)
        assert onresult_match
        onresult_body = onresult_match.group(1)
        assert "send(" not in onresult_body and "submit(" not in onresult_body
