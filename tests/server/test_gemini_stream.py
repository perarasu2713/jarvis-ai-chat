# ruff: noqa: E501
"""Gemini chat streaming: key in header, proper instructions, thinking off/low,
clear errors for the backup chain. Uses a fake Google server."""

import asyncio
import json

import httpx
import pytest

from openjarvis.core.types import Message, Role
from openjarvis.server import cloud_router


def sse(*chunks):
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks).encode()


@pytest.fixture
def fake_google(monkeypatch):
    seen = []
    replies = []

    def handler(request: httpx.Request):
        seen.append(request)
        status, body = replies.pop(0)
        return httpx.Response(status, content=body)

    real = httpx.AsyncClient

    def client(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(*a, **kw)

    monkeypatch.setattr(cloud_router.httpx, "AsyncClient", client)
    monkeypatch.setattr(cloud_router, "_load_keys", lambda: {"GEMINI_API_KEY": "AQ.test-key"})
    cloud_router._thinking_ok.clear()
    return seen, replies


def collect(model, messages):
    async def go():
        return [t async for t in cloud_router._stream_google(model, messages, 0.5, 800)]

    return asyncio.run(go())


MSGS = [Message(role=Role.SYSTEM, content="You are OpenJarvis."), Message(role=Role.USER, content="hi")]


def test_key_in_header_and_system_instruction(fake_google):
    seen, replies = fake_google
    replies.append((200, sse(
        {"candidates": [{"content": {"parts": [{"text": "plan...", "thought": True}]}}]},
        {"candidates": [{"content": {"parts": [{"text": "Hello"}]}}]},
        {"candidates": [{"content": {"parts": [{"text": "!"}]}}]},
    )))
    assert collect("gemini-flash-lite-latest", MSGS) == ["Hello", "!"]
    req = seen[0]
    assert req.headers["x-goog-api-key"] == "AQ.test-key"
    assert "key=" not in str(req.url) and "AQ.test-key" not in str(req.url)
    body = json.loads(req.content)
    assert body["systemInstruction"]["parts"][0]["text"] == "You are OpenJarvis."
    assert body["contents"] == [{"role": "user", "parts": [{"text": "hi"}]}]
    assert "thinkingConfig" not in body["generationConfig"]  # lite: no thinking setting


def test_thinking_low_then_falls_back_when_not_supported(fake_google):
    seen, replies = fake_google
    replies += [
        (400, b'{"error": {"message": "thinking_level is not supported for this model"}}'),
        (200, sse({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})),
    ]
    assert collect("gemini-flash-latest", MSGS) == ["ok"]
    first, second = (json.loads(r.content)["generationConfig"] for r in seen)
    assert first["thinkingConfig"] == {"thinkingLevel": "minimal"}
    assert second["thinkingConfig"] == {"thinkingLevel": "low"}
    # remembered: next question starts with what worked
    replies.append((200, sse({"candidates": [{"content": {"parts": [{"text": "again"}]}}]})))
    assert collect("gemini-flash-latest", MSGS) == ["again"]
    assert json.loads(seen[2].content)["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}


def test_quota_error_keeps_googles_reason(fake_google):
    _, replies = fake_google
    replies.append((429, b'{"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel-FreeTier"}}'))
    with pytest.raises(httpx.HTTPStatusError) as e:
        collect("gemini-flash-lite-latest", MSGS)
    from openjarvis.server.fallback import classify

    assert classify(e.value)[0] == "its free daily limit was reached"
