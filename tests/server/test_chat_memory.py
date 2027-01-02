# ruff: noqa: E501
"""Jarvis remembers this chat, the person's earlier chats, and what they said."""

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from openjarvis.core.types import Message, Role
from openjarvis.server import accounts as acc
from openjarvis.server import chat_memory as cm

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2027, 1, 2, 18, 0, tzinfo=IST)


def U(t):
    return Message(role=Role.USER, content=t)


def A(t):
    return Message(role=Role.ASSISTANT, content=t)


def chat(cid, title, at, *pairs, **extra):
    ms = int(at.timestamp() * 1000)
    msgs = []
    for n, (q, a) in enumerate(pairs):
        msgs.append({"id": f"{cid}{n}u", "role": "user", "content": q, "timestamp": ms + n * 60000, **extra})
        msgs.append({"id": f"{cid}{n}a", "role": "assistant", "content": a, "timestamp": ms + n * 60000 + 5000, **extra})
    return {"id": cid, "title": title, "createdAt": ms, "updatedAt": ms + len(pairs) * 60000, "model": "m", "messages": msgs}


def store(*chats, **extra):
    return json.dumps({"version": 1, "activeId": None, "conversations": {c["id"]: c for c in chats}, **extra})


YESTERDAY = NOW - timedelta(days=1)
CHATS = store(
    chat("c1", "Java basics", YESTERDAY, ("explain polymorphism in java", "Polymorphism lets one method behave differently."), ("my exam is on 20 January", "Good luck!")),
    chat("c2", "Trip ideas", NOW - timedelta(days=15), ("plan a trip to Munnar for 3 days", "Day 1: tea gardens. Stay at Hill View, about Rs 4,500.")),
    chat("c3", "NeuroDrive", NOW - timedelta(days=40), ("my project is NeuroDrive, it detects driver drowsiness", "Nice project."), ("I live in Chennai", "Great city.")),
)


@pytest.fixture
def people(tmp_path):
    a = acc.Accounts(tmp_path / "a.db")
    acc.set_accounts(a)
    one = a.register("PERARASU M", "one@example.com", "Jarvis2026")
    two = a.register("Recruiter", "two@example.com", "Jarvis2026")
    a.put_data(one.id, "conversations", CHATS)
    yield SimpleNamespace(acc=a, one=one, two=two)
    acc.set_accounts(None)
    cm._cache.clear()


RECALLS = [
    "What question did I ask at the start of this chat?",
    "no, its wrong. I asked about API?",
    "now also, you wrong. See clearly, I asked for what is an API?",
    "what did we talk about yesterday",
    "do you remember my exam date",
    "what was my first question",
    "how many questions did I ask so far",
    "show me our previous conversation",
    "நான் முதலில் என்ன கேட்டேன்?",
    "naan enna ketten",
    "मैंने पहले क्या पूछा था",
]
NOT_RECALL = [
    "what is an API",
    "explain the first law of motion",
    "how do I ask for a raise",
    "what should I say in an interview",
    "gold price today in Chennai",
    "who gave the first Nobel prize",
    "explain chat applications",
    "write a message to my manager",
]


@pytest.mark.parametrize("q", RECALLS)
def test_notices_questions_about_the_past(q):
    assert cm.asks_about_past(q)


@pytest.mark.parametrize("q", NOT_RECALL)
def test_other_questions_are_not_about_the_past(q):
    assert not cm.asks_about_past(q)


# the exact chat from the live test
LIVE = [
    U("what is an API"), A("An API is a messenger."),
    U("who is the CM of Tamil Nadu"), A("C. Joseph Vijay."),
    U("Can you name the 7 certificates?"), A("1. NPTEL …"),
    U("create an image of a lion in a forest"), A("![Lion in a forest](/v1/images/90a4)\n\nHere is your picture."),
]


def test_the_first_question_is_known_however_it_is_asked():
    for q in RECALLS[:3]:
        out = cm.notes([*LIVE, U(q)], now=NOW)
        assert "1. what is an API" in out and "4. create an image of a lion" in out
        assert "sent 4 messages" in out


def test_file_text_is_not_mistaken_for_what_the_person_typed():
    q = U("FILE TEXT secret words\n===== END OF FILES =====\n\nMy question about these files: what was my first question?")
    out = cm.notes([*LIVE, q], now=NOW)
    assert "1. what is an API" in out and "secret words" not in out


def test_ordinary_questions_get_no_notes(people):
    assert cm.notes([U("what is an API")], user=people.one, now=NOW) == ""


