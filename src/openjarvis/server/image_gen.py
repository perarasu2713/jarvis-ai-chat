# ruff: noqa: E501
"""Make pictures from what the user asks for.

1. Plan: a fast text model (Gemini, else an NVIDIA model) turns the request,
   in any language, into a detailed English prompt for the image model, picks
   the shape (square / landscape / portrait) and how many pictures, applies a
   change to the previous picture ("make it blue"), and refuses unsafe asks.
   Without a planner, the request itself is used.
2. Draw: free engines, best first, each tried until one works:
     - Cloudflare Workers AI (free 10,000 "neurons" a day; needs a free
       account): FLUX.2 [klein] 9B for the first few pictures of the day (the
       best free quality), then FLUX.2 [klein] 4B, then FLUX.1 [schnell]
     - NVIDIA FLUX.1-dev, then FLUX.1-schnell (the NVIDIA key Jarvis already has)
     - Pollinations FLUX (free; a key from enter.pollinations.ai removes the
       watermark and the one-picture-per-15-seconds limit)
     - Gemini image models only if JARVIS_IMAGE_GEMINI=1 (they usually need billing)
   JARVIS_IMAGE_ENGINES="cf-klein-4b,nim-dev,pollinations" changes the order.
3. Check: Gemini looks at the picture and scores how well it matches the
   request. A poor match is drawn once more with the missing details stressed,
   and the better picture is kept.

Pictures are saved in ~/.openjarvis/generated_images with the owner's id and
are only served back to that user.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import secrets
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from openjarvis.server.http_pool import shared

logger = logging.getLogger("openjarvis.server.image_gen")

SIZES = {"square": (1024, 1024), "landscape": (1344, 768), "portrait": (768, 1344)}
# NVIDIA retired its hosted FLUX models (they answer 410 Gone), so they are
# only tried if listed in JARVIS_IMAGE_ENGINES.
DEFAULT_ENGINES = ["cf-klein-9b", "cf-klein-4b", "cf-schnell", "pollinations"]
# Cloudflare models: name -> (model id, how the request is sent)
CF_MODELS = {
    "cf-klein-9b": ("@cf/black-forest-labs/flux-2-klein-9b", "form"),
    "cf-klein-4b": ("@cf/black-forest-labs/flux-2-klein-4b", "form"),
    "cf-flux2-dev": ("@cf/black-forest-labs/flux-2-dev", "form"),
    "cf-schnell": ("@cf/black-forest-labs/flux-1-schnell", "json"),
}
# The best model costs about 1,400 of the 10,000 free daily neurons per
# picture: use it for the first few pictures each day, then the 4B model
# (about 100 neurons a picture) so the free allowance lasts all day.
BEST_PER_DAY = int(os.environ.get("JARVIS_IMAGE_BEST_PER_DAY", "5") or 5)
PLANNER_MODEL = os.environ.get("JARVIS_IMAGE_PLANNER", "gemini-flash-lite-latest")
GEMINI_IMAGE_MODELS = ["gemini-3.1-flash-lite-image", "gemini-2.5-flash-image"]
MAX_IMAGES = 4

# ── recognising a request for a picture ─────────────────────────────────

_NOUNS = (
    r"images?|pictures?|pics?|photos?|photographs?|drawings?|illustrations?|paintings?|artworks?|art|"
    r"logos?|posters?|wallpapers?|sketch(?:es)?|icons?|banners?|thumbnails?|portraits?|cartoons?|anime|"
    r"avatars?|stickers?|memes?|flyers?|graphics?|clip ?art|infographics?|comics?|renders?|"
    r"selfies?|digital art|pixel art|concept art|mascots?|emblems?|book covers?|album covers?|cover art"
)
_CREATE = (
    r"generate|create|make|draw|design|paint|sketch|render|produce|illustrate|imagine|visuali[sz]e|craft|"
    r"show me|give me|send me|get me|i want|i need|i would like|i'd like|can i (?:get|have)|need|want"
)
_ASK_PICTURE = re.compile(
    rf"\b(?:{_CREATE})\b(?:\W+[\w'-]+){{0,7}}?\W+(?:{_NOUNS})\b"
    rf"|^\W*(?:(?:please|pls|plz|jarvis|hey|ok|okay|now|can you|could you|will you|would you)\W+)*"
    r"(?:draw|paint|sketch|illustrate)\b"
    rf"|^\W*(?:an?\s+|the\s+)?(?:{_NOUNS})\s+(?:of|for|with|showing)\b"
    # Tamil / Hindi / Malayalam / Telugu / Kannada words for picture + make/show
    r"|(?:படம்|படத்தை|புகைப்படம்|ஓவியம்|चित्र|तस्वीर|फोटो|इमेज|ചിത്രം|చిత్రం|ಚಿತ್ರ)[\s\S]{0,40}"
    r"(?:வரை|உருவாக்க|காட்டு|தயார்|போடு|வேண்டும்|बना|दिखा|चाहिए|വരയ്ക്ക|ഉണ്ടാക്ക|గీయ|తయారు|ಮಾಡ|generate|create|make|draw)",
    re.I,
)
# about a picture they have, or about making pictures in general: not a request to draw
_NOT_A_DRAWING = re.compile(
    r"\b(?:how (?:to|do|can|should|would)|tutorial|steps to|code|program|script|python|javascript|java|html|css|"
    r"function|api|library|explain|what is|what are|what's|describe|analy[sz]e|summari[sz]e|read|extract|ocr|caption|"
    r"(?:in|from|of) (?:this|the|my|that) (?:attached |uploaded )?(?:image|picture|photo|pic|screenshot)|"
    r"this (?:image|picture|photo|pic|screenshot)|attached|uploaded|which (?:tool|app|software|website)|"
    r"best (?:tool|app|software|website)|prompt for)\b",
    re.I,
)
# a short change to the last picture ("make it blue", "add a hat", "again")
_CHANGE = re.compile(
    r"^\W*(?:now|but|instead)\b|^\W*(?:(?:ok|okay|please|pls|can you|could you|also|and|then|jarvis)\W+)*"
    r"(?:make|change|add|remove|put|turn|give|use|replace|without|with|more|less|same|another|again|redo|"
    r"regenerate|re-?draw|try again|one more|different|instead|darker|lighter|brighter|bigger|smaller|zoom|"
    r"colou?r|style|set|place|let|show|keep|fix|edit|update|switch|in (?:a |an )?\w+ style|like)\b",
    re.I,
)


def wants_picture(text: str, after_picture: bool = False) -> bool:
    """A request to draw something (or, right after a picture, a change to it)."""
    t = (text or "").strip()
    if not t or len(t) > 2000:
        return False
    if _ASK_PICTURE.search(t) and not _NOT_A_DRAWING.search(t):
        return True
    return bool(after_picture and len(t.split()) <= 30 and _CHANGE.search(t) and not _NOT_A_DRAWING.search(t))


# ── keys ─────────────────────────────────────────────────────────────────


def _keys() -> Dict[str, str]:
    try:
        from openjarvis.server.cloud_router import _load_keys

        return _load_keys()
    except Exception:
        return {}


def _gemini_key() -> str:
    k = _keys()
    return k.get("GEMINI_API_KEY") or k.get("GOOGLE_API_KEY", "")


def _nim_key() -> str:
    try:
        from openjarvis.server.fallback import nim_api_key

        return nim_api_key()
    except Exception:
        return os.environ.get("NIM_API_KEY", "")


def _gemini_base() -> str:
    return os.environ.get("OPENJARVIS_GEMINI_BASE", "https://generativelanguage.googleapis.com").rstrip("/")


def _nim_image_base() -> str:
    return os.environ.get("JARVIS_NIM_IMAGE_BASE", "https://ai.api.nvidia.com/v1/genai").rstrip("/")


def _nim_chat_base() -> str:
    return os.environ.get("NIM_HOST", "https://integrate.api.nvidia.com").rstrip("/")


def _pollinations_base() -> str:
    return os.environ.get("JARVIS_POLLINATIONS_BASE", "").rstrip("/")


# ── planning ─────────────────────────────────────────────────────────────


@dataclass
class Plan:
    image: bool = True
    refuse: str = ""
    prompt: str = ""
    shape: str = "square"
    count: int = 1
    title: str = ""
    planned_by: str = ""


PLANNER_RULES = """You prepare requests for a text-to-image model (FLUX). Read the user's message (any language) and reply with JSON only:
{"image": true or false, "refuse": "", "prompt": "", "shape": "square" | "landscape" | "portrait", "count": 1, "title": ""}

