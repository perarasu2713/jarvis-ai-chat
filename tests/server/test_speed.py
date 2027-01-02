# ruff: noqa: E501
"""Nothing waits for something it doesn't need."""

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from openjarvis.server import accounts as acc
from openjarvis.server import fallback as fb
from openjarvis.server import http_pool, image_gen, web_research
from openjarvis.server import voice as v


@pytest.fixture(autouse=True)
def rested():
    fb.COOLDOWN.until.clear()
    v.reset_engine_state()
    yield
    fb.COOLDOWN.until.clear()
    v.reset_engine_state()


def _models(**delays):
    """delay before the first word per model; an exception instead = it fails"""
    opened, closed = [], []

    async def gen(name, msgs):
        opened.append(name)
        try:
            d = delays[name.replace("-", "_").replace("/", "_")]
            if isinstance(d, Exception):
                raise d
            await asyncio.sleep(d)
            yield f"{name} says hello. "
            yield "And more."
        finally:
            closed.append(name)

    return gen, opened, closed


def _ask(models, gen, outcome=None):
    async def go():
        return "".join([t async for t in fb.answer(models, [], gen, outcome=outcome)])

    t = time.monotonic()
    return asyncio.run(go()), time.monotonic() - t


def test_a_slow_model_gets_company_and_the_first_to_speak_answers(monkeypatch):
    monkeypatch.setattr(fb, "HEDGE_AFTER", 0.1)
    gen, opened, closed = _models(gemini_a=5, org_b=0.05, gemini_c=0)
    out = fb.Outcome()
    text, took = _ask(["gemini-a", "org/b", "gemini-c"], gen, out)
    assert text == "org/b says hello. And more." and took < 1 and out.model == "org/b"
    assert opened == ["gemini-a", "org/b"] and "gemini-a" in closed
    # the next question doesn't wait for the slow one again
    assert fb.COOLDOWN.active("gemini-a")


def test_a_quick_model_is_asked_alone(monkeypatch):
    monkeypatch.setattr(fb, "HEDGE_AFTER", 0.5)
    gen, opened, _ = _models(gemini_a=0.05, org_b=0)
    text, _ = _ask(["gemini-a", "org/b"], gen)
    assert text.startswith("gemini-a") and opened == ["gemini-a"] and not fb.COOLDOWN.active("gemini-a")


def test_the_slow_one_still_answers_when_the_backup_fails(monkeypatch):
    monkeypatch.setattr(fb, "HEDGE_AFTER", 0.05)
    gen, _, _ = _models(gemini_a=0.3, org_b=RuntimeError("429 quota"), gemini_c=0)
    out = fb.Outcome()
    text, _ = _ask(["gemini-a", "org/b", "gemini-c"], gen, out)
    assert text == "gemini-a says hello. And more." and out.failures[0][0] == "org/b"


def test_both_failing_goes_on_to_the_next(monkeypatch):
    monkeypatch.setattr(fb, "HEDGE_AFTER", 0.05)

    async def gen(name, msgs):
        if name == "gemini-c":
            yield "third says hello."
            return
        await asyncio.sleep(0.1)
        raise RuntimeError("429 quota")
        yield ""

    text, _ = _ask(["gemini-a", "org/b", "gemini-c"], gen)
    assert text == "third says hello."


def test_one_connection_is_shared_per_loop():
    async def go():
        async with http_pool.shared() as a:
            pass
        async with http_pool.shared() as b:
            return a is b and not a.is_closed

    assert asyncio.run(go())


# ── voice ──


def test_google_voice_is_marked_as_not_having_the_chosen_voice_and_speed(monkeypatch):
    tried = []

    async def edge(text, voice, speed):
        tried.append((voice, speed))
        raise RuntimeError("403, message='Invalid response status'")

    monkeypatch.setattr(v, "_edge", edge)
    monkeypatch.setattr(v, "_gtts", lambda text, lang, speed: b"mp3" + str(speed).encode())
    monkeypatch.setattr(v, "_installed", lambda m: True)
    out = asyncio.run(v.speak("Hello there", "en", "male", 1.45))
    assert out.engine == "gtts" and not out.as_asked and out.audio == b"mp31.0"
    # Microsoft said no: it isn't asked again for a while, and says so
    asyncio.run(v.speak("Another sentence", "en", "male", 1.45))
    assert tried == [("en-IN-PrabhatNeural", 1.45)] and v.engines()["edge"] is False
    assert v._down["edge"] - time.time() > 1000
    # another speed of the same sentence is ready at once
    assert asyncio.run(v.speak("Hello there", "en", "female", 0.8)).engine == "gtts+cache"


def test_microsoft_voice_speaks_as_asked(monkeypatch):
    async def edge(text, voice, speed):
        return f"{voice} {v._rate(speed)}".encode()

    monkeypatch.setattr(v, "_edge", edge)
    monkeypatch.setattr(v, "_installed", lambda m: True)
    out = asyncio.run(v.speak("வணக்கம்", "ta", "male", 1.45))
    assert out.as_asked and out.audio == b"ta-IN-ValluvarNeural +45%"


