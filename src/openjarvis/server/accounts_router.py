# ruff: noqa: E501
"""Sign-up, sign-in, Google, password reset, and per-user data (chats).

Also the middleware that lets only signed-in users use the API.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Iterable, Optional, Tuple
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from openjarvis.server import accounts as acc_mod
from openjarvis.server.accounts import (
    SESSION_COOKIE,
    current_user,
    get_accounts,
    mail_method,
    send_reset_code,
    send_reset_mail,
    sends_codes,
    service_token,
    settings,
    verify_google,
)

logger = logging.getLogger("openjarvis.server.accounts")
# shows in the host's log page (Render > Logs) next to the request lines
server_log = logging.getLogger("uvicorn.error")

router = APIRouter(prefix="/v1/auth", tags=["accounts"])
data_router = APIRouter(prefix="/v1/me", tags=["accounts"])

DATA_KEYS = {"conversations", "chat-files"}
MAX_DATA = 25 * 1024 * 1024
_save_locks = [threading.Lock() for _ in range(16)]


# ── simple rate limit (per client + action) ─────────────────────────────

_hits: Dict[str, Deque[float]] = defaultdict(deque)
_hits_lock = threading.Lock()


def _limited(key: str, limit: int, window: float) -> bool:
    now = time.time()
    with _hits_lock:
        q = _hits[key]
        while q and q[0] < now - window:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False


def reset_rate_limits() -> None:
    with _hits_lock:
        _hits.clear()


def _client(request: Request) -> str:
    return request.client.host if request.client else "?"


# ── cookies ─────────────────────────────────────────────────────────────


def _set_session(response: Response, request: Request, token: str, seconds: int, remember: bool) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=seconds if remember else None,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )


def _session_token(request: Request) -> str:
    return request.cookies.get(SESSION_COOKIE, "")


def _signed_in(request: Request):
    user = get_accounts().session_user(_session_token(request))
    if not user:
        raise HTTPException(status_code=401, detail="Please sign in.")
    return user


# ── models ──────────────────────────────────────────────────────────────


class RegisterBody(BaseModel):
    name: str
    email: str
    password: str
    confirm: str


class LoginBody(BaseModel):
    email: str
    password: str
    remember: bool = True


class GoogleBody(BaseModel):
    access_token: str
    remember: bool = True


class ForgotBody(BaseModel):
    email: str


class ResetBody(BaseModel):
    token: str
    password: str
    confirm: str


class ResetCodeBody(BaseModel):
    email: str
    code: str
    password: str
    confirm: str


class WelcomeBody(BaseModel):
    today: str = ""


class DataBody(BaseModel):
    value: str
    base: float = 0  # the save this browser's copy is based on


# ── endpoints ───────────────────────────────────────────────────────────


@router.get("/config")
async def auth_config(request: Request):
    from openjarvis.server.public_access import is_remote, on_cloud_host

    cfg = settings()
    return {
        "google_client_id": cfg.get("GOOGLE_CLIENT_ID", ""),
        "mail": mail_method(cfg),
        "has_users": get_accounts().count() > 0,
        # true when this page was opened through the public link (the start
        # script checks this before sharing the link)
        "remote": is_remote(request),
        # a cloud host has no local models: the page hides Private mode
        "cloud": on_cloud_host(),
    }


@router.post("/register", status_code=201)
async def register(body: RegisterBody, request: Request):
    if _limited(f"register:{_client(request)}", 10, 3600):
        raise HTTPException(status_code=429, detail="Too many sign-ups from this device. Try again later.")
    if body.password != body.confirm:
        raise HTTPException(status_code=400, detail="The two passwords don't match.")
    try:
        user = await asyncio.to_thread(get_accounts().register, body.name, body.email, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    logger.info("New Jarvis account created (id %s)", user.id)
    return {"ok": True, "email": user.email}


@router.post("/login")
async def login(body: LoginBody, request: Request, response: Response):
    email = body.email.strip().lower()
    if _limited(f"login:{_client(request)}:{email}", 8, 900) or _limited(f"login:{_client(request)}", 40, 900):
        raise HTTPException(status_code=429, detail="Too many attempts. Wait a few minutes and try again.")
    user = await asyncio.to_thread(get_accounts().login, email, body.password)
    if not user:
        row = get_accounts().by_email(email)
        if row and not row["password_hash"]:
            raise HTTPException(status_code=401, detail="This account uses Google. Choose Continue with Google.")
        raise HTTPException(status_code=401, detail="That email and password don't match.")
    token, seconds = get_accounts().new_session(user.id, body.remember)
    _set_session(response, request, token, seconds, body.remember)
    return {"user": user.public()}


@router.post("/google")
async def google(body: GoogleBody, request: Request, response: Response):
    client_id = settings().get("GOOGLE_CLIENT_ID", "")
    if not client_id:
        raise HTTPException(status_code=400, detail="Google sign-in isn't set up on this Jarvis yet.")
    if _limited(f"google:{_client(request)}", 20, 900):
        raise HTTPException(status_code=429, detail="Too many attempts. Wait a few minutes and try again.")
    try:
        info = await asyncio.to_thread(verify_google, body.access_token, client_id)
        user = await asyncio.to_thread(get_accounts().google_login, info["email"], info["name"], info["sub"])
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except Exception as exc:
        logger.warning("Google sign-in failed: %s", exc)
        raise HTTPException(status_code=502, detail="Couldn't reach Google. Check your internet connection and try again.") from None
    token, seconds = get_accounts().new_session(user.id, body.remember)
    _set_session(response, request, token, seconds, body.remember)
    return {"user": user.public()}


@router.post("/logout")
async def logout(request: Request, response: Response):
    token = _session_token(request)
    if token:
        get_accounts().end_session(token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
async def me(request: Request):
    return {"user": _signed_in(request).public()}


@router.post("/welcome")
async def welcome(body: WelcomeBody, request: Request):
    user = _signed_in(request)
    first = get_accounts().welcome(user.id, body.today)
    return {"first_today": first, "name": user.name}


def _public_url(request: Request) -> str:
    configured = settings().get("JARVIS_PUBLIC_URL", "").rstrip("/")
    if configured:
        return configured
    # only trust the address bar for this computer's own addresses
    host = request.url.hostname or ""
    if host in ("localhost", "127.0.0.1", "::1"):
        return str(request.base_url).rstrip("/")
    return "http://localhost:8000"


@router.post("/forgot")
async def forgot(body: ForgotBody, request: Request):
    email = body.email.strip().lower()
    # a whole home, office or college can share one internet address, so the
    # per-address limit is roomy; the per-email one protects each inbox
    if _limited(f"forgot:{_client(request)}", 30, 3600):
        raise HTTPException(status_code=429, detail="Too many reset requests from this network. Try again in an hour.")
    method = mail_method()
    if method == "none":
        raise HTTPException(
            status_code=503,
            detail="Password reset by email isn't set up on this Jarvis yet. Ask the owner of this Jarvis to reset your password.",
        )
    row = await asyncio.to_thread(get_accounts().by_email, email)
    if not row:
        # Say so: a silent "check your email" leaves people waiting for a mail
        # that never comes. The sign-up page already tells whether an email is
        # taken, so this gives nothing new away.
        server_log.info("Password reset: no account with that email, nothing sent")
        raise HTTPException(
            status_code=404,
            detail="There's no account with this email here. Check the spelling, or sign up first.",
        )
    if _limited(f"forgot:{email}", 5, 3600):
        raise HTTPException(status_code=429, detail="We've already sent several links to this email. Check your inbox and spam, or try again in an hour.")
    by_code = sends_codes(method)
    try:
        if by_code:
            code = get_accounts().new_reset_code(row["id"])
            await asyncio.to_thread(send_reset_code, row["email"], row["name"], code)
        else:
            link = f"{_public_url(request)}/reset-password?token={get_accounts().new_reset(row['id'])}"
            await asyncio.to_thread(send_reset_mail, row["email"], row["name"], link)
    except Exception as exc:
        server_log.warning("Password reset: email for account %s was NOT sent: %s", row["id"], exc)
        raise HTTPException(status_code=502, detail="Couldn't send the email just now. Please try again in a minute.") from None
    server_log.info("Password reset: email for account %s accepted by %s", row["id"], method)
    return {"ok": True, "method": method, "code": by_code}


@router.post("/reset-code")
async def reset_by_code(body: ResetCodeBody, request: Request):
    email = body.email.strip().lower()
    if body.password != body.confirm:
        raise HTTPException(status_code=400, detail="The two passwords don't match.")
    problem = acc_mod.password_problem(body.password)
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    # ten guesses an hour per email at a million possible codes
    if _limited(f"reset-code:{email}", 10, 3600) or _limited(f"reset-code:{_client(request)}", 60, 3600):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in an hour.")
    try:
        user = await asyncio.to_thread(get_accounts().use_reset_code, email, body.code, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"ok": True, "email": user.email}


@router.get("/reset/check")
async def reset_check(token: str = ""):
    user = get_accounts().reset_user(token)
    if not user:
        raise HTTPException(status_code=400, detail="This reset link has expired or was already used. Ask for a new one.")
    name, _, domain = user.email.partition("@")
    return {"ok": True, "email": f"{name[:2]}{'•' * max(1, len(name) - 2)}@{domain}"}


@router.post("/reset")
async def reset(body: ResetBody, request: Request):
    if _limited(f"reset:{_client(request)}", 20, 3600):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    if body.password != body.confirm:
        raise HTTPException(status_code=400, detail="The two passwords don't match.")
    try:
        user = await asyncio.to_thread(get_accounts().use_reset, body.token, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"ok": True, "email": user.email}


# ── per-user data (chats live here, only for their owner) ───────────────


@data_router.get("/data/{key}")
async def get_data(key: str, request: Request, since: float = 0):
    """``since``: only send the data if it was saved after that time."""
    user = _signed_in(request)
    if key not in DATA_KEYS:
        raise HTTPException(status_code=404, detail="Unknown data")
    if since:
        updated = await asyncio.to_thread(get_accounts().data_updated, user.id, key)
        if updated <= since:
            return {"value": None, "updated": updated, "unchanged": True}
    got = get_accounts().get_data(user.id, key)
    return {"value": got[0] if got else None, "updated": got[1] if got else 0}


@data_router.put("/data/{key}")
async def put_data(key: str, body: DataBody, request: Request):
    user = _signed_in(request)
    if key not in DATA_KEYS:
        raise HTTPException(status_code=404, detail="Unknown data")
    if len(body.value) > MAX_DATA:
        raise HTTPException(status_code=413, detail="Too much data to save.")
    value = body.value
    if key != "conversations":
        updated = await asyncio.to_thread(get_accounts().put_data, user.id, key, value)
        return {"ok": True, "updated": updated}

    # chats made on another device since this browser loaded are kept too
    def save() -> Tuple[float, str]:
        from openjarvis.server.chat_memory import merge_stores

        with _save_locks[user.id % len(_save_locks)]:
            merged = value
            # nothing was saved elsewhere since this browser last had everything:
            # there is nothing to join (the usual case, and much faster)
            if not body.base or abs(get_accounts().data_updated(user.id, key) - body.base) > 0.002:
                had = get_accounts().get_data(user.id, key)
                merged = merge_stores(had[0] if had else None, value)
            if len(merged) > MAX_DATA:
                merged = value
            return get_accounts().put_data(user.id, key, merged), merged

    updated, merged = await asyncio.to_thread(save)
    # the page shows the other device's chats as soon as it gets them back
    return {"ok": True, "updated": updated, **({"value": merged} if merged != value else {})}


# ── the gate ────────────────────────────────────────────────────────────

_OPEN_AUTH = {"/v1/auth/config", "/v1/auth/register", "/v1/auth/login", "/v1/auth/google",
              "/v1/auth/logout", "/v1/auth/forgot", "/v1/auth/reset", "/v1/auth/reset/check", "/v1/auth/reset-code"}


def _protected(path: str) -> bool:
    return (
        path.startswith("/v1/")
        or path.startswith("/api/")
        or path == "/metrics"
        or path.startswith("/metrics/")
        or path in ("/openapi.json", "/docs", "/redoc")
        or path.startswith("/docs/")
        or path.startswith("/redoc/")
    )


def _origin_ok(request: Request, allowed: Iterable[str]) -> bool:
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return origin != "null"
    o = urlsplit(origin)
    host = request.headers.get("host", "")
    if o.netloc == host:
        return True
    # behind a tunnel the public address arrives as X-Forwarded-Host
    fwd = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    if fwd and o.netloc == fwd:
        return True
    public = settings().get("JARVIS_PUBLIC_URL", "").rstrip("/")
    if public and origin.rstrip("/") == public:
        return True
    return origin.rstrip("/") in allowed


class UserAuthMiddleware(BaseHTTPMiddleware):
    """Only signed-in users (or tools holding the service token) reach the API."""

    def __init__(self, app, api_key: str = "", allowed_origins: Optional[Iterable[str]] = None) -> None:  # noqa: ANN001
        super().__init__(app)
        self._tokens = [t for t in (service_token(), api_key or os.environ.get("OPENJARVIS_API_KEY", "")) if t]
        self._allowed = {o.rstrip("/") for o in (allowed_origins or []) if o and o != "*"}

    async def dispatch(self, request: Request, call_next):  # noqa: ANN001
        path = request.url.path
        if request.method == "OPTIONS" or not _protected(path):
            return await call_next(request)
        unsafe = request.method not in ("GET", "HEAD")
        # another website open in the same browser must not act for the user
        if unsafe and not _origin_ok(request, self._allowed):
            return JSONResponse({"detail": "Request from another site was blocked."}, status_code=403)
        if path in _OPEN_AUTH:
            return await call_next(request)
        auth = request.headers.get("authorization", "")
        scheme, _, presented = auth.partition(" ")
        if scheme.lower() == "bearer" and presented and any(
            secrets.compare_digest(presented.encode(), t.encode()) for t in self._tokens
        ):
            return await call_next(request)
        user = get_accounts().session_user(request.cookies.get(SESSION_COOKIE, ""))
        if user is None:
            return JSONResponse({"detail": "Please sign in."}, status_code=401)
        from openjarvis.server.public_access import remote_denied

        denied = remote_denied(request, user)
        if denied:
            return JSONResponse({"detail": denied[1]}, status_code=denied[0])
        request.state.user = user
        tok = current_user.set(user)
        try:
            return await call_next(request)
        finally:
            current_user.reset(tok)


def websocket_signed_in(websocket) -> bool:  # noqa: ANN001
    """WebSockets skip HTTP middleware: check the session cookie or token here."""
    if not getattr(websocket.app.state, "user_auth", False):
        return True
    auth = websocket.headers.get("authorization", "")
    scheme, _, presented = auth.partition(" ")
    if scheme.lower() == "bearer" and presented and secrets.compare_digest(presented.encode(), service_token().encode()):
        return True
    return get_accounts().session_user(websocket.cookies.get(SESSION_COOKIE, "")) is not None


__all__ = ["router", "data_router", "UserAuthMiddleware", "websocket_signed_in", "acc_mod"]
