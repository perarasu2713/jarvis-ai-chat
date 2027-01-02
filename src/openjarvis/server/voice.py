# ruff: noqa: E501
"""Jarvis's voice in many languages.

Which language: every piece of text is checked for its script (Tamil script ->
Tamil voice, Devanagari -> Hindi, …); plain English letters use the language
the user spoke in when that language is normally written in English letters,
otherwise Indian English.

Which engine (first that works):
  1. Microsoft neural voices through ``edge-tts`` (free, natural, fast; online)
  2. Google voices through ``gTTS`` (free; online)
  3. Jarvis's local voice (Kokoro; English and Hindi only; offline)
  4. otherwise the browser speaks it with its own voices (done in the page)

Recently spoken sentences are cached, so repeats play instantly.
"""

from __future__ import annotations

import asyncio
import contextvars
import io
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("openjarvis.server.voice")

# language of the question when it was spoken ("" = typed); set per request
spoken_reply: contextvars.ContextVar[str] = contextvars.ContextVar("oj_spoken_reply", default="")


@dataclass(frozen=True)
class Lang:
    code: str
    name: str
    native: str
    female: str  # Microsoft neural voice
    male: str
    gtts: str
    script: Optional[Tuple[int, int]]  # Unicode block, None = Latin


LANGS: Dict[str, Lang] = {
    lg.code: lg
    for lg in [
        Lang("en", "English", "English", "en-IN-NeerjaNeural", "en-IN-PrabhatNeural", "en", None),
        Lang("ta", "Tamil", "தமிழ்", "ta-IN-PallaviNeural", "ta-IN-ValluvarNeural", "ta", (0x0B80, 0x0BFF)),
        Lang("hi", "Hindi", "हिन्दी", "hi-IN-SwaraNeural", "hi-IN-MadhurNeural", "hi", (0x0900, 0x097F)),
        Lang("ml", "Malayalam", "മലയാളം", "ml-IN-SobhanaNeural", "ml-IN-MidhunNeural", "ml", (0x0D00, 0x0D7F)),
        Lang("te", "Telugu", "తెలుగు", "te-IN-ShrutiNeural", "te-IN-MohanNeural", "te", (0x0C00, 0x0C7F)),
        Lang("kn", "Kannada", "ಕನ್ನಡ", "kn-IN-SapnaNeural", "kn-IN-GaganNeural", "kn", (0x0C80, 0x0CFF)),
        Lang("bn", "Bengali", "বাংলা", "bn-IN-TanishaaNeural", "bn-IN-BashkarNeural", "bn", (0x0980, 0x09FF)),
        Lang("mr", "Marathi", "मराठी", "mr-IN-AarohiNeural", "mr-IN-ManoharNeural", "mr", (0x0900, 0x097F)),
        Lang("gu", "Gujarati", "ગુજરાતી", "gu-IN-DhwaniNeural", "gu-IN-NiranjanNeural", "gu", (0x0A80, 0x0AFF)),
    ]
}

# Whisper sometimes names languages by full name; map those to codes
_ALIASES = {lg.name.lower(): lg.code for lg in LANGS.values()}


def norm_lang(code: Optional[str]) -> str:
    """'ta', 'ta-IN', 'Tamil' -> 'ta'; unknown -> ''."""
    if not code:
        return ""
    c = code.strip().lower()
    c = _ALIASES.get(c, c).split("-")[0].split("_")[0]
    return c if c in LANGS else ""


def detect_lang(text: str, hint: str = "") -> str:
    """The language to read *text* in, from the letters it is written in."""
    hint = norm_lang(hint)
    counts: Dict[str, int] = {}
    latin = 0
    for ch in text:
        o = ord(ch)
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            latin += 1
            continue
        for lang in LANGS.values():
            if lang.script and lang.script[0] <= o <= lang.script[1]:
                counts[lang.code] = counts.get(lang.code, 0) + 1
                break
    if counts:
        best = max(counts, key=counts.get)  # type: ignore[arg-type]
        # Hindi and Marathi share Devanagari: trust the speaker's language
        if best == "hi" and hint == "mr":
            return "mr"
        # mostly English with a few native words still reads best in English
        if latin > counts[best] * 3:
            return "en"
        return best
    return "en"