@pytest.mark.parametrize("q,has,hasnt", [
    ("what did we talk about yesterday", ["polymorphism", "1 January 2027"], ["Munnar"]),
    ("what did I ask 2 weeks ago", ["Munnar"], ["polymorphism"]),
    ("which hotel did you suggest for the Munnar trip?", ["Hill View", "18 December 2026"], ["Polymorphism lets"]),
    ("what did I ask you on 1 January?", ["polymorphism"], ["Munnar"]),
    ("show our previous chats", ["Java basics", "Trip ideas", "NeuroDrive"], []),
    ("what did I say about quantum biology?", ["nothing about this was found"], []),
    ("what did we discuss 5 days ago", ["no saved chats from 5 days ago"], ["polymorphism"]),
])
def test_finds_things_from_earlier_days(people, q, has, hasnt):
    out = cm.notes([U(q)], chat_id="new", user=people.one, now=NOW).split("THE PERSON TOLD YOU")[0]
    for h in has:
        assert h in out, out
    for h in hasnt:
        assert h not in out, out


def test_facts_the_person_stated(people):
    out = cm.notes([U("suggest a topic for my seminar")], user=people.one, now=NOW)
    for fact in ("my exam is on 20 January", "my project is NeuroDrive", "I live in Chennai"):
        assert fact in out


def test_another_person_never_sees_them(people):
    for q in ("what did we talk about yesterday", "what is my project?", "do you remember my exam date"):
        out = cm.notes([U(q)], user=people.two, now=NOW)
        assert "NeuroDrive" not in out and "20 January" not in out and "olymorphism" not in out
    assert "NeuroDrive" not in cm.notes([U("what is my project?")], user=None, now=NOW)


def test_newest_statement_wins_and_forget_works():
    raw = store(
        chat("a", "x", NOW - timedelta(days=9), ("my exam is on 5 May", "ok"), ("My favourite colour is blue", "ok"), ("remember that my guide is Dr. Latha", "ok")),
        chat("b", "y", NOW - timedelta(days=1), ("my exam is on 9 May", "ok"), ("forget my favourite colour", "ok")),
    )
    facts = [f.text for f in cm.read_record(raw).facts]
    assert facts == ["my exam is on 9 May", "my guide is Dr. Latha"]
    assert not any("colour" in t.question and "forget" not in t.question for t in cm.read_record(raw).turns)


@pytest.mark.parametrize("text", [
    "my password is Jarvis2026", "my otp is 4455", "my card number is 4111111111111111", "what is my name is a song?",
    "my question is about java", "I have a doubt", "why is my code failing", "I love it", "my answer is wrong",
])
def test_secrets_and_questions_are_not_facts(text):
    assert cm.facts_in(text, 0)[0] == []


def test_private_answers_stay_out():
    raw = store(chat("p", "salary", YESTERDAY, ("what is the salary in this file", "Rs 90,000"), private=True))
    assert cm.read_record(raw).turns == []


def test_a_very_long_chat_keeps_what_matters():
    talk = [U("My brother's wedding is on 14 March in Madurai"), A("Noted.")]
    for n in range(600):
        talk += [U(f"question number {n} about topic{n}"), A(f"Answer {n}. " + "filler words here " * 30)]
    talk.append(U("when is the wedding of my brother?"))
    kept, note = cm.fit(talk, cm.CLOUD_BUDGET)
    size = sum(len(m.content) for m in kept) + len(note)
    assert size < cm.CLOUD_BUDGET * 1.05 and kept[0].role == Role.USER and kept[-1] is talk[-1]
    assert "14 March in Madurai" in note and "sent 601 messages" in note
    assert "1. My brother's wedding" in note and "601. question number 599" in note
    _, note = cm.fit([*talk[:-1], U("what was answer about topic37?")], cm.CLOUD_BUDGET)
    assert "Answer 37." in note


def test_short_chats_are_sent_whole():
    kept, note = cm.fit([*LIVE, U("ok")], cm.CLOUD_BUDGET)
    assert len(kept) == 9 and note == ""


def test_reading_is_fast_and_cached(people):
    big = [chat(f"b{n}", f"t{n}", NOW - timedelta(hours=n), *[(f"q{n}-{k} about subject{k}", "text " * 300) for k in range(20)]) for n in range(150)]
    people.acc.put_data(people.one.id, "conversations", store(*big))
    t = time.time()
    cm.record_of(people.one.id)
    assert time.time() - t < 6
    t = time.time()
    assert "subject7" in cm.notes([U("what did I ask about subject7 before")], user=people.one, now=NOW)
    assert time.time() - t < 1
    # a new save is seen at once
    people.acc.put_data(people.one.id, "conversations", CHATS)
    assert "Munnar" in cm.notes([U("what did I ask about Munnar")], user=people.one, now=NOW)


def test_deleting_a_chat_removes_it_from_memory(people):
    new = json.loads(CHATS)
    del new["conversations"]["c2"]
    new["deleted"] = {"c2": int(NOW.timestamp() * 1000)}
    people.acc.put_data(people.one.id, "conversations", cm.merge_stores(CHATS, json.dumps(new)))
    assert "Hill View" not in cm.notes([U("which hotel did you suggest for the Munnar trip?")], user=people.one, now=NOW)


# ── two devices ──


