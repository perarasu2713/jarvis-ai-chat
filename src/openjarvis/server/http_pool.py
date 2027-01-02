# ruff: noqa: E501
"""One HTTPS client for the AI services, kept open.

Making a new client loads the certificate store and then needs a new secure
connection: about a tenth of a second of processor time, which is a full
second on a small cloud server. Every message paid that, some several times.
"""

from __future__ import annotations

import asyncio
import weakref
from contextlib import asynccontextmanager
from typing import AsyncIterator

import httpx

_clients: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def client() -> httpx.AsyncClient:
    """The client of the running event loop (made on first use)."""
    loop = asyncio.get_running_loop()
    c = _clients.get(loop)
    if c is None or c.is_closed:
        c = httpx.AsyncClient(
            timeout=httpx.Timeout(180, connect=10),
            limits=httpx.Limits(max_connections=40, max_keepalive_connections=12, keepalive_expiry=240),
        )
        _clients[loop] = c
    return c


@asynccontextmanager
async def shared() -> AsyncIterator[httpx.AsyncClient]:
    """Use like ``async with httpx.AsyncClient()``; it isn't closed after."""
    yield client()
