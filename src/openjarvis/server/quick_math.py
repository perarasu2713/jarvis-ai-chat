# ruff: noqa: E501
"""Exact answers for plain arithmetic ("234583*12345", "what is 25 × 48?").

Language models guess at big multiplications (Gemini answered
234583 × 12345 = 2,895,827,235; the right answer is 2,895,927,135), so a
message that is only a calculation is computed here, exactly and instantly.
Anything else (words, variables, units) goes to the model as before.
"""

from __future__ import annotations

import ast
import operator
import re
from decimal import Decimal, InvalidOperation, getcontext
from typing import Optional

getcontext().prec = 60

_PREFIX = re.compile(
    r"^\s*(?:(?:can you |could you |please |pls |hey |jarvis,? )*(?:what(?:'s| is)|whats|calculate|compute|"
    r"evaluate|solve|find|tell me)\s+)?",
    re.I,
)
_ALLOWED = re.compile(r"^[\d\s.,+\-*/x×÷^%()]+$")

_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}


def _eval(node: ast.AST) -> Decimal:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return Decimal(str(node.value))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _eval(node.operand)
        return v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > 200 or right != right.to_integral_value():
                raise ValueError("power too big")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ZeroDivisionError
        return _OPS[type(node.op)](left, right)
    raise ValueError("not arithmetic")


def _fmt(v: Decimal) -> str:
    if v == v.to_integral_value():
        return f"{int(v):,}"
    q = v.quantize(Decimal("1.0000000000")).normalize()
    whole, _, frac = format(q, "f").partition(".")
    sign = "-" if whole.startswith("-") else ""
    whole = f"{int(whole.lstrip('-') or 0):,}"
    return f"{sign}{whole}.{frac}" if frac else f"{sign}{whole}"


def answer(message: str) -> Optional[str]:
    """The exact result as a short Markdown line, or None if the message is
    not a plain calculation."""
    text = (message or "").strip()
    if not text or len(text) > 200:
        return None
    body = _PREFIX.sub("", text).strip().rstrip("?=!. ").strip()
    if (
        not body
        or not _ALLOWED.match(body)
        or not re.search(r"\d\s*[+\-*/x×÷^%]\s*\(?\s*-?\d", body)
    ):
        return None
    if re.fullmatch(r"\d{1,4}\s*[-/.]\s*\d{1,2}\s*[-/.]\s*\d{1,4}", body):
        return None  # a date like 2026-12-15 or 15/12/2026
    expr = re.sub(r"(?<=\d),(?=\d{3}\b)", "", body)  # 234,583 -> 234583
    if "," in expr:
        return None
    expr = expr.replace("×", "*").replace("x", "*").replace("÷", "/").replace("^", "**")
    try:
        value = _eval(ast.parse(expr, mode="eval"))
    except ZeroDivisionError:
        return "Division by zero is undefined."
    except (SyntaxError, ValueError, InvalidOperation, OverflowError):
        return None
    shown = (
        expr.replace("**", " ^ ")
        .replace("*", " × ")
        .replace("/", " ÷ ")
        .replace("+", " + ")
        .replace("%", " mod ")
    )
    shown = re.sub(
        r"(?<![\d.])(\d{4,})(?![\d.])", lambda m: f"{int(m.group(1)):,}", shown
    )
    shown = re.sub(r"\s+", " ", shown).strip()
    return f"{shown} = **{_fmt(value)}**"