def test_two_devices_keep_each_others_chats():
    phone = store(json.loads(CHATS)["conversations"]["c1"], chat("ph", "phone", NOW, ("hi", "hello")))
    laptop = store(json.loads(CHATS)["conversations"]["c1"], chat("lp", "laptop", NOW, ("hey", "hello")))
    got = json.loads(cm.merge_stores(phone, laptop))["conversations"]
    assert set(got) == {"c1", "ph", "lp"}


def test_the_longer_newer_copy_of_a_chat_wins():
    old, new = chat("x", "x", YESTERDAY, ("a", "b")), chat("x", "x", YESTERDAY, ("a", "b"), ("c", "d"))
    for first, second in ((store(old), store(new)), (store(new), store(old))):
        assert len(json.loads(cm.merge_stores(first, second))["conversations"]["x"]["messages"]) == 4


def test_deleted_chats_stay_deleted_and_same_data_is_untouched():
    at = int(NOW.timestamp() * 1000)
    gone = store(deleted={"c1": at, "c2": at, "c3": at})
    assert json.loads(cm.merge_stores(CHATS, gone))["conversations"] == {}
    # an old page that still has them doesn't bring them back
    assert json.loads(cm.merge_stores(gone, CHATS))["conversations"] == {}
    assert cm.merge_stores(CHATS, CHATS) is CHATS
    for bad in ("not json", "[]", '{"a":1}'):
        assert cm.merge_stores(CHATS, bad) == bad and cm.merge_stores(bad, CHATS) == CHATS


def test_the_server_joins_saves_and_says_so(people, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server import accounts_router as ar

    app = FastAPI()
    app.include_router(ar.data_router)
    monkeypatch.setattr(ar, "_signed_in", lambda request: people.one)
    with TestClient(app) as c:
        mine = store(chat("new", "n", NOW, ("hi", "yo")))
        r = c.put("/v1/me/data/conversations", json={"value": mine}).json()
        assert set(json.loads(r["value"])["conversations"]) == {"c1", "c2", "c3", "new"}
        again = c.put("/v1/me/data/conversations", json={"value": r["value"]}).json()
        assert "value" not in again
        got = c.get("/v1/me/data/conversations", params={"since": again["updated"]}).json()
        assert got["value"] is None and got["unchanged"]
        assert c.get("/v1/me/data/conversations", params={"since": again["updated"] - 5}).json()["value"]


# ── in a real request ──


def test_the_model_gets_the_whole_chat_and_the_notes(people, monkeypatch):
    from openjarvis.core.config import JarvisConfig
    from openjarvis.server import fallback, routes
    from openjarvis.server.models import ChatCompletionRequest

    sent = {}

    async def backups(engine, model, first, messages, req, cfg, outcome):
        sent["messages"] = messages

        async def one():
            yield "ok"

        return one()

    monkeypatch.setattr(routes, "_with_backups", backups)
    monkeypatch.setattr(routes, "_uses_direct_cloud_router", lambda *a: True)
    assert fallback is not None
    body = ChatCompletionRequest(
        model="gemini-flash-lite-latest", stream=True, direct=True, conversation_id="now",
        messages=[*({"role": m.role.value, "content": m.content} for m in LIVE), {"role": "user", "content": "what was my first question, and what is my project?"}],
    )
    tok = acc.current_user.set(people.one)
    try:
        async def go():
            r = await routes._handle_stream(SimpleNamespace(), body.model, body, app_config=JarvisConfig())
            async for _ in r.body_iterator:
                pass

        asyncio.run(go())
    finally:
        acc.current_user.reset(tok)
    msgs = sent["messages"]
    assert msgs[0].role == Role.SYSTEM and sum(m.role == Role.SYSTEM for m in msgs) == 1 and len(msgs) == 10
    assert "1. what is an API" in msgs[0].content and "my project is NeuroDrive" in msgs[0].content


def test_names_and_greetings():
    from openjarvis.server import answer_style as s

    tok = acc.current_user.set(SimpleNamespace(id=1, name="PERARASU M", is_owner=True))
    try:
        assert "Perarasu," in s.persona("hi") and "Perarasu," in s.persona("what is my name")
        assert "Perarasu" not in s.persona("how many certificates are in this PDF")
    finally:
        acc.current_user.reset(tok)
    assert s.question_type("Can you explain me the process of making an delicious sweet") == "howto"


def test_files_are_left_out_of_questions_about_the_chat():
    from openjarvis.server.chat_files import ChatFile, Chunk, pick_files

    f = ChatFile(id="1", name="MY_CERTIFICATES.pdf", kind="pdf", size=1, chars=40, created=1.0, chunks=[Chunk("page 1", "question asked start chat certificate NPTEL")])
    assert pick_files([f], "What question did I ask at the start of this chat?", followup=True, last_ids=["1"]) == ([], False)
    assert pick_files([f], "what did I ask about the pdf file?", followup=True, last_ids=["1"])[0] == [f]


def test_dates_are_in_the_persons_time_zone():
    late = datetime(2027, 1, 1, 20, 0, tzinfo=timezone.utc)  # already 2 January in India
    assert cm._stamp(late.timestamp(), IST) == "Saturday, 2 January 2027, 1:30 AM"