- "image": false when the user is not asking you to make a picture now (for example they ask how to make one, ask which app to use, ask about a picture they attached, or want code). Then leave the rest empty.
- "refuse": a short, kind reason in the user's language if the picture would be sexual or nude, would show a minor in any suggestive way, would be gory, would show a real, named person in a sexual, violent or humiliating scene, or would promote hate. Otherwise "".
- "prompt": in English, 40 to 120 words. Keep EVERY detail the user gave exactly: subjects, how many, colours, positions, clothing, setting, mood, era, style and any words to appear (put those words in double quotes, spelled exactly). Then add only what makes it a good picture without changing the meaning: composition, lighting, background, camera or art medium. If no style is asked, choose the one that fits (a realistic photograph for real things; a clean flat vector for logos and icons; a poster layout for posters). Never add text, people or objects the user did not ask for. For a logo, ask for a simple, centred design on a plain background.
- If a PREVIOUS PICTURE PROMPT is given and the message changes or continues it ("make it blue", "add a dog", "again", "now at night"), write the full previous prompt again with only that change applied. If the message asks for a new, unrelated picture, ignore the previous one.
- "shape": "landscape" for desktop wallpapers, banners, thumbnails, scenery and wide scenes; "portrait" for phone wallpapers, posters, book covers and full-body people; otherwise "square". Follow any size or ratio the user names.
- "count": how many pictures they asked for (1 to 4; default 1).
- "title": 2 to 6 words naming the picture, in the language the USER MESSAGE is written in (an English message gets an English title)."""


def _parse_json(raw: str) -> Dict[str, Any]:
    try:
        return json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw or "", re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    return {}


async def _gemini_json(client: httpx.AsyncClient, system: str, parts: List[Dict[str, Any]], model: str = PLANNER_MODEL) -> Dict[str, Any]:
    key = _gemini_key()
    if not key:
        raise RuntimeError("no Gemini key")
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json", "maxOutputTokens": 4096},
    }
    url = f"{_gemini_base()}/v1beta/models/{model}:generateContent"
    last = ""
    for thinking in ({"thinkingBudget": 0}, None):
        payload = json.loads(json.dumps(body))
        if thinking:
            payload["generationConfig"]["thinkingConfig"] = thinking
        r = await client.post(url, json=payload, headers={"x-goog-api-key": key}, timeout=25)
        if r.status_code == 400 and thinking:
            continue  # this model doesn't take that setting
        r.raise_for_status()
        cand = (r.json().get("candidates") or [{}])[0]
        raw = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if not p.get("thought"))
        out = _parse_json(raw)
        if out:
            return out
        last = f"no JSON (finish: {cand.get('finishReason')})"
    raise RuntimeError(f"Gemini gave {last or 'no answer'}")


async def _nim_json(client: httpx.AsyncClient, system: str, user: str) -> Dict[str, Any]:
    key = _nim_key()
    if not key:
        raise RuntimeError("no NVIDIA key")
    models: List[str] = []
    try:
        from openjarvis.server import fallback as fb

        models = [m for m in fb.chat_chain() if "/" in m and not fb.is_local_name(m)]
    except Exception:
        pass
    models = models[:2] or ["meta/llama-3.3-70b-instruct"]
    last: Exception = RuntimeError("no model")
    for model in models:
        try:
            body = {
                "model": model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "max_tokens": 900,
                "temperature": 0.3,
                "chat_template_kwargs": {"enable_thinking": False},
            }
            r = await client.post(f"{_nim_chat_base()}/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
            if r.status_code == 400:
                body.pop("chat_template_kwargs")
                r = await client.post(f"{_nim_chat_base()}/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
            r.raise_for_status()
            text = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            out = _parse_json(re.sub(r"<think>.*?</think>", "", text, flags=re.S))
            if out:
                return out
        except Exception as exc:  # try the next model
            last = exc
    raise last


planner_errors: Dict[str, str] = {}

_COUNT_WORDS = {"two": 2, "three": 3, "four": 4, "2": 2, "3": 3, "4": 4}


def plan_by_rules(request: str, previous: str = "") -> Plan:
    """No planner reachable: draw what was asked, cleaned of the command words."""
    t = request.strip()
    m = re.search(r"\b(two|three|four|[234])\s+(?:different\s+)?(?:images?|pictures?|photos?|versions?|logos?|options?)\b", t, re.I)
    count = _COUNT_WORDS.get(m.group(1).lower(), 1) if m else 1
    core = re.sub(
        rf"^\W*(?:(?:please|pls|plz|jarvis|hey|ok|okay|now|can you|could you|will you|would you|you)\W+)*"
        rf"(?:(?:{_CREATE})\W+)?(?:me\W+)?",
        "",
        t,
        flags=re.I,
    )
    # "an image of a cat" -> "a cat"; a logo / poster / wallpaper keeps its word
    core = re.sub(
        r"^(?:(?:a|an|the|some|two|three|four|[234])\W+)?(?:(?:different|nice|beautiful|good|cool)\W+)?"
        r"(?:images?|pictures?|pics?|photos?|drawings?|illustrations?|paintings?)\s+(?:of|showing|with)\s+",
        "",
        core,
        flags=re.I,
    ).strip() or t
    if previous and wants_picture(t, after_picture=True) and not _ASK_PICTURE.search(t):
        core = f"{previous}. Change: {t}"
    shape = "square"
    if re.search(r"\b(wallpaper for (?:my )?(?:pc|laptop|desktop)|desktop|banner|thumbnail|landscape|wide|16:9|youtube)\b", t, re.I):
        shape = "landscape"
    elif re.search(r"\b(phone wallpaper|mobile wallpaper|poster|book cover|portrait|9:16|vertical|full body)\b", t, re.I):
        shape = "portrait"
    return Plan(prompt=f"{core}, highly detailed, high quality", shape=shape, count=count, title=core[:40], planned_by="rules")


async def plan_picture(request: str, previous: str = "", client: Optional[httpx.AsyncClient] = None) -> Plan:
    user = (f"PREVIOUS PICTURE PROMPT: {previous}\n\n" if previous else "") + f"USER MESSAGE: {request}"
    own = client is None
    client = client or httpx.AsyncClient(timeout=25)
    try:
        for name, call in (
            ("gemini", lambda: _gemini_json(client, PLANNER_RULES, [{"text": user}])),
            ("nvidia", lambda: _nim_json(client, PLANNER_RULES, user)),
        ):
            try:
                d = await call()
            except Exception as exc:
                logger.warning("image planner %s failed: %s", name, _why(exc))
                planner_errors[name] = _why(exc)
                continue
            shape = str(d.get("shape") or "square").lower()
            try:
                count = int(d.get("count") or 1)
            except (TypeError, ValueError):
                count = 1
            p = Plan(
                image=bool(d.get("image", True)),
                refuse=str(d.get("refuse") or "").strip(),
                prompt=str(d.get("prompt") or "").strip(),
                shape=shape if shape in SIZES else "square",
                count=max(1, min(MAX_IMAGES, count)),
                title=str(d.get("title") or "").strip()[:80],
                planned_by=name,
            )
            if p.image and not p.refuse and not p.prompt:
                continue  # unusable answer: try the next planner
            return p
        return plan_by_rules(request, previous)
    finally:
        if own:
            await client.aclose()


# ── drawing ──────────────────────────────────────────────────────────────


class Filtered(RuntimeError):
    """The engine's safety filter blocked the picture."""


