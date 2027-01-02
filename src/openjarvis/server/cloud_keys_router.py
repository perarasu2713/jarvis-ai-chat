"""Cloud keys from the browser page, and a "check all models" test.

The desktop app keeps cloud keys in secure storage. The browser page (port
8000) had no way to save one, so its Cloud Models tab stayed greyed out. These
endpoints let it save a key into ``~/.openjarvis/cloud-keys.env`` (the file the
server already reads).

Safety:
- only requests from this computer (127.0.0.1 / ::1) may save keys;
- only known key names are accepted;
- a saved key is never sent back, only whether it is set.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter(tags=["cloud-keys"])

KEY_NAMES = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENROUTER_API_KEY",
    "MINIMAX_API_KEY",
    "ATLASCLOUD_API_KEY",
    "NIM_API_KEY",
)


def _keys_file():
    from openjarvis.server import cloud_router

    return cloud_router._CLOUD_ENV_FILE


def _is_local(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


@router.get("/v1/cloud-keys/status")
async def key_status() -> Dict[str, bool]:
    """Which keys are set (never the keys themselves)."""
    from openjarvis.server.cloud_router import _load_keys

    keys = _load_keys()
    from openjarvis.server.fallback import nim_api_key

    out = {name: bool(keys.get(name)) for name in KEY_NAMES}
    out["NIM_API_KEY"] = bool(nim_api_key())
    for name in ("CLOUDFLARE_API_TOKEN", "TAVILY_API_KEY"):
        out[name] = bool(keys.get(name))
    return out


class KeyBody(BaseModel):
    key_name: str
    key_value: str = ""


@router.post("/v1/cloud-keys")
async def save_key(body: KeyBody, request: Request) -> Dict[str, Any]:
    """Save (or with an empty value, remove) one cloud key on this computer."""
    user = getattr(request.state, "user", None)
    if user is not None and not user.is_owner:
        raise HTTPException(
            status_code=403,
            detail="Only the owner of this Jarvis can change its AI keys.",
        )
    if not _is_local(request):
        raise HTTPException(403, "Keys can only be saved from this computer.")
    name = body.key_name.strip()
    if name not in KEY_NAMES:
        raise HTTPException(400, f"Unknown key name: {name}")
    value = body.key_value.strip()
    if value and not re.fullmatch(r"[A-Za-z0-9._\-]{10,300}", value):
        raise HTTPException(
            400, "That doesn't look like an API key (no spaces or quotes)."
        )
    path = _keys_file()
    lines: List[str] = []
    if path.exists():
        lines = [
            ln
            for ln in path.read_text(encoding="utf-8").splitlines()
            if ln.split("=", 1)[0].strip() != name
        ]
    if value:
        lines.append(f"{name}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    # this process may hold an older value in its environment
    if os.environ.get(name) and os.environ.get(name) != value:
        os.environ.pop(name, None)
    from openjarvis.server import fallback as _fb

    _fb._avail_cache["value"] = None  # a new key can change what's available
    if name == "NIM_API_KEY":
        from openjarvis.server import fallback

        if value:
            os.environ["NIM_API_KEY"] = value
        fallback._nim_cache["at"] = 0.0  # re-list NVIDIA models with the new key
        fallback._avail_cache["value"] = None
        fallback.warm_up()
    return {"key_name": name, "set": bool(value)}


# ── check all models ─────────────────────────────────────────────────────────


async def _check_chat(engine: Any, model: str, timeout: float) -> Dict[str, Any]:
    from openjarvis.core.types import Message, Role
    from openjarvis.server import fallback as fb

    started = time.time()
    msgs = [Message(role=Role.USER, content="Reply with just the word OK.")]
    text = ""
    try:

        async def run() -> str:
            got = ""
            async for tok in fb.open_model_stream(engine, model, msgs, 0.0, 64):
                got += tok
            return got

        text = await asyncio.wait_for(run(), timeout=timeout)
        if not text.strip():
            raise fb.EmptyAnswer("empty answer")
        fb.COOLDOWN.clear(model)
        return {
            "model": model,
            "ok": True,
            "ms": int((time.time() - started) * 1000),
            "reason": "",
        }
    except Exception as exc:
        reason, secs = fb.classify(exc)
        fb.COOLDOWN.put(model, secs, reason)
        return {
            "model": model,
            "ok": False,
            "ms": int((time.time() - started) * 1000),
            "reason": reason,
        }


@router.get("/v1/models/check")
async def check_models(request: Request) -> Dict[str, Any]:
    """Try each model in the backup chain once (one tiny request each)."""
    from openjarvis.server import fallback as fb

    avail = await fb.availability()
    engine = getattr(request.app.state, "engine", None)
    selected = request.query_params.get("model", "")
    chat = fb.plan(selected, fb.chat_chain(), avail)
    # cloud models at the same time; laptop models one by one (sharing the
    # GPU at once would make each look slower than it is)
    cloud = [m for m in chat if not fb.is_local_name(m)]
    local = [m for m in chat if fb.is_local_name(m)]
    cloud_results = await asyncio.gather(*[_check_chat(engine, m, 25.0) for m in cloud])
    by_model = {r["model"]: r for r in cloud_results}
    for m in local:
        by_model[m] = await _check_chat(engine, m, 90.0)
    results = [by_model[m] for m in chat]
    from openjarvis.server.chat_files import installed_vision_model, vision_models

    vision = [m for m in vision_models(False)]
    local_vision = await asyncio.to_thread(installed_vision_model)
    return {
        "chat": list(results),
        "vision": [
            {
                "model": local_vision or "local vision model (not installed)",
                "ok": bool(local_vision),
            }
            if m == "local"
            else {"model": m, "ok": None}
            for m in vision
        ],
        "keys": await key_status(),
    }
