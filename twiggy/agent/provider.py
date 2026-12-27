"""Server-only chat completion adapter. No tools, profile or conversation history."""
import asyncio
import json
import math
import os
import re

import httpx


def timeout_seconds():
    try:
        value = float(os.getenv("GENIE_LLM_TIMEOUT", "8"))
    except ValueError:
        return 8.0
    return value if math.isfinite(value) and 0 < value <= 180 else 8.0


def request_config(endpoint):
    url = httpx.URL(endpoint)
    local = url.host in {"127.0.0.1", "::1", "localhost"}
    if not url.host or url.userinfo or url.query or url.fragment or (
            url.scheme != "https" and not (url.scheme == "http" and local)):
        raise ValueError("Invalid provider endpoint")
    key = os.getenv("GENIE_LLM_KEY", "").strip()
    model = os.getenv("GENIE_MODEL", "qwen2.5:7b").strip()
    if not model or (url.host == "api.groq.com" and not key):
        raise ValueError("Incomplete provider configuration")
    headers = {"Authorization": "Bearer " + key} if key else {}
    options = {"model": model, "temperature": 0, "max_tokens": 240,
               "response_format": {"type": "json_object"}}
    if url.host == "api.groq.com" and model.startswith("openai/gpt-oss-"):
        options.pop("max_tokens")
        options.update(max_completion_tokens=800, reasoning_effort="low", include_reasoning=False)
    return headers, options


def local_only(text):
    """Bypass inference on likely credentials, email addresses and phone numbers."""
    return bool(re.search(r"(?i)\b(?:bearer\s+|sk-|gsk_|password\b|otp\b)|@|(?:\d[ .()-]*){9}", text))


async def extract(endpoint, prompt, text):
    headers, options = request_config(endpoint)
    limit = timeout_seconds()
    async with asyncio.timeout(limit), httpx.AsyncClient(
            timeout=httpx.Timeout(limit, connect=min(limit, 4)),
            follow_redirects=False, trust_env=False) as client:
        response = await client.post(endpoint, headers=headers, json={
            **options, "messages": [{"role": "system", "content": prompt},
                                    {"role": "user", "content": text}]})
        response.raise_for_status()
        choice = response.json()["choices"][0]
        if not isinstance(choice, dict) or choice.get("finish_reason") not in (None, "stop"):
            raise ValueError("Incomplete provider response")
        message = choice["message"]
        if not isinstance(message, dict) or any(message.get(field) for field in
                                                ("tool_calls", "function_call", "refusal")):
            raise ValueError("Unexpected provider action")
        content = message["content"]
        if not isinstance(content, str) or len(content) > 4096:
            raise ValueError("Invalid extraction")
        payload = json.loads(content)
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        return payload
