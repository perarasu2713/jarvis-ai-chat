# ruff: noqa: E501
"""Safe public access through a tunnel (Tailscale Funnel, Cloudflare Tunnel).

A tunnel delivers internet visitors to the server from 127.0.0.1, so without
care every visitor would look like "this computer" and pass the
localhost-only checks (reading folders from disk, API keys). Two guards:

1. ProxyClientMiddleware (outermost): a request that came through a proxy
   (X-Forwarded-For / Forwarded / Tailscale-Funnel-Request headers) or that
   names any host other than this computer is given the visitor's address
   instead of 127.0.0.1, and https when the visitor used https. Every
   existing "is this local?" check then treats it as a remote visitor.

2. remote_denied() (called by the sign-in middleware): signed-in visitors
   from the internet who are not the owner can use the chat features only
   (chat, files, pictures, voice, research), within fair-use limits. The
   owner's settings, keys, agents, connectors and logs stay private.
"""

from __future__ import annotations

import ipaddress
import os
import threading
import time
from typing import Dict, List, Optional, Tuple

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver"}
# a stand-in address for a visitor whose real address wasn't passed on
UNKNOWN_VISITOR = "203.0.113.250"


def _headers(scope) -> Dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}


def _host_name(host: str) -> str:
    host = (host or "").strip().lower()
    if host.startswith("["):  # [::1]:8000
        return host[1:].split("]", 1)[0]
    if host.count(":") == 1:
        return host.rsplit(":", 1)[0]
    return host


def _visitor_ip(h: Dict[str, str]) -> str:
    for raw in (h.get("x-forwarded-for", ""), h.get("x-real-ip", "")):
        for part in raw.split(","):
            part = part.strip()
            try:
                ip = ipaddress.ip_address(part)
            except ValueError:
                continue
            if not ip.is_loopback:
                return str(ip)
    return UNKNOWN_VISITOR


def on_cloud_host() -> bool:
    """Set by deploy/render/start.sh: nobody is ever "at this computer"."""
    return os.environ.get("JARVIS_CLOUD_HOST", "") == "1"


def came_through_proxy(h: Dict[str, str]) -> bool:
    if any(k in h for k in ("x-forwarded-for", "forwarded", "x-forwarded-host", "tailscale-funnel-request", "cf-connecting-ip")):
        return True
    if on_cloud_host():
        return True
    return _host_name(h.get("host", "")) not in LOCAL_HOSTS


class ProxyClientMiddleware:
    """Pure ASGI, so it also covers WebSockets and runs before everything."""

    def __init__(self, app) -> None:  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send):  # noqa: ANN001
        if scope.get("type") in ("http", "websocket"):
            h = _headers(scope)
            if came_through_proxy(h):
                scope = dict(scope)
                ip = h.get("cf-connecting-ip") or _visitor_ip(h)
                scope["client"] = (ip, 0)
                scope.setdefault("state", {})
                scope["jarvis_remote"] = True
                if h.get("x-forwarded-proto", "").lower() == "https" or _host_name(h.get("host", "")).endswith(".ts.net"):
                    scope["scheme"] = "wss" if scope["type"] == "websocket" else "https"
        await self.app(scope, receive, send)


def is_remote(request) -> bool:  # noqa: ANN001
    return bool(request.scope.get("jarvis_remote"))


# ── what internet visitors (not the owner) may use ──────────────────────

# (method or "*", path prefix)
VISITOR_ALLOWED: List[Tuple[str, str]] = [
    ("*", "/v1/auth/"),
    ("*", "/v1/me/data/"),  # their own saved chats
    ("GET", "/v1/info"),
    ("POST", "/v1/chat/completions"),
    ("GET", "/v1/models"),
    ("*", "/v1/chat-files"),
    ("*", "/v1/images"),
    ("*", "/v1/speech"),
    ("POST", "/api/research"),
    ("GET", "/v1/cloud-keys/status"),
    ("GET", "/health"),
    ("GET", "/v1/health"),
]
# never for visitors, even under an allowed prefix
VISITOR_BLOCKED = ("/v1/chat-files/folder/local",)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


# fair use per visitor: (method, path prefix) -> (limit, window seconds, message)
def _limits() -> List[Tuple[str, str, int, int, str]]:
    return [
        ("POST", "/v1/chat/completions", _env_int("JARVIS_VISITOR_CHATS_PER_HOUR", 40), 3600,
         "You've sent a lot of messages this hour. Please try again a little later."),
        ("POST", "/v1/images/generate", _env_int("JARVIS_VISITOR_PICTURES_PER_DAY", 10), 86400,
         "You've reached today's picture limit. Please try again tomorrow."),
        ("POST", "/api/research", _env_int("JARVIS_VISITOR_RESEARCH_PER_DAY", 10), 86400,
         "You've reached today's Deep Research limit. Please try again tomorrow."),
        ("POST", "/v1/speech", _env_int("JARVIS_VISITOR_SPEECH_PER_HOUR", 120), 3600,
         "Too many voice requests this hour. Please try again a little later."),
    ]


VISITOR_UPLOAD_MB_PER_DAY = _env_int("JARVIS_VISITOR_UPLOAD_MB_PER_DAY", 200)

_lock = threading.Lock()
_hits: Dict[str, List[float]] = {}
_upload: Dict[str, Tuple[str, int]] = {}


def _over(key: str, limit: int, window: int) -> bool:
    now = time.time()
    with _lock:
        hits = [t for t in _hits.get(key, []) if now - t < window]
        if len(hits) >= limit:
            _hits[key] = hits
            return True
        hits.append(now)
        _hits[key] = hits
        return False


def _upload_over(user_id: int, nbytes: int) -> bool:
    day = time.strftime("%Y-%m-%d")
    with _lock:
        d, used = _upload.get(str(user_id), (day, 0))
        if d != day:
            used = 0
        if used + nbytes > VISITOR_UPLOAD_MB_PER_DAY * 1024 * 1024:
            return True
        _upload[str(user_id)] = (day, used + nbytes)
        return False


def remote_denied(request, user) -> Optional[Tuple[int, str]]:  # noqa: ANN001
    """(status, message) when this visitor may not do this; None when fine."""
    if not is_remote(request) or getattr(user, "is_owner", False):
        return None
    path, method = request.url.path, request.method
    if path.startswith(VISITOR_BLOCKED) or not any(
        (m == "*" or m == method) and (path == p or path.startswith(p.rstrip("/") + "/") or (p.endswith("/") and path.startswith(p)))
        for m, p in VISITOR_ALLOWED
    ):
        return 403, "This part of Jarvis is only available to its owner."
    for m, p, limit, window, msg in _limits():
        if method == m and path.startswith(p) and _over(f"{user.id}:{p}", limit, window):
            return 429, msg
    if method in ("POST", "PUT") and path.startswith("/v1/chat-files"):
        try:
            size = int(request.headers.get("content-length") or 0)
        except ValueError:
            size = 0
        if size and _upload_over(user.id, size):
            return 429, f"You've uploaded the daily limit of {VISITOR_UPLOAD_MB_PER_DAY} MB. Please try again tomorrow."
    return None


def reset_limits() -> None:
    with _lock:
        _hits.clear()
        _upload.clear()