def speakable(text: str) -> str:
    """Strip what should not be read aloud (markdown, links, emoji)."""
    t = re.sub(r"```.*?```", " ", text, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*+•]\s+", "", t, flags=re.M)
    t = re.sub(r"^\s*\|.*\|\s*$", " ", t, flags=re.M)
    t = re.sub(r"[*_~>#|]+", " ", t)
    t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


# ── engines ─────────────────────────────────────────────────────────────


class VoiceError(RuntimeError):
    pass


def _rate(speed: float) -> str:
    pct = int(round((max(0.5, min(2.0, speed)) - 1.0) * 100))
    return f"{pct:+d}%"


async def _edge(text: str, voice: str, speed: float) -> bytes:
    import edge_tts

    comm = edge_tts.Communicate(text, voice, rate=_rate(speed), connect_timeout=6, receive_timeout=20, max_retries=1)
    out = bytearray()
    async for chunk in comm.stream():
        if chunk.get("type") == "audio":
            out.extend(chunk["data"])
    if not out:
        raise VoiceError("no audio")
    return bytes(out)


def _gtts(text: str, lang: str, speed: float) -> bytes:
    from gtts import gTTS

    buf = io.BytesIO()
    gTTS(text=text, lang=lang, tld="co.in", slow=speed < 0.8, timeout=12).write_to_fp(buf)
    data = buf.getvalue()
    if not data:
        raise VoiceError("no audio")
    return data


def _local(text: str, lang: str, speed: float) -> bytes:
    if lang not in ("en", "hi"):
        raise VoiceError("the offline voice speaks only English and Hindi")
    from openjarvis.speech._tts_discovery import get_tts_backend

    backend = get_tts_backend("kokoro")
    if backend is None:
        raise VoiceError("offline voice not installed")
    voice = "hf_alpha" if lang == "hi" else "bf_emma"
    return backend.synthesize(text, voice_id=voice, speed=speed, output_format="wav").audio


# engines that failed recently are skipped for a short while
_COOLDOWN = 60.0
# Microsoft refuses many cloud servers outright (403): don't ask every minute
_REFUSED = 1800.0
_down: Dict[str, float] = {}
_down_lock = threading.Lock()


def _is_down(engine: str) -> bool:
    with _down_lock:
        return _down.get(engine, 0) > time.time()


def _mark_down(engine: str, seconds: float = _COOLDOWN) -> None:
    with _down_lock:
        _down[engine] = time.time() + seconds


def reset_engine_state() -> None:
    with _down_lock:
        _down.clear()
    _cache.clear()


def _installed(module: str) -> bool:
    try:
        __import__(module)
        return True
    except Exception:
        return False


# ── cache ───────────────────────────────────────────────────────────────

_CACHE_MAX = 300
_cache: "OrderedDict[tuple, Tuple[bytes, str, str]]" = OrderedDict()
_cache_lock = threading.Lock()


def _cached(key: tuple) -> Optional[Tuple[bytes, str, str]]:
    with _cache_lock:
        hit = _cache.get(key)
        if hit:
            _cache.move_to_end(key)
        return hit


def _store(key: tuple, value: Tuple[bytes, str, str]) -> None:
    with _cache_lock:
        _cache[key] = value
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)


# ── the main entry ──────────────────────────────────────────────────────


@dataclass
class Spoken:
    audio: bytes
    mime: str
    lang: str
    engine: str

    @property
    def as_asked(self) -> bool:
        """Does it have the chosen speed and voice? Google's voice has one
        speed and is always female; the page then adjusts it."""
        return not self.engine.startswith("gtts")


