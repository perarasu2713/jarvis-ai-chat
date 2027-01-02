# ruff: noqa: E501
"""Each kind of question gets the right game plan."""

import pytest

from openjarvis.core.types import Message, Role
from openjarvis.server.answer_style import PERSONA, depth, guidance, question_type


@pytest.mark.parametrize(
    "q,kind",
    [
        ("hii", "greeting"), ("hello jarvis", "greeting"), ("thank you", "greeting"), ("who are you", "greeting"),
        ("explain CNN for 13 marks", "exam"), ("can you explain me each OOps concept detailedly for 13 marks with code", "exam"),
        ("define OS for 2 marks", "exam"),
        ("Can you explain CNN still detailedly with diagrams and examples", "deep"),
        ("explain linked list in detail", "deep"),
        ("give me java code for a dynamic programming problem", "code"), ("explain OOPs in java", "code"),
        ("why am I getting NullPointerException", "code"),
        ("difference between TCP and UDP", "compare"), ("React vs Angular", "compare"),
        ("how to install docker on windows", "howto"),
        ("summarize this article", "summary"),
        ("write an email to my HR for leave", "writing"), ("write a poem about rain", "writing"),
        ("translate good morning in tamil", "translate"),
        ("what is an API?", "quick"), ("who is the CEO of Infosys?", "quick"),
    ],
)
def test_types(q, kind):
    assert question_type(q) == kind


def test_guidance_has_persona_and_plan():
    g = guidance([Message(role=Role.USER, content="explain CNN for 13 marks")])
    assert g.startswith(PERSONA) and "2200 to 3500 words" in g
    g = guidance([Message(role=Role.USER, content="explain OOP in java for 13 marks with code")])
    assert "dry run" in g  # exam about code also gets the code plan
    g = guidance([Message(role=Role.USER, content="hii")])
    assert "one or two warm, natural sentences" in g
    assert "reply in the language AND the script the user uses" in PERSONA


def test_file_question_uses_only_the_question():
    msg = Message(role=Role.USER, content="FILE TEXT about java code for 13 marks\n===== END OF FILES =====\n\nMy question about these files: summarize this")
    assert "key points as bullets" in guidance([msg])


def test_feelings_take_priority():
    from openjarvis.server.routes import _with_answer_style

    out = _with_answer_style([Message(role=Role.USER, content="i feel so tired today, explain nothing")])
    assert "caring, emotionally intelligent friend" in out[0].content


@pytest.mark.parametrize(
    "q,kind,size",
    [
        ("compare deep and shallow neural network", "compare", "normal"), ("compare lion vs tiger", "compare", "normal"),
        ("ok, thank you", "greeting", "short"), ("okay thanks bro", "greeting", "short"), ("super da", "greeting", "short"),
        ("which one is cheaper?", "choice", "short"), ("who is best?", "choice", "short"), ("who is safe?", "quick", "short"),
        ("top 10 programming languages", "list", "normal"), ("types of machine learning", "list", "normal"),
        ("make a study plan for GATE", "plan", "normal"), ("explain photosynthesis", "explain", "normal"),
        ("everything about black holes", "deep", "long"), ("give a very long explanation of world war 2", "deep", "long"),
        ("explain blockchain in short", "explain", "short"), ("what is the capital of France", "quick", "short"),
        ("how to make chicken biryani", "howto", "normal"),
    ],
)
def test_the_form_and_length_fit_the_question(q, kind, size):
    assert question_type(q) == kind and depth(q) == size


def test_short_request_wins_and_form_rules_are_always_there():
    from openjarvis.server.routes import ANSWER_STYLE, _with_answer_style

    g = guidance([Message(role=Role.USER, content="explain blockchain in 2 lines")])
    assert "Keep strictly to the length" in g and "## headings that" not in g
    out = _with_answer_style([Message(role=Role.USER, content="what is TCP")])[0].content
    assert ANSWER_STYLE in out and "no source numbers like [1]" in out and "For the user it is now " in out


def test_big_answers_use_the_strongest_free_model_and_fall_back(monkeypatch):
    import asyncio

    from openjarvis.server import fallback as fb

    fb.COOLDOWN.until.clear()
    avail = fb.Availability(local_models=[], gemini_key=True, nim_models=["nvidia/x"])
    order = ["gemini-flash-lite-latest", "nvidia/x"]
    assert fb.strongest_first(order, avail) == [fb.STRONG_MODEL, *order]
    assert fb.strongest_first(["nvidia/x", "gemini-flash-lite-latest"], avail)[0] == "nvidia/x"  # the user's own choice
    asked = []

    async def stream(name, msgs):
        asked.append(name)
        if name == fb.STRONG_MODEL:
            raise asyncio.TimeoutError()
        yield "Done well."

    async def go():
        return "".join([t async for t in fb.answer(fb.strongest_first(order, avail), [], stream, continue_message=lambda p: [])])

    assert asyncio.run(go()) == "Done well." and asked == [fb.STRONG_MODEL, "gemini-flash-lite-latest"]
    assert fb.strongest_first(order, avail) == order  # rested for a while
    fb.COOLDOWN.until.clear()
