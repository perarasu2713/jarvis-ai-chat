# ruff: noqa: E501
"""Public link safety: tunnel visitors are never 'this computer', and visitors use chat only."""

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from openjarvis.server import public_access as pa


def _app():
    app = FastAPI()

    @app.get("/who")
    async def who(request: Request):
        return {"client": request.client.host, "scheme": request.url.scheme, "remote": pa.is_remote(request)}

    app.add_middleware(pa.ProxyClientMiddleware)
    return TestClient(app)


def test_direct_local_requests_stay_local():
    c = _app()
    r = c.get("/who", headers={"host": "localhost:8000"}).json()
    assert r["remote"] is False
    assert c.get("/who", headers={"host": "127.0.0.1:8000"}).json()["remote"] is False


@pytest.mark.parametrize("headers", [
    {"host": "127.0.0.1:8000", "x-forwarded-for": "49.37.10.5"},
    {"host": "localhost:8000", "tailscale-funnel-request": "?1"},
    {"host": "jarvis.example.ts.net"},
    {"host": "nexus.acinonyx-gopher.ts.net:8443", "x-forwarded-proto": "https", "x-forwarded-for": "49.37.10.5"},
    {"host": "localhost:8000", "forwarded": "for=1.2.3.4"},
    {"host": "localhost:8000", "x-forwarded-for": "127.0.0.1"},
])
def test_tunnel_visitors_are_remote(headers):
    r = _app().get("/who", headers=headers).json()
    assert r["remote"] is True and r["client"] not in ("127.0.0.1", "::1", "localhost", "testclient")


def test_visitor_address_and_https_are_passed_on():
    r = _app().get("/who", headers={"host": "nexus.acinonyx-gopher.ts.net:8443", "x-forwarded-for": "49.37.10.5, 10.0.0.1", "x-forwarded-proto": "https"}).json()
    assert r == {"client": "49.37.10.5", "scheme": "https", "remote": True}


# ── with the real app: accounts, owner and visitors ─────────────────────


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    pa.reset_limits()
    from openjarvis.server import accounts

    monkeypatch.setattr(accounts, "_ACCOUNTS", None, raising=False)
    from openjarvis.server.accounts_router import (
        UserAuthMiddleware,
        data_router,
        router,
    )

    app = FastAPI()
    app.include_router(router)
    app.include_router(data_router)

    for path in ["/v1/chat/completions", "/v1/images/generate", "/v1/cloud-keys", "/v1/managed-agents", "/api/research"]:
        app.add_api_route(path, lambda: {"ok": True}, methods=["POST"])
    for path in ["/v1/models", "/v1/settings", "/v1/connectors", "/v1/chat-files/folder/local", "/v1/cloud-keys/status"]:
        app.add_api_route(path, lambda: {"ok": True}, methods=["GET"])
    app.add_middleware(UserAuthMiddleware)
    app.add_middleware(pa.ProxyClientMiddleware)
    return TestClient(app)


LOCAL = {"host": "localhost:8000"}
PUBLIC = {"host": "jarvis.example.com", "x-forwarded-for": "49.37.10.5", "origin": "http://jarvis.example.com"}  # plain http so the test client keeps the cookie


def _signup(c, headers, name, email):
    c.post("/v1/auth/register", json={"name": name, "email": email, "password": "Jarvis2026!", "confirm": "Jarvis2026!"}, headers=headers)
    r = c.post("/v1/auth/login", json={"email": email, "password": "Jarvis2026!", "remember": True}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["user"]


def test_config_tells_whether_the_page_came_through_the_public_link(server):
    assert server.get("/v1/auth/config", headers=LOCAL).json()["remote"] is False
    assert server.get("/v1/auth/config", headers=PUBLIC).json()["remote"] is True


def test_visitors_use_chat_only_and_owner_keeps_everything(server):
    owner = _signup(server, LOCAL, "Owner", "owner@example.com")
    assert owner["is_owner"] is True
    server.cookies.clear()
    visitor = _signup(server, PUBLIC, "Visitor", "visitor@example.com")
    assert visitor["is_owner"] is False
    for method, path in [("POST", "/v1/chat/completions"), ("GET", "/v1/models"), ("POST", "/v1/images/generate"),
                         ("POST", "/api/research"), ("GET", "/v1/cloud-keys/status"), ("GET", "/v1/auth/me")]:
        assert server.request(method, path, headers=PUBLIC).status_code == 200, path
    for method, path in [("POST", "/v1/cloud-keys"), ("GET", "/v1/settings"), ("GET", "/v1/connectors"),
                         ("POST", "/v1/managed-agents"), ("GET", "/v1/chat-files/folder/local")]:
        r = server.request(method, path, headers=PUBLIC)
        assert r.status_code == 403 and "only available to its owner" in r.json()["detail"], path
    # the owner through the public link keeps full access
    server.cookies.clear()
    server.post("/v1/auth/login", json={"email": "owner@example.com", "password": "Jarvis2026!", "remember": True}, headers=PUBLIC)
    assert server.get("/v1/settings", headers=PUBLIC).status_code == 200


def test_visitor_fair_use_limits(server, monkeypatch):
    monkeypatch.setenv("JARVIS_VISITOR_PICTURES_PER_DAY", "2")
    _signup(server, LOCAL, "Owner", "owner@example.com")
    server.cookies.clear()
    _signup(server, PUBLIC, "Visitor", "visitor@example.com")
    codes = [server.post("/v1/images/generate", headers=PUBLIC).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    # the owner has no limits
    server.cookies.clear()
    server.post("/v1/auth/login", json={"email": "owner@example.com", "password": "Jarvis2026!", "remember": True}, headers=PUBLIC)
    assert all(server.post("/v1/images/generate", headers=PUBLIC).status_code == 200 for _ in range(4))


def test_make_owner_command(server, capsys):
    _signup(server, LOCAL, "First", "first@example.com")
    server.cookies.clear()
    _signup(server, LOCAL, "Me", "me@example.com")
    from openjarvis.server.accounts import main

    assert main(["make-owner", "me@example.com"]) == 0
    assert "me@example.com is now the owner" in capsys.readouterr().out
    r = server.post("/v1/auth/login", json={"email": "me@example.com", "password": "Jarvis2026!", "remember": True}, headers=LOCAL)
    assert r.json()["user"]["is_owner"] is True


def test_sign_in_works_when_the_tunnel_rewrites_the_host(server):
    # some tunnels send Host: 127.0.0.1:8000 and put the public name in X-Forwarded-Host
    h = {"host": "127.0.0.1:8000", "x-forwarded-for": "49.37.10.5", "x-forwarded-host": "jarvis.example.com", "origin": "http://jarvis.example.com"}
    r = server.post("/v1/auth/register", json={"name": "A", "email": "a@example.com", "password": "Jarvis2026!", "confirm": "Jarvis2026!"}, headers=h)
    assert r.status_code == 201, r.text
    bad = {**h, "origin": "https://evil.example.com"}
    assert server.post("/v1/auth/login", json={"email": "a@example.com", "password": "x", "remember": True}, headers=bad).status_code == 403
