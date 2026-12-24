# ruff: noqa: E501
"""Each kind of question gets the right game plan."""

import pytest

from openjarvis.core.types import Message, Role
from openjarvis.server.answer_style import PERSONA, guidance, question_type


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
