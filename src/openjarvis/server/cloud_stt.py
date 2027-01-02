# ruff: noqa: E501
"""Speech-to-text with Gemini (fast, and accurate for Indian languages).

The recording is converted to 16 kHz mono WAV (small, and a format Gemini
accepts) and sent with an instruction to write the words exactly as spoken,
in the language's own script. Local Whisper stays the backup: it's used when
there is no Gemini key, when Gemini fails, in Private mode, or when
``JARVIS_STT=local``.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import wave
from typing import Optional, Tuple

import httpx

from openjarvis.server.http_pool import shared

logger = logging.getLogger("openjarvis.server.cloud_stt")

STT_MODEL = os.environ.get("JARVIS_STT_MODEL", "gemini-flash-lite-latest")
# each model has its own free limit
STT_BACKUPS = ("gemini-3.1-flash-lite", "gemini-2.5-flash-lite")

_NAMES = {
    "en": "English", "ta": "Tamil", "hi": "Hindi", "ml": "Malayalam", "te": "Telugu",
    "kn": "Kannada", "bn": "Bengali", "mr": "Marathi", "gu": "Gujarati",
}


def gemini_key() -> str:
    from openjarvis.server.cloud_router import _load_keys

    keys = _load_keys()
    return keys.get("GEMINI_API_KEY") or keys.get("GOOGLE_API_KEY", "")


def enabled() -> bool:
    return os.environ.get("JARVIS_STT", "auto").lower() != "local" and bool(gemini_key())


def to_wav(audio: bytes) -> bytes:
    """Any recording (webm/ogg/mp4/wav) -> 16 kHz mono 16-bit WAV."""
    if audio[:4] == b"RIFF":
        return audio
    import av  # comes with faster-whisper
    import numpy as np

    out = io.BytesIO()
    with av.open(io.BytesIO(audio)) as container:
        stream = next(s for s in container.streams if s.type == "audio")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        chunks = []
        for frame in container.decode(stream):
            for f in resampler.resample(frame):
                chunks.append(f.to_ndarray().reshape(-1))
        for f in resampler.resample(None):
            chunks.append(f.to_ndarray().reshape(-1))
    pcm = np.concatenate(chunks).astype("<i2").tobytes() if chunks else b""
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)
    return out.getvalue()


def _prompt(language: Optional[str]) -> str:
    hint = f" The speaker is speaking {_NAMES[language]}." if language in _NAMES else ""
    return (
        "Transcribe this voice message exactly as spoken." + hint + " Write it in the script that language normally "
        "uses: Tamil in Tamil script, Hindi and Marathi in Devanagari, Malayalam, Telugu, Kannada, Bengali and "
        "Gujarati in their own scripts, English in English letters. Keep English words the speaker says (like "
        "Python, Java, API) in English letters. Do not translate, do not answer the question, do not add anything. "
        'Reply only with JSON: {"text": "<the words>", "language": "<two-letter code of the main language>"}. '
        'If there is no speech, reply {"text": "", "language": ""}.'
    )


async def _with_gemini(client: httpx.AsyncClient, model: str, key: str, mime: str, sound: str, language: Optional[str]) -> Tuple[str, str]:
    from openjarvis.server.cloud_router import _thinking_options, gemini_base

    body = {
        "contents": [{"role": "user", "parts": [
            {"inline_data": {"mime_type": mime, "data": sound}},
            {"text": _prompt(language)},
        ]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "maxOutputTokens": 2048},
    }
    url = f"{gemini_base()}/v1beta/models/{model}:generateContent"
    thinking = (_thinking_options(model) or [None])[0]
    for attempt in (thinking, None):
        payload = json.loads(json.dumps(body))
        if attempt:
            payload["generationConfig"]["thinkingConfig"] = attempt
        r = await client.post(url, json=payload, headers={"x-goog-api-key": key}, timeout=12)
        if r.status_code == 400 and attempt and "thinking" in r.text.lower():
            continue
        r.raise_for_status()
        break
    raw = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"].get("parts", []))
    try:
        parsed = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.S)
        parsed = json.loads(m.group(0)) if m else {"text": raw}
    return str(parsed.get("text", "")).strip(), str(parsed.get("language", "") or language or "").lower()[:2]


async def _with_cloudflare(client: httpx.AsyncClient, sound: str, language: Optional[str]) -> Tuple[str, str]:
    """Whisper large v3 turbo on the free Cloudflare account used for pictures."""
    from openjarvis.server.image_gen import _cf_base, _cf_creds

    account, token = _cf_creds()
    body = {"audio": sound, "task": "transcribe", **({"language": language} if language else {})}
    r = await client.post(f"{_cf_base()}/accounts/{account}/ai/run/@cf/openai/whisper-large-v3-turbo", json=body,
                          headers={"Authorization": f"Bearer {token}"}, timeout=20)
    r.raise_for_status()
    result = r.json().get("result") or {}
    info = result.get("transcription_info") or {}
    return str(result.get("text") or "").strip(), str(info.get("language") or language or "").lower()[:2]


async def transcribe(audio: bytes, language: Optional[str] = None) -> Tuple[str, str]:
    """Returns (text, language code). One busy model is not the end: the next
    Gemini model and then Cloudflare's Whisper try. Raises when all fail."""
    import asyncio

    from openjarvis.server.image_gen import _cf_creds

    key = gemini_key()
    if not key:
        raise RuntimeError("no Gemini key")
    try:
        wav = await asyncio.to_thread(to_wav, audio)
        mime = "audio/wav"
        if len(wav) < 3200:  # under 0.1 s
            return "", language or ""
    except ImportError:  # no PyAV: send the browser's recording as it is
        kind = "audio/webm" if audio[:4] == b"\x1aE\xdf\xa3" else "audio/mp4" if audio[4:8] == b"ftyp" else "audio/ogg"
        wav, mime = audio, kind
    sound = base64.b64encode(wav).decode()
    failed: list[str] = []
    async with shared() as client:
        for model in dict.fromkeys([STT_MODEL, *STT_BACKUPS]):
            try:
                return await _with_gemini(client, model, key, mime, sound, language)
            except Exception as exc:
                failed.append(f"{model}: {_why(exc)}")
        if all(_cf_creds()):
            try:
                return await _with_cloudflare(client, sound, language)
            except Exception as exc:
                failed.append(f"whisper: {_why(exc)}")
    raise RuntimeError("; ".join(failed))


def _why(exc: Exception) -> str:
    """Short and without the address (it can hold an account number)."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__
