"""Phase 15 failure injection, readiness signals, restart recovery, and retry-safety tests."""
import asyncio
import json
import os
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, select

from scripts.measure_reliability import measure
from scripts.recovery import backup, restore
from scripts.seed_v1 import load
from tests.fixtures import point, sample
from twiggy import commerce
from twiggy.catalog import schema
from twiggy.identity import create_app


def test_readiness_signals_and_db_outage_recovery(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'ready.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("RELEASE_COMMIT", "abc1234deadbeef")
    app = create_app()

    with TestClient(app) as client:
        # Unseeded DB returns 503 with accurate zero counts and MCP availability
        empty = client.get("/readyz")
        assert empty.status_code == 503
        body = empty.json()
        assert body["ready"] is False
        assert body["database"]["status"] == "ok"
        assert body["catalogue"] == {"restaurants": 0, "dishes": 0, "v1_complete": False}
        assert body["mcp"] == {"mounted": True, "tools": 8}
        assert body["release"] == "abc1234deadb"

        # Partial synthetic seed passes default /readyz but fails ?strict=1
        sample.seed(create_engine(url))
        ok = client.get("/readyz")
        assert ok.status_code == 200 and ok.json()["catalogue"]["v1_complete"] is False
        strict = client.get("/readyz?strict=1")
        assert strict.status_code == 503 and strict.json()["ready"] is False

        # Simulated DB outage returns 503 cleanly without crashing
        def broken_connect(*args, **kwargs):
            raise RuntimeError("DB unreachable")

        monkeypatch.setattr(app.state.db_engine, "connect", broken_connect)
        outage = client.get("/readyz")
        assert outage.status_code == 503 and outage.json()["database"]["status"] == "unavailable"


def test_llm_timeout_and_malformed_output_never_break_ordering(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'llm_fail.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("GENIE_LLM_URL", "https://provider.invalid/chat/completions")
    monkeypatch.setenv("GENIE_LLM_TIMEOUT", "0.05")
    sample.seed(create_engine(url))

    with TestClient(create_app()) as client:
        tok = client.post("/api/eval/token", json=dict(
            city="Bengaluru", diet="veg", allergens=["peanut"], budget=500
        )).json()["token"]
        headers = {"Authorization": "Bearer " + tok}

        async def slow(*args, **kwargs):
            await asyncio.sleep(2)
            raise AssertionError("timeout not enforced")

        monkeypatch.setattr(httpx.AsyncClient, "post", slow)
        timeout_res = client.post("/api/genie", headers=headers,
                                  json=dict(message="order rice under 500", destination=point))
        assert timeout_res.status_code == 200
        assert '"event": "parser", "data": "fallback"' in timeout_res.text
        assert '"event": "approval"' in timeout_res.text

        async def malformed(*args, **kwargs):
            return httpx.Response(200, request=httpx.Request("POST", "https://provider.invalid"),
                                  json={"choices": [{"message": {"content": "NOT_JSON"}}]})

        monkeypatch.setattr(httpx.AsyncClient, "post", malformed)
        bad_res = client.post("/api/genie", headers=headers,
                              json=dict(message="order rice under 500", destination=point))
        assert bad_res.status_code == 200
        assert '"event": "parser", "data": "fallback"' in bad_res.text


def test_restart_recovery_stale_approval_and_interrupted_retry_no_duplicates(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'restart.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("GENIE_LLM_URL", raising=False)
    now = [1800000000]
    monkeypatch.setattr(commerce, "clock", lambda: now[0])
    sample.seed(create_engine(url))

    with TestClient(create_app()) as app1:
        tok = app1.post("/api/eval/token", json=dict(
            city="Bengaluru", diet="veg", allergens=["peanut"], budget=500
        )).json()["token"]
        headers = {"Authorization": "Bearer " + tok}
        assert "Reply yes" in app1.post("/api/genie", headers=headers,
                                        json=dict(message="order rice under 500", destination=point)).text
        # Advance clock past 5-minute preview expiry before restart
        now[0] += 305

    # Restart app #2 on the same persisted DB: cart survives, expired approval is rejected
    with TestClient(create_app()) as app2:
        headers = {"Authorization": "Bearer " + tok}
        assert app2.post("/api/view_cart", headers=headers).json()["total"] == 150
        stale = app2.post("/api/genie", headers=headers,
                          json=dict(message="yes", destination=point)).text
        assert '"event": "placed"' not in stale and "Preview again" in stale

        # Fresh preview -> simulate interrupted retry on place_order -> strictly 1 order
        preview = app2.post("/api/preview_order", headers=headers, json=point).json()
        first = app2.post("/api/place_order", headers=headers,
                          json=dict(confirmation_id=preview["confirmation_id"]))
        retry = app2.post("/api/place_order", headers=headers,
                          json=dict(confirmation_id=preview["confirmation_id"]))
        assert first.status_code == 200 and retry.status_code == 409

        orders = schema.tables["orders"]
        with app2.app.state.db_engine.connect() as db:
            saved = db.scalars(select(orders.c.id)).all()
        assert len(saved) == 1

    # Encrypted backup & restore preserves committed order into a new DB
    secret = Fernet.generate_key()
    archive = backup(url, tmp_path / "backups", secret)
    restored_url = f"sqlite:///{tmp_path / 'restored.db'}"
    restore(archive, restored_url, secret)
    restored = create_engine(restored_url)
    try:
        with restored.connect() as db:
            assert db.scalars(select(schema.tables["orders"].c.id)).all() == saved
    finally:
        restored.dispose()


def test_reproducible_reliability_script_runs_offline():
    report = measure(data_dir=None, iterations=5)
    assert report["error_rate"] == 0.0
    assert report["mean_ms"] >= 0 and report["recovery_ms"] >= 0
    assert report["readiness"]["mcp"]["tools"] == 8


@pytest.mark.skipif(not os.getenv("TWIGGY_DATA"), reason="Requires original v1 files")
def test_strict_v1_readiness_with_real_catalogue(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'v1_ready.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    load(Path(os.environ["TWIGGY_DATA"])).seed(create_engine(url))
    with TestClient(create_app()) as client:
        res = client.get("/readyz?strict=1")
        assert res.status_code == 200
        body = res.json()
        assert body["ready"] is True
        assert body["catalogue"] == {"restaurants": 120, "dishes": 3000, "v1_complete": True}
