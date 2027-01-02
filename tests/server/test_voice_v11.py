# ruff: noqa: E501
"""v11: pure-language answers, long detailed answers, Gemini speech-to-text."""

import asyncio
import io
import json
import math
import struct
import wave

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.core.types import Message, Role
from openjarvis.server import cloud_stt
from openjarvis.server import voice as V
from openjarvis.server.answer_style import guidance, question_type, requested_language


def _style(text, spoken=""):
    from openjarvis.server.routes import _with_answer_style

    V.spoken_reply.set(spoken)
    try:
        return _with_answer_style([Message(role=Role.USER, content=text)])[0].content
    finally:
        V.spoken_reply.set("")


@pytest.mark.parametrize("q,code", [
    ("can you explain what is syntax error in tamil", "ta"), ("tamil la sollu", "ta"), ("தமிழில் சொல்லு", "ta"),
    ("hindi me batao", "hi"), ("हिंदी में बताओ", "hi"), ("translate to malayalam", "ml"),
    ("what is tamil nadu capital", ""), ("tell me about the Tamil language", ""), ("explain OOP in Java", ""),
])
def test_requested_language(q, code):
    assert requested_language(q) == code


def test_typed_in_tamil_gets_pure_tamil_rule():
    g = guidance([Message(role=Role.USER, content="can you explain what is syntax error in tamil")])
    assert "in Tamil script (தமிழ்)" in g and "not Tamil written in English letters" in g
    assert "only when the user themselves writes that mix" in g


def test_spoken_reply_is_pure_language_and_never_points_at_screen():
    out = _style("பைத்தான் என்றால் என்ன?", spoken="ta")
    assert "never Tamil written in English letters (no Tanglish/Hinglish)" in out
    assert "Never say that details are on the screen" in out and "2 to 6" in out


def test_spoken_english_question_asking_for_tamil_answers_in_tamil():
    out = _style("explain syntax error in tamil", spoken="en")
    assert "Reply in Tamil, written in Tamil script" in out


def test_spoken_detailed_question_gets_a_long_spoken_answer():
    out = _style("explain neural networks in detail", spoken="en")
    assert "20 to 40 sentences" in out


def test_long_exam_answer_rules():
    g = guidance([Message(role=Role.USER, content="give me detailed 15 mark answer for ANN and CNN with diagrams")])
    assert question_type("give me detailed 15 mark answer for ANN and CNN with diagrams") == "exam"
    assert "2200 to 3500" in g and "at least one clear labelled text diagram per main concept" in g
    assert "1500 to 3000 words" in guidance([Message(role=Role.USER, content="explain CNN in detail")])


def test_long_questions_get_a_big_token_budget(monkeypatch):
    """exam/deep questions raise max_tokens to 16000; others are untouched."""
    import openjarvis.server.routes as routes

    seen = {}

    async def fake_stream(engine, model, req, *a, **k):
        seen["max"] = req.max_tokens
        from fastapi.responses import JSONResponse
        return JSONResponse({})

    monkeypatch.setattr(routes, "_handle_stream", fake_stream)
    from types import SimpleNamespace

    app = FastAPI()
    app.include_router(routes.router)
    app.state.engine = SimpleNamespace()
    app.state.agent = None
    app.state.config = None
    app.state.model = "gemini-flash-lite-latest"
    c = TestClient(app)
    body = {"model": "gemini-flash-lite-latest", "stream": True, "max_tokens": 4096, "direct": True}
    c.post("/v1/chat/completions", json={**body, "messages": [{"role": "user", "content": "explain CNN for 15 marks"}]})
    assert seen.get("max") == 16000
    c.post("/v1/chat/completions", json={**body, "messages": [{"role": "user", "content": "hi"}]})
    assert seen.get("max") == 4096


def _wav(seconds=0.5):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(2000 * math.sin(i / 5))) for i in range(int(16000 * seconds))))
    return buf.getvalue()


