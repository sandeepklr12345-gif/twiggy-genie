import asyncio

import httpx
import pytest

from twiggy.agent.intent import infer
from twiggy.agent.provider import request_config, timeout_seconds


@pytest.mark.parametrize("url", ["http://example.org/chat", "https://guest@example.org/chat",
                                 "https://example.org/chat?key=bad", "file:///path"])
def test_rejects_unsafe_configuration(url):
    with pytest.raises(ValueError):
        request_config(url)


def test_cloud_configuration(monkeypatch):
    url = "https://api.groq.com/openai/v1/chat/completions"
    monkeypatch.delenv("GENIE_LLM_KEY", raising=False)
    with pytest.raises(ValueError):
        request_config(url)
    monkeypatch.setenv("GENIE_LLM_KEY", "test-only")
    monkeypatch.setenv("GENIE_MODEL", "openai/gpt-oss-20b")
    headers, options = request_config(url)
    assert headers == {"Authorization": "Bearer test-only"}
    assert options["include_reasoning"] is False and options["max_completion_tokens"] == 800
    assert "tools" not in options and "max_tokens" not in options
    for bad in ("oops", "-3", "0", "nan", "inf", "5000"):
        monkeypatch.setenv("GENIE_LLM_TIMEOUT", bad)
        assert timeout_seconds() == 8


def test_sensitive_text_stays_local(monkeypatch):
    monkeypatch.setenv("GENIE_LLM_URL", "https://example.invalid/v1/chat/completions")

    async def forbidden(*args, **kwargs):
        pytest.fail("Unexpected provider call")

    monkeypatch.setattr(httpx.AsyncClient, "post", forbidden)
    for text in ("Bearer secret", "order for me@example.org", "contact 12345 67890"):
        assert asyncio.run(infer(text))[1] == "rules"


@pytest.mark.parametrize("choice", [
    {"message": {"content": "{}"}, "finish_reason": "length"},
    {"message": {"content": "{}", "tool_calls": [{"name": "place_order"}]}},
    {"message": {"content": '{"confirmation_id":"fake"}'}},
    {"message": {"content": "[]"}}, {"message": None}, None,
])
def test_malformed_responses_fall_back(monkeypatch, choice):
    monkeypatch.setenv("GENIE_LLM_URL", "https://example.invalid/v1/chat/completions")

    async def reply(client, url, **kwargs):
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [choice]})

    monkeypatch.setattr(httpx.AsyncClient, "post", reply)
    assert asyncio.run(infer("order dosa"))[1] == "fallback"