class NotSetUp(RuntimeError):
    """The engine has no key on this computer (skipped quietly)."""


@dataclass
class Drawn:
    data: bytes
    engine: str
    seed: int = 0


_cooldown: Dict[str, float] = {}


def _cool(engine: str, seconds: float) -> None:
    _cooldown[engine] = time.time() + seconds


def _ready(engine: str) -> bool:
    return _cooldown.get(engine, 0) <= time.time()


def engines() -> List[str]:
    raw = os.environ.get("JARVIS_IMAGE_ENGINES", "")
    order = [e.strip() for e in raw.split(",") if e.strip()] or list(DEFAULT_ENGINES)
    if os.environ.get("JARVIS_IMAGE_GEMINI", "").strip() in ("1", "true", "on", "yes") and "gemini" not in order:
        order.insert(0, "gemini")
    return order


def _sniff(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


async def _draw_nim(client: httpx.AsyncClient, model: str, prompt: str, shape: str, seed: int) -> Drawn:
    key = _nim_key()
    if not key:
        raise RuntimeError("no NVIDIA key")
    w, h = SIZES[shape]
    if model == "flux.1-schnell":  # supports only 1024 x 1024
        body: Dict[str, Any] = {"prompt": prompt, "mode": "base", "width": 1024, "height": 1024, "steps": 4, "seed": seed, "cfg_scale": 0}
    else:
        body = {"prompt": prompt, "mode": "base", "width": w, "height": h, "steps": 40, "cfg_scale": 3.5, "seed": seed}
    url = f"{_nim_image_base()}/black-forest-labs/{model}"
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    r = await client.post(url, json=body, headers=headers)
    if r.status_code == 422:  # a setting this model doesn't take: the simplest request
        r = await client.post(url, json={"prompt": prompt, "mode": "base", "seed": seed}, headers=headers)
    if r.status_code in (401, 403, 404, 410):
        _cool(f"nim:{model}", 86400 if r.status_code == 410 else 600)
    if r.status_code == 429:
        _cool(f"nim:{model}", 60)
    r.raise_for_status()
    arts = r.json().get("artifacts") or []
    if not arts:
        raise RuntimeError("NVIDIA returned no picture")
    art = arts[0]
    if art.get("finishReason") == "CONTENT_FILTERED":
        raise Filtered("NVIDIA's safety filter blocked this picture")
    if art.get("finishReason") not in (None, "SUCCESS"):
        raise RuntimeError(f"NVIDIA: {art.get('finishReason')}")
    data = base64.b64decode(art.get("base64") or "")
    if not _sniff(data):
        raise RuntimeError("NVIDIA returned something that is not a picture")
    label = {"flux.1-dev": "FLUX.1-dev", "flux.1-schnell": "FLUX.1-schnell"}.get(model, model)
    return Drawn(data, f"NVIDIA {label}", int(art.get("seed") or seed))


def _cf_creds() -> Tuple[str, str]:
    k = _keys()
    account = k.get("CLOUDFLARE_ACCOUNT_ID") or os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
    token = k.get("CLOUDFLARE_API_TOKEN") or os.environ.get("CLOUDFLARE_API_TOKEN", "")
    return account.strip(), token.strip()


def _cf_base() -> str:
    return os.environ.get("JARVIS_CF_BASE", "https://api.cloudflare.com/client/v4").rstrip("/")


def _usage_path() -> Path:
    return store_dir() / "usage.json"


def _used_today(engine: str) -> int:
    try:
        u = json.loads(_usage_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    return int(u.get(time.strftime("%Y-%m-%d", time.gmtime()), {}).get(engine, 0))


def _count_use(engine: str) -> None:
    day = time.strftime("%Y-%m-%d", time.gmtime())
    try:
        u = json.loads(_usage_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        u = {}
    u = {day: u.get(day, {})}  # keep only today
    u[day][engine] = int(u[day].get(engine, 0)) + 1
    _usage_path().write_text(json.dumps(u), encoding="utf-8")


def _seconds_to_utc_midnight() -> float:
    now = time.time()
    return 86400 - (now % 86400) + 60


async def _draw_cloudflare(client: httpx.AsyncClient, name: str, prompt: str, shape: str, seed: int) -> Drawn:
    account, token = _cf_creds()
    if not (account and token):
        raise NotSetUp("Cloudflare isn't set up (no CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN)")
    model, how = CF_MODELS[name]
    w, h = SIZES[shape]
    url = f"{_cf_base()}/accounts/{account}/ai/run/{model}"
    headers = {"Authorization": f"Bearer {token}"}
    if how == "form":
        fields = {"prompt": prompt, "width": str(w), "height": str(h), "seed": str(seed % 2**31)}
        if name == "cf-flux2-dev":
            fields["steps"] = "28"
        r = await client.post(url, files={k: (None, v) for k, v in fields.items()}, headers=headers, timeout=120)
    else:
        r = await client.post(url, json={"prompt": prompt[:2048], "steps": 8}, headers=headers, timeout=120)
        if r.status_code == 400 and "nsfw" not in r.text.lower():
            r = await client.post(url, json={"prompt": prompt[:2048]}, headers=headers, timeout=120)
    text = r.text if "json" in r.headers.get("content-type", "") else ""
    if "4006" in text or "daily free allocation" in text.lower():
        # one free allowance for the whole account: all Cloudflare models rest until tomorrow (UTC)
        for other in CF_MODELS:
            _cool(other, _seconds_to_utc_midnight())
        raise RuntimeError("daily free limit reached (resets at 5:30 am India time)")
    if r.status_code == 429:
        _cool(name, 60)
        raise RuntimeError("busy, too many pictures at once (429)")
    if r.status_code in (401, 403):
        _cool(name, 600)
    if r.status_code == 400 and ("nsfw" in text.lower() or "safety" in text.lower() or "3030" in text):
        raise Filtered("Cloudflare's safety filter blocked this picture")
    r.raise_for_status()
    if r.headers.get("content-type", "").startswith("image/"):
        data = r.content
    else:
        body = r.json()
        res = body.get("result", body)
        b64 = res.get("image") if isinstance(res, dict) else res
        data = base64.b64decode(b64 or "")
    if not _sniff(data):
        raise RuntimeError(f"Cloudflare {name} returned something that is not a picture")
    label = {"cf-klein-9b": "FLUX.2 [klein] 9B", "cf-klein-4b": "FLUX.2 [klein] 4B", "cf-flux2-dev": "FLUX.2 [dev]", "cf-schnell": "FLUX.1 [schnell]"}[name]
    return Drawn(data, f"Cloudflare {label}", seed)


async def _draw_pollinations(client: httpx.AsyncClient, prompt: str, shape: str, seed: int, wait_ok: bool = True) -> Drawn:
    w, h = SIZES[shape]
    key = _keys().get("POLLINATIONS_API_KEY") or os.environ.get("POLLINATIONS_API_KEY", "")
    q = urllib.parse.quote(prompt[:1800], safe="")
    params = {"width": w, "height": h, "seed": seed or secrets.randbelow(10**8), "nologo": "true", "model": "flux"}
    if key:
        base = _pollinations_base() or "https://gen.pollinations.ai"
        url, headers = f"{base}/image/{q}", {"Authorization": f"Bearer {key}"}
    else:
        base = _pollinations_base() or "https://image.pollinations.ai"
        url, headers = f"{base}/prompt/{q}", {}
    r = await client.get(url, params=params, headers=headers, timeout=90)
    if r.status_code == 429 and wait_ok:
        # the free tier allows one picture every 15 seconds: wait once
        await asyncio.sleep(16)
        r = await client.get(url, params=params, headers=headers, timeout=90)
    if r.status_code == 429:
        _cool("pollinations", 15)
    r.raise_for_status()
    if not _sniff(r.content):
        raise RuntimeError("Pollinations returned something that is not a picture")
    return Drawn(r.content, "Pollinations FLUX", int(params["seed"]))


async def _draw_gemini(client: httpx.AsyncClient, prompt: str, shape: str, seed: int) -> Drawn:
    key = _gemini_key()
    if not key:
        raise RuntimeError("no Gemini key")
    ratio = {"square": "1:1", "landscape": "16:9", "portrait": "9:16"}[shape]
    last: Exception = RuntimeError("no Gemini image model")
    for model in GEMINI_IMAGE_MODELS:
        if not _ready(f"gemini:{model}"):
            continue
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": ratio}},
        }
        r = await client.post(f"{_gemini_base()}/v1beta/models/{model}:generateContent", json=body, headers={"x-goog-api-key": key})
        if r.status_code in (400, 403, 404, 429):
            _cool(f"gemini:{model}", 3600 if r.status_code != 429 else 300)
            last = RuntimeError(f"Gemini {model}: {r.status_code}")
            continue
        r.raise_for_status()
        cand = (r.json().get("candidates") or [{}])[0]
        if cand.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "IMAGE_SAFETY"):
            raise Filtered("Gemini's safety filter blocked this picture")
        for part in (cand.get("content") or {}).get("parts", []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return Drawn(base64.b64decode(inline["data"]), f"Gemini {model}", seed)
        last = RuntimeError(f"Gemini {model} returned no picture")
    raise last


ENGINE_NAMES = {
    "cf-klein-9b": "Cloudflare FLUX.2 klein 9B", "cf-klein-4b": "Cloudflare FLUX.2 klein 4B",
    "cf-flux2-dev": "Cloudflare FLUX.2 dev", "cf-schnell": "Cloudflare FLUX.1 schnell",
    "nim-dev": "NVIDIA FLUX.1-dev", "nim-schnell": "NVIDIA FLUX.1-schnell", "pollinations": "Pollinations", "gemini": "Gemini",
}


def _why(exc: BaseException) -> str:
    """A short reason anyone can read (never a key or a full address)."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        reason = {
            401: "key not accepted", 403: "this key isn't allowed to use it", 404: "not available for this key",
            402: "no free credit left", 410: "retired by the provider", 422: "request not accepted",
            429: "busy or daily limit reached",
        }.get(code, "service down" if code >= 500 else "error")
        return f"{reason} ({code})"
    if isinstance(exc, httpx.TimeoutException):
        return "took too long"
    if isinstance(exc, httpx.TransportError):
        return "can't reach it (internet or firewall)"
    return re.sub(r"https?://\S+", "", str(exc))[:140]


async def draw(prompt: str, shape: str = "square", seed: int = 0, client: Optional[httpx.AsyncClient] = None, skip: Tuple[str, ...] = ()) -> Drawn:
    """The first engine that draws it. Raises Filtered or RuntimeError."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=120)
    errors: List[str] = []
    filtered: Optional[Filtered] = None
    try:
        for name in engines():
            if name in skip:
                continue
            try:
                if name in CF_MODELS:
                    if not _ready(name):
                        continue
                    if name == "cf-klein-9b" and _used_today(name) >= BEST_PER_DAY:
                        continue
                    got = await _draw_cloudflare(client, name, prompt, shape, seed)
                    _count_use(name)
                    return got
                if name in ("nim-dev", "nim-schnell"):
                    model = "flux.1-dev" if name == "nim-dev" else "flux.1-schnell"
                    if not _ready(f"nim:{model}"):
                        continue
                    return await _draw_nim(client, model, prompt, shape, seed)
                if name == "pollinations":
                    if not _ready("pollinations"):
                        continue
                    return await _draw_pollinations(client, prompt, shape, seed)
                if name == "gemini":
                    return await _draw_gemini(client, prompt, shape, seed)
            except Filtered as exc:
                filtered = exc
                errors.append(f"{ENGINE_NAMES.get(name, name)}: blocked by its safety filter")
            except NotSetUp:
                continue
            except Exception as exc:
                logger.warning("image engine %s failed: %s", name, _why(exc))
                errors.append(f"{ENGINE_NAMES.get(name, name)}: {_why(exc)}")
        if filtered:
            raise filtered
        raise RuntimeError("; ".join(errors) or "no picture service is set up on this computer")
    finally:
        if own:
            await client.aclose()


# ── checking ─────────────────────────────────────────────────────────────

CHECK_RULES = (
    "You check whether a generated picture matches what the user asked for. Look carefully at the picture. "
    'Reply with JSON only: {"score": 0-10, "missing": "the asked-for things that are wrong or missing, in a few words, or empty"}. '
    "10 = everything asked for is there and correct (right subjects, counts, colours, positions, style and any text spelled exactly). "
    "Judge only against the request, not your taste."
)


async def check(client: httpx.AsyncClient, request: str, prompt: str, data: bytes) -> Tuple[int, str]:
    """(score 0-10, what is missing); (-1, '') when no checker is available."""
    if not _gemini_key() or os.environ.get("JARVIS_IMAGE_CHECK", "on").lower() == "off":
        return -1, ""
    mime = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(_sniff(data), "image/jpeg")
    try:
        d = await asyncio.wait_for(
            _gemini_json(client, CHECK_RULES, [
                {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}},
                {"text": f"USER ASKED: {request}\nPROMPT USED: {prompt}"},
            ]),
            timeout=15,
        )
        return max(0, min(10, int(d.get("score", -1)))), str(d.get("missing") or "").strip()
    except Exception as exc:
        logger.warning("image check failed: %s", _why(exc))
        planner_errors["check"] = _why(exc)
        return -1, ""


# ── storage ──────────────────────────────────────────────────────────────


def store_dir() -> Path:
    from openjarvis.server.accounts import home

    d = home() / "generated_images"
    d.mkdir(parents=True, exist_ok=True)
    return d


_ID = re.compile(r"^[a-f0-9]{16}$")


def _owner_id() -> Optional[int]:
    try:
        from openjarvis.server.accounts import current_user

        u = current_user.get()
        return u.id if u else None
    except Exception:
        return None


def save(data: bytes, meta: Dict[str, Any]) -> str:
    pid = secrets.token_hex(8)
    ext = _sniff(data) or "jpg"
    d = store_dir()
    (d / f"{pid}.{ext}").write_bytes(data)
    meta = {**meta, "id": pid, "ext": ext, "owner": _owner_id(), "created": time.time()}
    (d / f"{pid}.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    from openjarvis.server.accounts import keep_blob

    keep_blob(f"picture:{pid}", data, json.dumps(meta, ensure_ascii=False))  # cloud: files don't survive a restart
    return pid


def _restore(pid: str) -> bool:
    """Bring a picture back from the database after the server restarted."""
    from openjarvis.server.accounts import cloud_accounts

    acc = cloud_accounts()
    if acc is None:
        return False
    got = acc.get_blob(f"picture:{pid}")
    if not got:
        return False
    data, meta = got
    try:
        ext = json.loads(meta).get("ext", "jpg")
    except ValueError:
        return False
    d = store_dir()
    (d / f"{pid}.{ext}").write_bytes(data)
    (d / f"{pid}.json").write_text(meta, encoding="utf-8")
    return True


def load_meta(pid: str) -> Optional[Dict[str, Any]]:
    """The picture's details, only for its owner (None otherwise)."""
    if not _ID.match(pid or ""):
        return None
    path = store_dir() / f"{pid}.json"
    if not path.exists():
        _restore(pid)
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    me = _owner_id()
    if me is not None and meta.get("owner") not in (None, me):
        return None
    return meta


def picture_path(pid: str) -> Optional[Path]:
    meta = load_meta(pid)
    if not meta:
        return None
    p = store_dir() / f"{pid}.{meta.get('ext', 'jpg')}"
    return p if p.exists() else None


# Words to be spelled or things to be counted can come out wrong: those pictures
# are checked (and drawn again if needed), which takes a few seconds. The others
# are shown as soon as they are drawn.
_EXACT = re.compile(
    r"[\"“”']\w[^\"“”']*[\"“”']|\b(?:text|words?|letters?|written|saying|says|quote|caption|slogan|title|name[ds]?|logo|poster|banner|flyer|invitation|card|exactly|two|three|four|five|six|seven|eight|nine|ten|[2-9]|\d\d)\b",
    re.I,
)

# ── the whole job ────────────────────────────────────────────────────────


@dataclass
class Result:
    status: str  # "ok" | "not_image" | "refused" | "failed"
    message: str = ""
    title: str = ""
    prompt: str = ""
    shape: str = "square"
    engine: str = ""
    planned_by: str = ""
    pictures: List[Dict[str, Any]] = field(default_factory=list)
    seconds: float = 0.0


async def make_pictures(request: str, previous_id: str = "", check_quality: bool = True) -> Result:
    started = time.time()
    previous = ""
    if previous_id:
        meta = load_meta(previous_id)
        previous = (meta or {}).get("prompt", "")
    async with shared() as client:
        plan = await plan_picture(request, previous, client)
        if not plan.image:
            return Result("not_image", planned_by=plan.planned_by)
        if plan.refuse:
            return Result("refused", message=plan.refuse, planned_by=plan.planned_by)
        w, h = SIZES[plan.shape]

        async def one(i: int) -> Optional[Dict[str, Any]]:
            seed = secrets.randbelow(2**31 - 1) + 1
            got = await draw(plan.prompt, plan.shape, seed, client)
            careful = check_quality and bool(_EXACT.search(request) or '"' in plan.prompt)
            score, missing = (await check(client, request, plan.prompt, got.data)) if careful else (-1, "")
            if 0 <= score < 7 and missing and time.time() - started < 60:
                # one more try with what was missing stressed; keep the better one
                retry_prompt = f"{plan.prompt} IMPORTANT, must be clearly visible: {missing}."
                try:
                    again = await draw(retry_prompt, plan.shape, seed + 7919, client)
                    s2, m2 = await check(client, request, retry_prompt, again.data)
                    if s2 > score:
                        got, score, missing = again, s2, m2
                except Exception as exc:
                    logger.info("image retry failed: %s", str(exc)[:200])
            pid = save(got.data, {
                "request": request, "prompt": plan.prompt, "shape": plan.shape, "title": plan.title,
                "engine": got.engine, "seed": got.seed, "score": score, "previous": previous_id or None,
            })
            return {"id": pid, "url": f"/v1/images/{pid}", "width": w, "height": h, "engine": got.engine, "score": score}

        results = await asyncio.gather(*(one(i) for i in range(plan.count)), return_exceptions=True)
        pictures = [r for r in results if isinstance(r, dict)]
        if not pictures:
            err = next((r for r in results if isinstance(r, BaseException)), RuntimeError("no picture"))
            if isinstance(err, Filtered):
                return Result("refused", message=str(err), planned_by=plan.planned_by)
            logger.warning("image generation failed: %s", err)
            return Result("failed", message=str(err)[:500], prompt=plan.prompt, planned_by=plan.planned_by)
        return Result(
            "ok", title=plan.title, prompt=plan.prompt, shape=plan.shape, engine=pictures[0]["engine"],
            planned_by=plan.planned_by, pictures=pictures, seconds=round(time.time() - started, 1),
        )