def test_gemini_transcribes_in_native_script(monkeypatch):
    sent = {}

    def handler(request: httpx.Request):
        sent["url"] = str(request.url)
        sent["body"] = json.loads(request.content)
        sent["key"] = request.headers.get("x-goog-api-key")
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"text": "பைத்தான் என்றால் என்ன?", "language": "ta"}'}]}}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(cloud_stt.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(cloud_stt, "gemini_key", lambda: "AQ.test")
    text, lang = asyncio.run(cloud_stt.transcribe(_wav(), "ta"))
    assert (text, lang) == ("பைத்தான் என்றால் என்ன?", "ta")
    parts = sent["body"]["contents"][0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "audio/wav" and sent["key"] == "AQ.test"
    assert "Tamil in Tamil script" in parts[1]["text"] and "speaking Tamil" in parts[1]["text"]
    assert ":generateContent" in sent["url"]


def test_webm_is_converted_to_wav():
    av = pytest.importorskip("av")
    buf = io.BytesIO()
    with av.open(buf, "w", format="webm") as c:
        s = c.add_stream("libopus", rate=48000)
        import numpy as np
        frame = av.AudioFrame.from_ndarray(np.zeros((1, 48000), dtype="int16"), format="s16", layout="mono")
        frame.rate = 48000
        for p in s.encode(frame):
            c.mux(p)
        for p in s.encode(None):
            c.mux(p)
    out = cloud_stt.to_wav(buf.getvalue())
    with wave.open(io.BytesIO(out)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getnframes() > 8000


def _stt_app(monkeypatch, gemini_ok=True):
    from types import SimpleNamespace

    from openjarvis.server.api_routes import speech_router

    calls = []

    class Whisper:
        backend_id = "whisper"
        supports_hotwords = False

        def transcribe(self, audio, format="wav", language=None):
            calls.append("whisper")
            return SimpleNamespace(text="local words", language="en", confidence=0.9, duration_seconds=1.0)

    async def fake(audio, language=None):
        calls.append(("gemini", language))
        if not gemini_ok:
            raise RuntimeError("quota")
        return "வணக்கம்", "ta"

    monkeypatch.setattr(cloud_stt, "enabled", lambda: True)
    monkeypatch.setattr(cloud_stt, "transcribe", fake)
    a = FastAPI()
    a.include_router(speech_router)
    a.state.speech_backend = Whisper()
    a.state.config = None
    return TestClient(a), calls


def test_transcribe_uses_gemini_then_falls_back(monkeypatch):
    c, calls = _stt_app(monkeypatch)
    f = {"file": ("a.webm", b"x" * 100, "audio/webm")}
    assert c.post("/v1/speech/transcribe", files=f, data={"language": "auto"}).json()["text"] == "வணக்கம்"
    assert calls == [("gemini", None)]
    assert c.post("/v1/speech/transcribe", files=f, data={"language": "auto", "private": "1"}).json()["text"] == "local words"
    c2, calls2 = _stt_app(monkeypatch, gemini_ok=False)
    assert c2.post("/v1/speech/transcribe", files=f).json()["text"] == "local words" and calls2[-1] == "whisper"


def test_slow_memory_never_holds_up_an_answer(monkeypatch):
    import time as _t

    import openjarvis.tools.storage.context as ctx

    monkeypatch.setattr(ctx, "inject_context", lambda *a, **k: _t.sleep(4) or a[1])
    import openjarvis.server.routes as routes

    seen = {}

    async def fake_stream(engine, model, req, *a, **k):
        seen["at"] = _t.time()
        from fastapi.responses import JSONResponse
        return JSONResponse({})

    monkeypatch.setattr(routes, "_handle_stream", fake_stream)
    from types import SimpleNamespace

    app = FastAPI()
    app.include_router(routes.router)
    app.state.engine = SimpleNamespace()
    app.state.agent = None
    app.state.memory_backend = object()
    app.state.memory_service = None
    app.state.config = SimpleNamespace(
        agent=SimpleNamespace(context_from_memory=True, default_agent="", tools=""),
        memory=SimpleNamespace(context_top_k=3, context_min_score=0.1, context_max_tokens=500),
    )
    started = _t.time()
    TestClient(app).post("/v1/chat/completions", json={"model": "m", "stream": True, "direct": True, "messages": [{"role": "user", "content": "hi"}]})
    assert seen and seen["at"] - started < 2.5


def _collect(gen):
    async def run():
        return [t async for t in gen]
    return "".join(asyncio.run(run()))


def test_screen_talk_is_removed_from_spoken_replies():
    from openjarvis.server.routes import _drop_screen_talk

    async def toks():
        for t in ["An abstract class can't be created directly, Perarasu. ", "Child classes fill in its methods. ",
                  "The full details and code examples are right on ", "your screen.", "\nAnything else?"]:
            yield t

    out = _collect(_drop_screen_talk(toks()))
    assert "screen" not in out and "Child classes fill in its methods." in out and "Anything else?" in out
    assert out.startswith("An abstract class")

    async def tamil():
        yield "பைதான் ஒரு மொழி. விவரங்கள் உங்கள் திரையில் உள்ளன. நன்றி!"

    out = _collect(_drop_screen_talk(tamil()))
    assert "திரையில்" not in out and "நன்றி!" in out


def test_in_tamil_is_not_a_translation_request():
    g = guidance([Message(role=Role.USER, content="explain syntax error in tamil")])
    assert "pronunciation" not in g.lower() and "in Tamil script" in g
    assert question_type("translate good morning to tamil") == "translate"


def test_footer_tier_matches_the_question(monkeypatch):
    import openjarvis.server.routes as routes

    seen = {}

    async def fake_stream(engine, model, req, *a, **k):
        seen["tier"] = next(x.tier for x in (*a, *k.values()) if hasattr(x, "tier"))
        from fastapi.responses import JSONResponse
        return JSONResponse({})

    monkeypatch.setattr(routes, "_handle_stream", fake_stream)
    from types import SimpleNamespace

    app = FastAPI()
    app.include_router(routes.router)
    app.state.engine = SimpleNamespace(); app.state.agent = None; app.state.config = None
    c = TestClient(app)
    body = {"model": "m", "stream": True, "direct": True}
    c.post("/v1/chat/completions", json={**body, "messages": [{"role": "user", "content": "give me a 15 mark answer for ANN and CNN"}]})
    assert seen["tier"] == "very_complex"


def test_spoken_replies_come_in_short_paragraphs():
    out = _style("explain how to make biryani step by step", spoken="en")
    assert "short paragraphs separated by a blank line" in out and "Step one:" in out


def test_concept_questions_are_organised_by_topic_not_steps():
    out = _style("Could you explain me about abstract class in Java?", spoken="en")
    assert "never call them steps" in out and 'like \"Step one:\"' not in out
    out = _style("explain the process of making tomato rice", spoken="en")
    assert 'like "Step one:"' in out


def test_busy_speech_models_hand_over_and_end_at_whisper(monkeypatch):
    """One used-up free limit must not switch the microphone off."""
    from openjarvis.server import image_gen

    asked = []

    def handler(request):
        asked.append(request.url.path)
        if "generateContent" in request.url.path:
            return httpx.Response(429, json={"error": {"message": "quota"}})
        body = json.loads(request.content)
        assert body["audio"] and body["language"] == "ta"
        assert request.headers["authorization"] == "Bearer tok"
        return httpx.Response(200, json={"success": True, "result": {"text": " வணக்கம் ", "transcription_info": {"language": "ta"}}})

    real = httpx.AsyncClient
    monkeypatch.setattr(cloud_stt.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(cloud_stt, "gemini_key", lambda: "AQ.test")
    monkeypatch.setattr(image_gen, "_cf_creds", lambda: ("acct", "tok"))
    assert asyncio.run(cloud_stt.transcribe(_wav(), "ta")) == ("வணக்கம்", "ta")
    assert len(asked) == 4 and asked[-1].endswith("/ai/run/@cf/openai/whisper-large-v3-turbo")
    # nothing left: an error that names no key, address or account
    monkeypatch.setattr(image_gen, "_cf_creds", lambda: ("", ""))
    try:
        asyncio.run(cloud_stt.transcribe(_wav(), "ta"))
        raise AssertionError("should fail")
    except RuntimeError as exc:
        assert "HTTP 429" in str(exc) and "http://" not in str(exc) and "AQ." not in str(exc)