async def speak(text: str, lang: str = "auto", gender: str = "female", speed: float = 1.0) -> Spoken:
    """Turn *text* into speech in the right language. Raises VoiceError if
    no engine could (the page then uses the browser's own voice)."""
    clean = speakable(text)
    if not re.search(r"[\w]", clean):
        raise VoiceError("nothing to say")
    hint = norm_lang(lang)
    code = detect_lang(clean, hint)
    lang_obj = LANGS[code]
    gender = "male" if gender == "male" else "female"
    key = (clean, code, gender, round(speed, 2))
    plain = (clean, code, "google")
    hit = _cached(key) or (_cached(plain) if _is_down("edge") else None)
    if hit:
        return Spoken(hit[0], hit[1], code, hit[2] + "+cache")

    order: List[str] = [e for e in os.environ.get("JARVIS_VOICE_ENGINES", "edge,gtts,local").split(",") if e]
    errors = []
    for engine in order:
        if _is_down(engine):
            continue
        try:
            if engine == "edge":
                if not _installed("edge_tts"):
                    raise VoiceError("edge-tts not installed")
                voice = lang_obj.male if gender == "male" else lang_obj.female
                audio = await asyncio.wait_for(_edge(clean, voice, speed), timeout=8)
                mime = "audio/mpeg"
            elif engine == "gtts":
                if not _installed("gtts"):
                    raise VoiceError("gTTS not installed")
                audio = await asyncio.wait_for(asyncio.to_thread(_gtts, clean, lang_obj.gtts, 1.0), timeout=15)
                mime = "audio/mpeg"
            elif engine == "local":
                audio = await asyncio.to_thread(_local, clean, code, speed)
                mime = "audio/wav"
            else:
                continue
        except Exception as exc:  # try the next engine
            msg = f"{engine}: {exc or type(exc).__name__}"
            errors.append(msg)
            # "not installed"/"only English" are not outages; network errors are
            if not isinstance(exc, VoiceError):
                _mark_down(engine, _REFUSED if "403" in str(exc) else _COOLDOWN)
                logger.warning("Voice engine %s failed: %s", engine, exc)
            continue
        _store(plain if engine == "gtts" else key, (audio, mime, engine))
        return Spoken(audio, mime, code, engine)
    raise VoiceError("; ".join(errors) or "no voice engine available")


def languages() -> List[dict]:
    return [{"code": lg.code, "name": lg.name, "native": lg.native} for lg in LANGS.values()]


def warm_up() -> None:
    """Load the voices before the first spoken answer needs them, and find out
    whether Microsoft's voice answers this server at all."""

    def work() -> None:
        for module in ("gtts", "edge_tts"):
            _installed(module)
        try:
            asyncio.run(speak("Hello.", "en", "male"))
        except Exception:
            pass

    threading.Thread(target=work, daemon=True, name="voice-warm-up").start()


def engines() -> dict:
    return {
        "edge": _installed("edge_tts") and not _is_down("edge"),
        "gtts": _installed("gtts"),
        "local": _installed("kokoro"),
    }


# ── how Jarvis should talk when the reply will be spoken ────────────────