# ── pictures ──


@pytest.mark.parametrize("q", ["a logo for my shop", 'a card that says "Happy Birthday"', "draw three dogs", "a poster of a rocket"])
def test_pictures_with_words_or_numbers_are_checked(q):
    assert image_gen._EXACT.search(q)


@pytest.mark.parametrize("q", ["create an image of a lion in a forest", "draw a sunset over the sea", "a happy family in a park"])
def test_other_pictures_are_shown_at_once(q):
    assert not image_gen._EXACT.search(q)


# ── database ──


def test_copies_for_the_database_dont_hold_up_the_person(monkeypatch):
    go, kept = threading.Event(), []

    class Slow:
        def put_blob(self, key, data, meta):
            go.wait(5)
            kept.append(key)

        def trim_blobs(self, n):
            pass

    monkeypatch.setattr(acc, "cloud_accounts", lambda: Slow())
    t = time.monotonic()
    assert acc.keep_blob("picture:1", b"x") and time.monotonic() - t < 0.5 and not kept
    go.set()
    acc._background.submit(lambda: None).result(5)
    assert kept == ["picture:1"]


def test_saving_joins_only_when_another_device_saved(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server import accounts_router as ar
    from openjarvis.server import chat_memory as cm

    a = acc.Accounts(tmp_path / "a.db")
    acc.set_accounts(a)
    user = a.register("A B", "a@example.com", "Jarvis2026")
    monkeypatch.setattr(ar, "_signed_in", lambda request: user)
    joined = []
    real = cm.merge_stores
    monkeypatch.setattr(cm, "merge_stores", lambda o, n: joined.append(1) or real(o, n))
    app = FastAPI()
    app.include_router(ar.data_router)

    def store(cid, at):
        return json.dumps({"version": 1, "conversations": {cid: {"id": cid, "updatedAt": at, "messages": []}}})

    try:
        with TestClient(app) as c:
            put = lambda value, base=0: c.put("/v1/me/data/conversations", json={"value": value, "base": base}).json()  # noqa: E731
            first = put(store("x", 1))["updated"]
            assert len(joined) == 1
            second = put(store("x", 2), first)["updated"]
            assert len(joined) == 1  # same device, nothing new elsewhere
            put(store("phone", 3), second)
            got = put(store("x", 4), second)  # this page hasn't seen the phone's save
            assert len(joined) == 2 and set(json.loads(got["value"])["conversations"]) == {"x", "phone"}
    finally:
        acc.set_accounts(None)


# ── research ──


def _research(monkeypatch, question, **kw):
    asked, searched = [], []

    async def stream(engine, name, msgs, temperature, tokens):
        rules = msgs[0].content
        asked.append("plan" if "You plan web research" in rules else "check" if "fact-checker" in rules else "write")
        yield "" if asked[-1] == "plan" else '{"searches": []}' if asked[-1] == "check" else "C. Joseph Vijay [1]."

    async def search(q, limit=10, topic="general", client=None):
        searched.append(q)
        text = "C. Joseph Vijay is the Chief Minister of Tamil Nadu. Iron Man and Doctor Doom who wins. " * 9
        return [{"title": "Chief Minister of Tamil Nadu", "url": u, "text": text, "raw": text, "date": "", "score": 0.9} for u in ("https://tn.gov.in/cm", "https://en.wikipedia.org/wiki/CM")], "x"

    async def available():
        return SimpleNamespace(gemini_key=True, nim_models=[], local_models=[], can_use=lambda m: m.startswith("gemini"), local_chat_models=lambda: [])

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(web_research.web_search, "search", search)
    monkeypatch.setattr(web_research.web_search, "encyclopedia", nothing)
    monkeypatch.setattr(fb, "open_model_stream", stream)
    monkeypatch.setattr(fb, "availability", available)

    async def go():
        return [e async for e in web_research.run(question, None, "gemini-flash-lite-latest", **kw)]

    return asyncio.run(go()), asked, searched


def test_a_plain_question_is_searched_at_once(monkeypatch):
    events, asked, searched = _research(monkeypatch, "who is the CM of Tamil Nadu", quick=True)
    assert asked == ["write"] and searched == ["who is the CM of Tamil Nadu"]
    assert next(e for e in events if e["type"] == "final_text")["text"] == "C. Joseph Vijay."


def test_a_follow_up_keeps_its_subject_when_the_planner_is_busy(monkeypatch):
    history = [{"role": "user", "content": "Compare Iron man vs dr doom"}, {"role": "assistant", "content": "Both are…"}]
    _, _, searched = _research(monkeypatch, "Who is strong and who wins", history=history)
    assert "Iron man vs dr doom" in searched[0]


def test_the_shared_client_survives_many_uses():
    async def go():
        c = http_pool.client()
        assert isinstance(c, httpx.AsyncClient)
        return c.timeout.connect

    assert asyncio.run(go()) == 10
