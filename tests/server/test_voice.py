# ruff: noqa: E501
"""Jarvis's multilingual voice."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.core.types import Message, Role
from openjarvis.server import voice as V


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    V.reset_engine_state()
    monkeypatch.setenv("JARVIS_VOICE_ENGINES", "edge,gtts,local")
    yield
    V.reset_engine_state()
    V.spoken_reply.set("")


@pytest.mark.parametrize(
    "text,hint,lang",
    [
        ("Hello, how are you?", "", "en"),
        ("வணக்கம், எப்படி இருக்கீங்க?", "", "ta"),
        ("नमस्ते, आप कैसे हैं?", "", "hi"),
        ("नमस्कार, तुम्ही कसे आहात?", "mr", "mr"),
        ("നമസ്കാരം, സുഖമാണോ?", "", "ml"),
        ("నమస్కారం, ఎలా ఉన్నారు?", "", "te"),
        ("ನಮಸ್ಕಾರ, ಹೇಗಿದ್ದೀರಿ?", "", "kn"),
        ("নমস্কার, কেমন আছেন?", "", "bn"),
        ("Python லிஸ்ட் ஒரு data structure ஆகும்", "", "ta"),  # mixed: mostly Tamil
        ("The word வணக்கம் means hello in Tamil and is used every day", "", "en"),  # mostly English
        ("Machine learning is easy", "ta", "en"),  # Tanglish/English letters -> English voice
    ],
)
def test_detect_lang(text, hint, lang):
    assert V.detect_lang(text, hint) == lang


def test_norm_lang():
    assert V.norm_lang("ta-IN") == "ta" and V.norm_lang("Tamil") == "ta" and V.norm_lang("xx") == "" and V.norm_lang(None) == ""


def test_speakable_strips_markdown_code_links_emoji():
    md = "## Steps\n- **Install** it 🚀\n```python\nprint(1)\n```\nSee [docs](https://x.y) | a | b |\nhttps://example.com"
    out = V.speakable(md)
    assert "print" not in out and "http" not in out and "🚀" not in out and "#" not in out and "*" not in out
    assert out.startswith("Steps Install it") and "docs" in out


def fake_edge(calls, fail=False):
    async def _edge(text, voice, speed):
        calls.append(("edge", voice, text))
        if fail:
            raise OSError("network down")
        return b"MP3-EDGE"
    return _edge


def test_edge_first_with_the_right_voice(monkeypatch):
    calls = []
    monkeypatch.setattr(V, "_edge", fake_edge(calls))
    import asyncio

    out = asyncio.run(V.speak("வணக்கம் நண்பா", "auto", "female"))
    assert (out.lang, out.engine, out.mime, out.audio) == ("ta", "edge", "audio/mpeg", b"MP3-EDGE")
    assert calls[0][1] == "ta-IN-PallaviNeural"
    out = asyncio.run(V.speak("नमस्ते दोस्त", "auto", "male"))
    assert calls[1][1] == "hi-IN-MadhurNeural" and out.lang == "hi"


def test_falls_back_to_gtts_then_cools_down(monkeypatch):
    calls = []
    monkeypatch.setattr(V, "_edge", fake_edge(calls, fail=True))
    monkeypatch.setattr(V, "_gtts", lambda text, lang, speed: calls.append(("gtts", lang)) or b"MP3-GTTS")
    import asyncio

    out = asyncio.run(V.speak("నమస్కారం", "auto"))
    assert out.engine == "gtts" and out.lang == "te" and ("gtts", "te") in calls
    asyncio.run(V.speak("Second sentence here.", "auto"))
    assert [c for c in calls if c[0] == "edge"].__len__() == 1  # edge skipped while cooling down


def test_cache_makes_repeats_instant(monkeypatch):
    calls = []
    monkeypatch.setattr(V, "_edge", fake_edge(calls))
    import asyncio

    asyncio.run(V.speak("Hello there.", "en"))
    out = asyncio.run(V.speak("Hello there.", "en"))
    assert len(calls) == 1 and out.engine == "edge+cache"


def test_nothing_works_raises(monkeypatch):
    monkeypatch.setattr(V, "_edge", fake_edge([], fail=True))
    monkeypatch.setattr(V, "_gtts", lambda *a: (_ for _ in ()).throw(OSError("offline")))
    import asyncio

    with pytest.raises(V.VoiceError) as e:
        asyncio.run(V.speak("வணக்கம்", "ta"))
    assert "edge" in str(e.value) and "offline voice speaks only English and Hindi" in str(e.value)


def app():
    a = FastAPI()
    a.include_router(V.router)
    return TestClient(a)


def test_speak_endpoint(monkeypatch):
    monkeypatch.setattr(V, "_edge", fake_edge([]))
    r = app().post("/v1/speech/speak", json={"text": "**வணக்கம்!** நான் Jarvis.", "lang": "ta"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"
    assert r.headers["x-voice-lang"] == "ta" and r.headers["x-voice-engine"] == "edge"
    assert app().post("/v1/speech/speak", json={"text": "  "}).status_code == 400
    assert app().post("/v1/speech/speak", json={"text": "x" * 2000}).status_code == 413


def test_speak_endpoint_503_lets_browser_take_over(monkeypatch):
    monkeypatch.setenv("JARVIS_VOICE_ENGINES", "")
    r = app().post("/v1/speech/speak", json={"text": "hello"})
    assert r.status_code == 503 and "No voice available" in r.json()["detail"]


def test_languages_and_voice_check(monkeypatch):
    monkeypatch.setattr(V, "_edge", fake_edge([]))
    langs = app().get("/v1/speech/languages").json()
    assert [l["code"] for l in langs["languages"]][:6] == ["en", "ta", "hi", "ml", "te", "kn"]
    check = app().get("/v1/speech/voice-check").json()["languages"]
    assert all(v["ok"] and v["engine"] == "edge" for v in check.values()) and len(check) == 9


def test_spoken_question_gets_a_spoken_style_reply():
    from openjarvis.server.routes import _with_answer_style

    msgs = [Message(role=Role.USER, content="explain CNN for 13 marks")]
    V.spoken_reply.set("ta")
    out = _with_answer_style(msgs)[0].content
    assert "read aloud" in out and "Reply in Tamil, written in Tamil script (தமிழ்)" in out
    assert "900 to 1500 words" not in out  # no long written exam format when speaking
    V.spoken_reply.set("")
    assert "read aloud" not in _with_answer_style(msgs)[0].content


def test_chat_request_accepts_voice():
    from openjarvis.server.models import ChatCompletionRequest

    assert ChatCompletionRequest(model="m", messages=[], voice="ml").voice == "ml"
    assert ChatCompletionRequest(model="m", messages=[]).voice is None


def test_transcribe_auto_overrides_configured_english():
    from types import SimpleNamespace

    from openjarvis.server.api_routes import speech_router

    seen = []

    class Backend:
        backend_id = "fake"
        supports_hotwords = False

        def transcribe(self, audio, format="wav", language=None):
            seen.append(language)
            return SimpleNamespace(text="வணக்கம்", language="ta", confidence=0.9, duration_seconds=1.0)

    a = FastAPI()
    a.include_router(speech_router)
    a.state.speech_backend = Backend()
    a.state.config = SimpleNamespace(speech=SimpleNamespace(language="en", hotwords=""))
    c = TestClient(a)
    files = {"file": ("a.webm", b"x", "audio/webm")}
    assert c.post("/v1/speech/transcribe", files=files).json()["language"] == "ta"
    c.post("/v1/speech/transcribe", files=files, data={"language": "auto"})
    c.post("/v1/speech/transcribe", files=files, data={"language": "ml"})
    assert seen == ["en", None, "ml"]