def spoken_reply_guidance(lang: str, long: bool = False, steps: bool = False) -> str:
    code = norm_lang(lang) or "en"
    lg = LANGS[code]
    if code == "en":
        lang_line = "Reply in English."
    else:
        lang_line = (
            f"Reply in {lg.name}, written in {lg.name} script ({lg.native}), in proper, natural {lg.name} as a "
            f"native speaker talks: not English words written in {lg.name} letters, and never {lg.name} written "
            f"in English letters (no Tanglish/Hinglish). Keep only technical terms and names in English."
        )
    length = (
        "They asked for a detailed explanation, so give a full, well-ordered spoken explanation (as long as "
        "it needs, often 20 to 40 sentences), step by step, with a simple example."
        if long
        else "Answer like a friend talking: get straight to the answer in the first sentence, usually 2 to 6 "
        "short sentences; go longer only if the question really needs it."
    )
    return (
        "This reply will be read aloud by Jarvis's voice and also shown as text. " + lang_line + " " + length + " "
        "Split the reply into short paragraphs separated by a blank line, 2 to 4 sentences each (a very "
        "short answer can be one paragraph). "
        + (
            "They asked how to make or do something, so give one paragraph per step and start each with the "
            "step in words, like \"Step one:\". "
            if steps
            else "Organise it by topic: one paragraph per idea or sub-topic (for example, what it is, how it "
            "works, an example, when to use it). Do not number the paragraphs and never call them steps. "
        )
        +
        "No tables, headings, bullet symbols, emojis, markdown or code blocks; describe code in words. "
        "Write numbers, dates and units the way they are spoken. Never say that details are on the screen."
    )


# ── HTTP ────────────────────────────────────────────────────────────────

from fastapi import APIRouter, HTTPException  # noqa: E402
from fastapi.responses import Response  # noqa: E402
from pydantic import BaseModel  # noqa: E402

router = APIRouter(prefix="/v1/speech", tags=["voice"])

MAX_CHARS = 1500

SAMPLES = {
    "en": "Hello! I'm Jarvis. How can I help you today?",
    "ta": "வணக்கம்! நான் ஜார்விஸ். இன்று உங்களுக்கு எப்படி உதவலாம்?",
    "hi": "नमस्ते! मैं जार्विस हूँ। आज मैं आपकी क्या मदद कर सकता हूँ?",
    "ml": "നമസ്കാരം! ഞാൻ ജാർവിസ് ആണ്. ഇന്ന് ഞാൻ എങ്ങനെ സഹായിക്കണം?",
    "te": "నమస్కారం! నేను జార్విస్. ఈరోజు మీకు ఎలా సహాయం చేయగలను?",
    "kn": "ನಮಸ್ಕಾರ! ನಾನು ಜಾರ್ವಿಸ್. ಇಂದು ನಿಮಗೆ ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?",
    "bn": "নমস্কার! আমি জার্ভিস। আজ আপনাকে কীভাবে সাহায্য করতে পারি?",
    "mr": "नमस्कार! मी जार्विस आहे. आज मी तुमची कशी मदत करू?",
    "gu": "નમસ્તે! હું જાર્વિસ છું. આજે હું તમારી કેવી રીતે મદદ કરી શકું?",
}


class SpeakBody(BaseModel):
    text: str
    lang: str = "auto"
    gender: str = "female"
    speed: float = 1.0


@router.post("/speak")
async def speak_endpoint(body: SpeakBody):
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Nothing to say.")
    if len(text) > MAX_CHARS:
        raise HTTPException(status_code=413, detail="Too much text to speak at once.")
    try:
        out = await speak(text, body.lang, body.gender, body.speed)
    except VoiceError as exc:
        # the page falls back to the browser's own voice
        raise HTTPException(status_code=503, detail=f"No voice available: {exc}") from None
    return Response(
        content=out.audio,
        media_type=out.mime,
        headers={"X-Voice-Lang": out.lang, "X-Voice-Engine": out.engine, "X-Voice-As-Asked": "1" if out.as_asked else "0",
                 "Cache-Control": "no-store"},
    )


@router.get("/languages")
async def languages_endpoint():
    return {"languages": languages(), "engines": engines()}


@router.get("/voice-check")
async def voice_check(gender: str = "female"):
    """Say a short greeting in every language and report which engine did it."""

    async def one(code: str):
        started = time.time()
        try:
            out = await speak(SAMPLES[code], code, gender)
            return code, {"ok": True, "engine": out.engine, "ms": int((time.time() - started) * 1000)}
        except VoiceError as exc:
            return code, {"ok": False, "error": str(exc)}

    results = await asyncio.gather(*(one(c) for c in LANGS))
    return {"engines": engines(), "languages": dict(results)}
