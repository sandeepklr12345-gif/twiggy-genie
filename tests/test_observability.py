import asyncio
import json
import logging

import httpx
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import create_engine

from twiggy.agent import intent
from twiggy.identity import create_app
from tests.fixtures import sample, point


def test_monitoring(tmp_path, monkeypatch, caplog):
    url = f"sqlite:///{tmp_path / 'metrics.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("METRICS_TOKEN", "scraper-only")
    app = create_app()
    collector = InMemorySpanExporter()
    processor = SimpleSpanProcessor(collector)
    from opentelemetry.sdk.trace import TracerProvider
    trace_provider = TracerProvider()
    monkeypatch.setattr("twiggy.observability.provider", lambda: trace_provider)
    trace_provider.add_span_processor(processor)
    caplog.set_level(logging.INFO, logger="twiggy.requests")
    with TestClient(app) as api:
        monkeypatch.setenv("RENDER_GIT_COMMIT", "invalid")
        assert api.get("/healthz").json() == {"alive": True}
        monkeypatch.setenv("RENDER_GIT_COMMIT", "abcde12345" * 4)
        assert api.get("/healthz").json() == {"alive": True, "revision": "abcde12345ab"}
        assert api.get("/readyz").status_code == 503
        sample.seed(create_engine(url))
        assert api.get("/readyz").status_code == 200
        assert api.get("/metrics").status_code == 403
        profile = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=500)
        key = api.post("/api/eval/token", json=profile).json()["token"]
        api.headers["Authorization"] = "Bearer " + key
        assert api.get("/metrics").status_code == 403
        response = api.post("/api/genie?private=canary", json=dict(message="view cart", destination=point))
        assert "Cart total" in response.text
        rid = response.headers["x-request-id"]
        records = [json.loads(r.message) for r in caplog.records if r.name == "twiggy.requests"]
        joined = [r for r in records if r["request_id"] == rid]
        assert {r["route"] for r in joined} == {"/api/genie", "/mcp"}
        assert len({r["trace_id"] for r in joined}) == 1
        spans = collector.get_finished_spans()
        assert any(s.name == "commerce.view_cart" and s.context.trace_id == int(joined[0]["trace_id"], 16)
                   for s in spans)
        for value in (key, "canary", "peanut", "view cart"):
            assert value not in json.dumps(records)
        metrics = api.get("/metrics", headers={"Authorization": "Bearer scraper-only"})
        assert metrics.status_code == 200
        assert 'twiggy_duration_seconds_bucket{' in metrics.text
        assert 'route="/readyz",status="503"' in metrics.text


def test_slow_provider_falls_back(monkeypatch):
    monkeypatch.setenv("GENIE_LLM_TIMEOUT", "0.05")
    monkeypatch.setenv("GENIE_LLM_URL", "https://example.invalid")
    async def slow(*args, **kwargs):
        await asyncio.sleep(5)
        raise AssertionError("Provider timeout was not enforced")
    monkeypatch.setattr(httpx.AsyncClient, "post", slow)
    assert asyncio.run(intent.infer("dosa"))[1] == "fallback"
