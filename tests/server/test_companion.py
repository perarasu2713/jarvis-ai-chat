# ruff: noqa: E501
"""Feelings guidance and the crisis help line."""

import asyncio

import pytest

from openjarvis.core.types import Message, Role
from openjarvis.server import companion
from openjarvis.server import fallback as fb


def user(text):
    return Message(role=Role.USER, content=text)


@pytest.mark.parametrize(
    "text,label",
    [
        ("i feel so low today", "low or sad"),
        ("I'm so tired and exhausted after college", "tired or burnt out"),
        ("feeling lazy, no motivation to study", "unmotivated or lazy"),
        ("I'm really stressed about tomorrow", "stressed or anxious"),
        ("nobody cares about me, I'm lonely", "lonely"),
        ("I got placed at L&T!!", "happy or proud"),
        ("we broke up yesterday", "heartbreak or rejection"),
        ("I miss my amma and home", "homesick"),
    ],
)
def test_feelings_add_guidance(text, label):
    g = companion.guidance([user(text)])
    assert g and label in g and "No headings" in g


@pytest.mark.parametrize(
    "text",
    ["explain linked list", "what is 2+2", "summarize my resume", "give me java code for DP",
     "explain stress testing in software", "what is anxiety in psychology?", "write a happy birthday message",
     "how does exam evaluation work"],
)
def test_ordinary_questions_unchanged(text):
    assert companion.guidance([user(text)]) is None


def test_role_and_short_follow_up():
    g = companion.guidance([user("can you talk to me like my mom? i feel low")])
    assert "talk like their mom" in g and "never claim to be their real parent" in g
    g = companion.guidance([user("i feel so sad today"), Message(role=Role.ASSISTANT, content="I'm here."), user("idk")])
    assert g is not None


def test_crisis_guidance_and_help_line_always_added(monkeypatch):
    msgs = [user("i don't want to live anymore")]
    assert "may be thinking about hurting themselves" in companion.guidance(msgs)
    assert companion.is_crisis(msgs)

    from openjarvis.server import routes

    async def avail():
        return fb.Availability(local_models=[], gemini_key=True, nim_models=[])

    monkeypatch.setattr(fb, "availability", avail)

    async def first():
        yield "I'm really glad you told me."

    class Req:
        temperature, max_tokens, private = 0.7, 100, False

    async def go():
        it = await routes._with_backups(object(), "gemini-flash-lite-latest", first(), msgs, Req(), None, fb.Outcome())
        return "".join([t async for t in it])

    out = asyncio.run(go())
    assert out.startswith("I'm really glad") and "14416" in out and "112" in out
    # and not for ordinary questions
    msgs2 = [user("explain recursion")]

    async def go2():
        async def f():
            yield "Recursion is..."

        it = await routes._with_backups(object(), "gemini-flash-lite-latest", f(), msgs2, Req(), None, fb.Outcome())
        return "".join([t async for t in it])

    assert "14416" not in asyncio.run(go2())


def test_style_includes_guidance_only_for_feelings():
    from openjarvis.server.routes import ANSWER_STYLE, _with_answer_style

    sys_msg = Message(role=Role.SYSTEM, content="You are OpenJarvis.")
    out = _with_answer_style([sys_msg, user("i feel so lonely")])
    assert "caring, emotionally intelligent friend" in out[0].content
    out = _with_answer_style([sys_msg, user("explain OOP")])
    assert out[0].content.endswith(ANSWER_STYLE)


def test_study_question_after_personal_talk_gets_normal_answer():
    msgs = [user("talk to me like my mom, i feel low"), Message(role=Role.ASSISTANT, content="I'm here, kanna."),
            user("explain stress testing in software")]
    assert companion.guidance(msgs) is None
