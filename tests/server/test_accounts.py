# ruff: noqa: E501
"""Jarvis accounts: sign-up, sign-in, Google, reset by mail, privacy."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.server import accounts as A
from openjarvis.server import accounts_router as R
from openjarvis.server import chat_files_router
from openjarvis.server.chat_files import Extractor, FileStore

PW = "Jarvis2026"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    for k in ("GOOGLE_CLIENT_ID", "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "FORMSPREE_FORM_ID", "JARVIS_PUBLIC_URL"):
        monkeypatch.delenv(k, raising=False)
    A.set_accounts(A.Accounts(tmp_path / "accounts.db"))
    R.reset_rate_limits()
    chat_files_router.set_store(FileStore(tmp_path / "files", Extractor(describe_image=lambda *a, **k: "", vision_available=lambda: False)))
    app = FastAPI()
    app.state.user_auth = True
    app.include_router(R.router)
    app.include_router(R.data_router)
    app.include_router(chat_files_router.router)

    @app.get("/v1/ping")
    async def ping():
        from openjarvis.server.answer_style import persona

        return {"ok": True, "persona": persona()}

    @app.get("/")
    async def page():
        return {"page": True}

    app.add_middleware(R.UserAuthMiddleware, allowed_origins=["http://127.0.0.1:5173"])
    yield app
    A.set_accounts(None)
    chat_files_router.set_store(None)


def client(app):
    return TestClient(app, base_url="http://localhost:8000")


def signup(c, name="Mahisha R", email="mahi@example.com", pw=PW):
    return c.post("/v1/auth/register", json={"name": name, "email": email, "password": pw, "confirm": pw})


def signin(c, email="mahi@example.com", pw=PW):
    return c.post("/v1/auth/login", json={"email": email, "password": pw, "remember": True})


# ── sign-up ─────────────────────────────────────────────────────────────


def test_register_checks_input(env):
    c = client(env)
    r = c.post("/v1/auth/register", json={"name": "M", "email": "m@example.com", "password": PW, "confirm": PW + "x"})
    assert r.status_code == 400 and "don't match" in r.json()["detail"]
    assert "at least 8" in signup(c, pw="ab1").json()["detail"]
    assert "letters and numbers" in signup(c, pw="abcdefghij").json()["detail"]
    assert "valid email" in signup(c, email="not-an-email").json()["detail"]
    assert "your name" in signup(c, name="   ").json()["detail"]
    assert signup(c).status_code == 201
    assert "already exists" in signup(c, email="MAHI@example.com").json()["detail"]


def test_register_does_not_sign_in_and_first_user_is_owner(env):
    c = client(env)
    r = signup(c)
    assert r.status_code == 201 and "oj_session" not in r.cookies
    assert c.get("/v1/ping").status_code == 401
    signup(c, "Second", "two@example.com")
    assert signin(c).json()["user"]["is_owner"] is True
    c2 = client(env)
    assert signin(c2, "two@example.com").json()["user"]["is_owner"] is False


def test_passwords_are_hashed(env, tmp_path):
    c = client(env)
    signup(c)
    raw = (tmp_path / "accounts.db").read_bytes()
    assert PW.encode() not in raw and b"scrypt$" in raw


# ── sign-in and the gate ────────────────────────────────────────────────


def test_sign_in_unlocks_api_and_sign_out_locks_it(env):
    c = client(env)
    signup(c)
    assert c.get("/v1/ping").status_code == 401
    assert c.get("/").status_code == 200  # the page itself loads (it shows the sign-in screen)
    assert signin(c, pw="wrong-pass1").status_code == 401
    r = signin(c)
    assert r.status_code == 200 and r.json()["user"]["name"] == "Mahisha R"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert c.get("/v1/ping").status_code == 200
    assert c.get("/v1/auth/me").json()["user"]["email"] == "mahi@example.com"
    c.post("/v1/auth/logout", headers={"origin": "http://localhost:8000"})
    assert c.get("/v1/ping").status_code == 401


def test_wrong_email_and_wrong_password_give_the_same_message(env):
    c = client(env)
    signup(c)
    a = signin(c, "nobody@example.com").json()["detail"]
    b = signin(c, pw="Wrongpass1").json()["detail"]
    assert a == b == "That email and password don't match."


def test_login_is_rate_limited(env):
    c = client(env)
    signup(c)
    codes = [signin(c, pw="Wrongpass1").status_code for _ in range(9)]
    assert codes[:8] == [401] * 8 and codes[8] == 429
    assert signin(c).status_code == 429  # still blocked for a while


def test_service_token_lets_local_tools_in(env):
    c = client(env)
    assert c.get("/v1/ping", headers={"Authorization": "Bearer nope"}).status_code == 401
    tok = A.service_token()
    assert c.get("/v1/ping", headers={"Authorization": f"Bearer {tok}"}).status_code == 200


def test_other_websites_cannot_act_for_the_user(env):
    c = client(env)
    signup(c)
    signin(c)
    evil = c.post("/v1/me/data/conversations", json={"value": "x"}, headers={"origin": "http://evil.example"})
    assert evil.status_code == 403
    assert c.put("/v1/me/data/conversations", json={"value": "{}"}, headers={"origin": "http://evil.example"}).status_code == 403
    assert c.put("/v1/me/data/conversations", json={"value": "{}"}, headers={"origin": "http://localhost:8000"}).status_code == 200
    assert c.put("/v1/me/data/conversations", json={"value": "{}"}, headers={"origin": "http://127.0.0.1:5173"}).status_code == 200


def test_jarvis_knows_the_users_first_name(env):
    c = client(env)
    signup(c)
    signin(c)
    assert "The user's name is Mahisha." in c.get("/v1/ping").json()["persona"]


# ── daily welcome ───────────────────────────────────────────────────────


def test_welcome_once_per_day(env):
    c = client(env)
    signup(c)
    signin(c)
    w = lambda d: c.post("/v1/auth/welcome", json={"today": d}).json()  # noqa: E731
    assert w("2026-12-17") == {"first_today": True, "name": "Mahisha R"}
    assert w("2026-12-17")["first_today"] is False
    assert w("2026-12-18")["first_today"] is True


# ── privacy: chats and files ────────────────────────────────────────────


def test_each_user_sees_only_their_chats(env):
    a, b = client(env), client(env)
    signup(a)
    signup(b, "Ravi", "ravi@example.com")
    signin(a)
    signin(b, "ravi@example.com")
    a.put("/v1/me/data/conversations", json={"value": '{"mine":"A"}'})
    assert a.get("/v1/me/data/conversations").json()["value"] == '{"mine":"A"}'
    assert b.get("/v1/me/data/conversations").json()["value"] is None
    assert client(env).get("/v1/me/data/conversations").status_code == 401
    assert a.get("/v1/me/data/secrets").status_code == 404


def test_each_user_sees_only_their_files(env):
    a, b = client(env), client(env)
    signup(a)
    signup(b, "Ravi", "ravi@example.com")
    signin(a)
    signin(b, "ravi@example.com")
    up = a.post("/v1/chat-files", files={"files": ("notes.txt", b"A's private notes", "text/plain")})
    fid = up.json()["files"][0]["id"]
    assert a.get(f"/v1/chat-files/{fid}").status_code == 200
    assert b.get(f"/v1/chat-files/{fid}").status_code == 404
    assert b.get(f"/v1/chat-files/{fid}/text").status_code == 404
    assert b.delete(f"/v1/chat-files/{fid}").status_code == 404
    ctx = b.post("/v1/chat-files/context", json={"ids": [fid], "question": "summarize my notes", "force": True}).json()
    assert ctx["missing"] == [fid] and "private notes" not in ctx["system"]
    assert a.delete(f"/v1/chat-files/{fid}").status_code == 200


# ── forgot / reset ──────────────────────────────────────────────────────


def test_forgot_without_mail_setup_says_so(env):
    c = client(env)
    signup(c)
    r = c.post("/v1/auth/forgot", json={"email": "mahi@example.com"})
    assert r.status_code == 503 and "isn't set up" in r.json()["detail"]
    assert client(env).get("/v1/auth/config").json() == {"google_client_id": "", "mail": "none", "has_users": True, "remote": False, "cloud": False}


def test_reset_by_gmail_full_flow(env, monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=0):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, user, pw):
            sent.append(("login", user, pw))

        def send_message(self, msg):
            sent.append(("msg", msg["To"], msg["Subject"], msg.get_body(("plain",)).get_content()))

    monkeypatch.setattr(A.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("GMAIL_ADDRESS", "jarvis.owner@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    c = client(env)
    signup(c)
    old = client(env)
    signin(old)  # a session that the reset must end
    nobody = c.post("/v1/auth/forgot", json={"email": "nobody@example.com"})
    assert nobody.status_code == 404 and "no account with this email" in nobody.json()["detail"]
    assert sent == []  # and nothing is sent to an email without an account
    r = c.post("/v1/auth/forgot", json={"email": "Mahi@Example.com"})
    assert r.json() == {"ok": True, "method": "gmail", "code": False}  # the laptop still sends a link
    assert sent[0] == ("connect", "smtp.gmail.com", 465)
    assert sent[1] == ("login", "jarvis.owner@gmail.com", "abcdefghijklmnop")
    _, to, subject, body = sent[2]
    assert to == "mahi@example.com" and subject == "Reset your Jarvis password" and "Hi Mahisha R" in body
    link = next(w for w in body.split() if "/reset-password?token=" in w)
    assert link.startswith("http://localhost:8000/reset-password?token=")
    token = link.split("token=")[1]
    assert c.get("/v1/auth/reset/check", params={"token": token}).json()["email"] == "ma••@example.com"
    bad = c.post("/v1/auth/reset", json={"token": token, "password": "Newpass2027", "confirm": "Other2027x"})
    assert bad.status_code == 400
    ok = c.post("/v1/auth/reset", json={"token": token, "password": "Newpass2027", "confirm": "Newpass2027"})
    assert ok.status_code == 200
    assert old.get("/v1/ping").status_code == 401  # signed out everywhere
    again = c.post("/v1/auth/reset", json={"token": token, "password": "Third2028x", "confirm": "Third2028x"})
    assert again.status_code == 400 and "expired or was already used" in again.json()["detail"]
    assert signin(c).status_code == 401
    assert signin(c, pw="Newpass2027").status_code == 200


def test_many_people_on_one_network_can_each_reset(env, monkeypatch):
    sent = []
    monkeypatch.setattr(R, "send_reset_mail", lambda to, name, link: sent.append(to) or "gmail")
    monkeypatch.setenv("GMAIL_ADDRESS", "jarvis.owner@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "y")
    people = [f"person{i}@example.com" for i in range(9)]
    for i, email in enumerate(people):
        A.get_accounts().register(f"Person {i}", email, "Jarvis2026")
    for email in people:  # 9 different people behind one address
        assert client(env).post("/v1/auth/forgot", json={"email": email}).status_code == 200
    assert sent == people  # each link goes to its own inbox
    codes = [client(env).post("/v1/auth/forgot", json={"email": people[0]}).status_code for _ in range(5)]
    assert codes == [200] * 4 + [429]  # one inbox still can't be flooded


def test_reset_by_code_through_the_relay(env, monkeypatch):
    mails = []

    def relay(url, json=None, **kw):
        mails.append(json)
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(httpx, "post", relay)
    monkeypatch.setenv("GMAIL_RELAY_URL", "https://script.google.com/x")
    monkeypatch.setenv("GMAIL_RELAY_SECRET", "s3")
    c = client(env)
    signup(c)
    signup(c, name="Friend", email="friend@example.com")
    old = client(env)
    signin(old)

    def change(code, email="mahi@example.com", pw="Newpass2027"):
        return c.post("/v1/auth/reset-code", json={"email": email, "code": code, "password": pw, "confirm": pw})

    assert c.post("/v1/auth/forgot", json={"email": "mahi@example.com"}).json() == {"ok": True, "method": "gmail-relay", "code": True}
    m = mails[-1]
    code = m["subject"].split()[0]
    assert m["to"] == "mahi@example.com" and len(code) == 6 and code.isdigit() and code in m["text"]
    assert "http" not in m["text"] + m["html"] + m["subject"]  # no link for a filter to object to
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    assert change(wrong).status_code == 400
    assert change(code, email="friend@example.com").status_code == 400  # someone else's code
    assert change(code, pw="short").status_code == 400  # a weak password doesn't use the code up
    uid = A.get_accounts().by_email("mahi@example.com")["id"]
    guess = f"code:{uid}:{code}"  # codes can't be guessed through the unlimited link check
    assert c.get("/v1/auth/reset/check", params={"token": guess}).status_code == 400
    assert change(code).status_code == 200
    assert old.get("/v1/ping").status_code == 401
    assert change(code).status_code == 400  # once only
    assert signin(c, pw="Newpass2027").status_code == 200
    assert [change(wrong).status_code for _ in range(12)][-1] == 429


def test_reset_link_ignores_a_forged_host(env, monkeypatch):
    links = []
    monkeypatch.setattr(R, "send_reset_mail", lambda to, name, link: links.append(link) or "gmail")
    monkeypatch.setenv("GMAIL_ADDRESS", "x@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "y")
    c = TestClient(env, base_url="http://evil.example")
    signup(c)
    c.post("/v1/auth/forgot", json={"email": "mahi@example.com"}, headers={"origin": "http://evil.example"})
    assert links and links[0].startswith("http://localhost:8000/reset-password?token=")


def test_reset_by_formspree(env, monkeypatch):
    posts = []

    def fake_post(url, json=None, headers=None, timeout=0):
        posts.append((url, json, headers))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("FORMSPREE_FORM_ID", "https://formspree.io/f/xabcdefg")
    c = client(env)
    signup(c)
    assert c.post("/v1/auth/forgot", json={"email": "mahi@example.com"}).json()["method"] == "formspree"
    url, body, headers = posts[0]
    assert url == "https://formspree.io/f/xabcdefg" and headers["Accept"] == "application/json"
    assert body["email"] == "mahi@example.com" and "/reset-password?token=" in body["reset_link"]
    assert body["_subject"] == "Reset your Jarvis password"


def test_formspree_error_is_reported_plainly(env, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(422, json={"errors": [{"message": "Form not found"}]}))
    monkeypatch.setenv("FORMSPREE_FORM_ID", "bad")
    c = client(env)
    signup(c)
    r = c.post("/v1/auth/forgot", json={"email": "mahi@example.com"})
    assert r.status_code == 502 and "try again" in r.json()["detail"]


# ── Google ──────────────────────────────────────────────────────────────


def _google_transport(aud="cid.apps.googleusercontent.com", verified="true", email="mahi@example.com"):
    def handler(request: httpx.Request):
        if request.url.path.endswith("/tokeninfo"):
            if request.url.params.get("access_token") != "good-token":
                return httpx.Response(400, json={"error": "invalid_token"})
            return httpx.Response(200, json={"aud": aud, "azp": aud, "expires_in": "3500", "email": email, "email_verified": verified, "sub": "g-123"})
        return httpx.Response(200, json={"sub": "g-123", "email": email, "email_verified": verified == "true", "name": "Mahisha Google"})

    return httpx.MockTransport(handler)


@pytest.fixture
def google(monkeypatch):
    real = httpx.Client
    state = {"transport": _google_transport()}
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=state["transport"], **kw))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    return state


def test_google_creates_account_and_signs_in(env, google):
    c = client(env)
    assert c.get("/v1/auth/config").json()["google_client_id"] == "cid.apps.googleusercontent.com"
    r = c.post("/v1/auth/google", json={"access_token": "good-token"})
    assert r.status_code == 200 and r.json()["user"]["name"] == "Mahisha Google"
    assert c.get("/v1/ping").status_code == 200
    # no password: email sign-in explains to use Google
    assert "uses Google" in signin(client(env)).json()["detail"]


def test_google_links_to_existing_email_account(env, google):
    c = client(env)
    signup(c)
    r = c.post("/v1/auth/google", json={"access_token": "good-token"})
    assert r.json()["user"]["name"] == "Mahisha R" and r.json()["user"]["google"] is True
    assert signin(client(env)).status_code == 200  # password still works


def test_google_refuses_bad_tokens(env, google):
    c = client(env)
    assert c.post("/v1/auth/google", json={"access_token": "stolen"}).status_code == 401
    google["transport"] = _google_transport(aud="another-app.apps.googleusercontent.com")
    r = c.post("/v1/auth/google", json={"access_token": "good-token"})
    assert r.status_code == 401 and "wasn't made for Jarvis" in r.json()["detail"]
    google["transport"] = _google_transport(verified="false")
    assert "isn't verified" in c.post("/v1/auth/google", json={"access_token": "good-token"}).json()["detail"]


def test_google_not_set_up(env):
    r = client(env).post("/v1/auth/google", json={"access_token": "x"})
    assert r.status_code == 400 and "isn't set up" in r.json()["detail"]


# ── odds and ends ───────────────────────────────────────────────────────


def test_command_line_password_reset(env, monkeypatch, capsys):
    c = client(env)
    signup(c)
    answers = iter(["Fresh2027pw", "Fresh2027pw"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    assert A.main(["reset-password", "mahi@example.com"]) == 0
    assert signin(c, pw="Fresh2027pw").status_code == 200
    assert A.main(["list"]) == 0
    assert "Mahisha R <mahi@example.com>  (owner)" in capsys.readouterr().out


def test_csp_allows_google_sign_in_only():
    from openjarvis.server.middleware import CSP

    assert "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://accounts.google.com" in CSP
    assert "frame-src 'self' https://accounts.google.com" in CSP
