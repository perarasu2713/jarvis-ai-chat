import pytest

from openjarvis.server.quick_math import answer


@pytest.mark.parametrize(
    "q,result",
    [
        ("234583*12345", "**2,895,927,135**"),
        ("What is 24*34", "**816**"),
        ("what is 25 × 48?", "**1,200**"),
        ("234,583 x 12,345", "**2,895,927,135**"),
        ("calculate (12+8)/5", "**4**"),
        ("10/3", "**3.3333333333**"),
        ("2^10", "**1,024**"),
        ("-5 + 3", "**-2**"),
        ("17 % 5", "**2**"),
    ],
)
def test_exact(q, result):
    assert answer(q).endswith(result)


@pytest.mark.parametrize(
    "q",
    [
        "hi",
        "what is java",
        "explain 2 pillars of OOP",
        "what is 5",
        "2026-12-15",
        "15/12/2026",
        "x*y",
        "9^99999",
        "what are the steps to become a mature man",
    ],
)
def test_not_math(q):
    assert answer(q) is None


def test_division_by_zero():
    assert answer("5/0") == "Division by zero is undefined."
