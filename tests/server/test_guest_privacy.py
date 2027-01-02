# ruff: noqa: E501
"""Other people's chats never see, use or fill the owner's personal data."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.server import routes
from openjarvis.server.accounts import current_user


class _Facts:
    def __init__(self):
        self.asked = 0
        self.saved = []

    def list_facts(self):
        self.asked += 1
        return ["The owner's bank is Secret Bank"]

    def submit(self, user, answer):
        self.saved.append(user)


@pytest.fixture
def chat(monkeypatch):
    seen = {}

    async def fake_stream(engine, model, req, info, **kw):
        seen.update(messages=[(m.role, m.content) for m in req.messages], direct=req.direct, tools=req.tools, **kw)
        return {"ok": True}

    async def fake_agent(*a, **k):
        seen["agent"] = True
        return {"ok": True}

    monkeypatch.setattr(routes, "_handle_stream", fake_stream)
    monkeypatch.setattr(routes, "_handle_agent_stream", fake_agent)
    from openjarvis.core.config import JarvisConfig

    app = FastAPI()
    app.include_router(routes.router)
    facts = _Facts()
    app.state.engine = SimpleNamespace()
    app.state.agent = SimpleNamespace(_tools=["shell_exec"])
    app.state.config = JarvisConfig()
    app.state.memory_backend = None
    app.state.memory_service = facts
    app.state.trace_store = "traces"
    app.state.bus = "bus"

    def ask(owner, **extra):
        seen.clear()
        tok = current_user.set(SimpleNamespace(id=1, is_owner=owner))
        try:
            with TestClient(app) as c:
                r = c.post("/v1/chat/completions", json={"model": "gemini-flash-lite-latest", "stream": True,
                           "messages": [{"role": "user", "content": "what is my bank?"}], **extra})
            assert r.status_code == 200, r.text
        finally:
            current_user.reset(tok)
        return dict(seen)

    return SimpleNamespace(ask=ask, facts=facts)


def test_guest_chat_has_no_memory_tools_or_traces(chat):
    tool = {"type": "function", "function": {"name": "shell_exec", "parameters": {}}}
    got = chat.ask(False, direct=False, tools=[tool])
    assert "agent" not in got and got["direct"] is True and got["tools"] is None
    assert got["memory_service"] is None and got["trace_store"] is None and got["bus"] is None
    assert chat.facts.asked == 0 and "Secret Bank" not in str(got["messages"])
    assert got["messages"][0][0] == "system"  # so the owner's persona files aren't added


def test_owner_keeps_the_tool_agent_and_memory(chat):
    assert chat.ask(True, direct=False).get("agent") is True
    got = chat.ask(True, direct=True)
    assert got["memory_service"] is chat.facts and chat.facts.asked >= 1


def test_guest_research_uses_the_web_not_the_owners_data(monkeypatch):
    from openjarvis.server import fallback, research_router, web_research

    def forbidden(*a, **k):
        raise AssertionError("opened the owner's knowledge store")

    monkeypatch.setattr(research_router, "KnowledgeStore", forbidden)

    async def search(q, *, limit=6, topic="general", client=None):
        return [{"title": "Solar", "url": "https://www.example.org/a", "text": "Solar cost in India fell.", "raw": "Solar cost in India fell. " * 40, "date": "", "score": 0.9}], "tavily"

    monkeypatch.setattr(web_research.web_search, "search", search)

    async def avail():
        return None

    async def stream(engine, name, msgs, temp, mx):
        system = msgs[0].content
        if "You plan web research" in system:
            yield '{"question": "solar or wind?", "searches": ["solar cost india", "wind cost india"]}'
        elif "You check research notes" in system:
            yield '{"searches": []}'
        else:
            assert "[1] Solar" in msgs[1].content
            yield "Solar is cheaper [1]."

    monkeypatch.setattr(fallback, "availability", avail)
    monkeypatch.setattr(fallback, "plan", lambda *a, **k: ["m1"])
    monkeypatch.setattr(fallback, "open_model_stream", stream)
    app = FastAPI()
    app.include_router(research_router.router)
    tok = current_user.set(SimpleNamespace(id=2, is_owner=False))
    try:
        body = TestClient(app).post("/api/research", json={"query": "solar or wind?"}).text
    finally:
        current_user.reset(tok)
    assert "Solar is cheaper [1]." in body and '"ref": 1' in body and "example.org" in body and '"type": "done"' in body


def test_research_says_so_when_search_is_down(monkeypatch):
    from openjarvis.server import fallback, web_research


    async def search(q, *, limit=6, topic="general", client=None):
        return [], ""

    monkeypatch.setattr(web_research.web_search, "search", search)

    async def avail():
        return None

    async def stream(engine, name, msgs, temp, mx):
        yield "[]" if "JSON array" in msgs[0].content else msgs[0].content

    monkeypatch.setattr(fallback, "availability", avail)
    monkeypatch.setattr(fallback, "plan", lambda *a, **k: ["m1"])
    monkeypatch.setattr(fallback, "open_model_stream", stream)

    async def go():
        return [e async for e in web_research.run("q", None)]

    events = asyncio.run(go())
    assert "live search wasn't" in "".join(e.get("text", "") for e in events) and events[-1]["sources"] == []


def test_owner_email_needs_google(tmp_path, monkeypatch):
    from openjarvis.server.accounts import Accounts

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.setenv("JARVIS_OWNER_EMAIL", "me@example.com")
    acc = Accounts(tmp_path / "a.db")
    with pytest.raises(ValueError, match="Continue with Google"):
        acc.register("Impostor", "me@example.com", "Jarvis2026!")
    assert acc.register("First", "first@example.com", "Jarvis2026!").is_owner is False
    assert acc.google_login("me@example.com", "Me", "sub").is_owner is True


def test_reset_mail_through_the_gmail_relay(tmp_path, monkeypatch):
    import httpx

    from openjarvis.server import accounts

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    monkeypatch.setenv("GMAIL_RELAY_URL", "https://script.google.com/x")
    monkeypatch.setenv("GMAIL_RELAY_SECRET", "s3")
    sent = {}

    def post(url, json, **kw):
        sent.update(json, url=url, **kw)
        return httpx.Response(200, text=sent.get("reply", "ok"))

    monkeypatch.setattr(httpx, "post", post)
    assert accounts.send_reset_mail("a@example.com", "A", "https://j/reset?t=1") == "gmail-relay"
    assert sent["secret"] == "s3" and sent["to"] == "a@example.com" and "https://j/reset?t=1" in sent["text"] and sent["follow_redirects"]
    sent["reply"] = "forbidden"
    with pytest.raises(RuntimeError):
        accounts.send_reset_mail("a@example.com", "A", "l")
