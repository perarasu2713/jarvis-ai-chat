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

logger = logging.getLogger("openjarvis.server.cloud_stt")

STT_MODEL = os.environ.get("JARVIS_STT_MODEL", "gemini-flash-lite-latest")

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


async def transcribe(audio: bytes, language: Optional[str] = None) -> Tuple[str, str]:
    """Returns (text, language code). Raises on any failure (caller falls back)."""
    import asyncio

    from openjarvis.server.cloud_router import _thinking_options, gemini_base

    key = gemini_key()
    if not key:
        raise RuntimeError("no Gemini key")
    try:
        wav = await asyncio.to_thread(to_wav, audio)
        mime = "audio/wav"
        if len(wav) < 3200:  # under 0.1 s
            return "", language or ""
    except ImportError:  # no PyAV: send the browser's recording as it is
        wav, mime = audio, "audio/webm" if audio[:4] == b"\x1aE\xdf\xa3" else "audio/ogg"
    body = {
        "contents": [{"role": "user", "parts": [
            {"inline_data": {"mime_type": mime, "data": base64.b64encode(wav).decode()}},
            {"text": _prompt(language)},
        ]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "maxOutputTokens": 1024},
    }
    url = f"{gemini_base()}/v1beta/models/{STT_MODEL}:generateContent"
    thinking = (_thinking_options(STT_MODEL) or [None])[0]
    async with httpx.AsyncClient(timeout=20) as client:
        for attempt in (thinking, None):
            payload = json.loads(json.dumps(body))
            if attempt:
                payload["generationConfig"]["thinkingConfig"] = attempt
            r = await client.post(url, json=payload, headers={"x-goog-api-key": key})
            if r.status_code == 400 and attempt and "thinking" in r.text.lower():
                continue
            r.raise_for_status()
            break
    data = r.json()
    raw = "".join(p.get("text", "") for p in data["candidates"][0]["content"].get("parts", []))
    try:
        parsed = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.S)
        parsed = json.loads(m.group(0)) if m else {"text": raw}
    text = str(parsed.get("text", "")).strip()
    lang = str(parsed.get("language", "") or language or "").lower()[:2]
    return text, lang
