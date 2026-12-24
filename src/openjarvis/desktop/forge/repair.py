# ruff: noqa: E501
"""The debugging agent: find the root cause, apply targeted edits.

The model answers in a plain-text edit format (no JSON, so long code can't
break the reply):

    ROOT CAUSE: <one sentence>
    FILE: static/js/app.js
    <<<<<<< SEARCH
    exact lines from the current file
    =======
    the corrected lines
    >>>>>>> REPLACE

A whole new file (or a tiny file rewritten) uses ``<<<<<<< FULL`` ... ``>>>>>>> END``.
``PACKAGES: name, name`` asks for missing pip packages.
Edits that don't match the file are reported back in the next round.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List

REPAIR_PROMPT = """You are the debugging agent of JARVIS Forge. The project below fails its tests.
Find the ROOT CAUSE of each problem (read the traceback / console message, open the named file and line),
then fix it with the SMALLEST targeted edits. Do not rewrite files that are fine. Do not touch files marked read-only.
If a test itself is wrong (wrong selector, wrong URL), fix the test; if the app is wrong, fix the app.
A link/import/fetch of a missing file: point it to the existing file that has that code, or create the
file with a FULL block; never leave a reference to a file that doesn't exist.
"UX:" problems are real defects too: add labels/alt/aria-label, raise text contrast, make dead buttons do
something visible (toggle, open, filter, or show a message), fix horizontal overflow on phones.

User's request: {request}
Stack: {stack}
{extra}
PROBLEMS (from real test runs):
{problems}

EARLIER REPAIR ATTEMPTS (don't repeat what didn't work):
{history}

PROJECT FILES (files named in the problems are shown with line numbers like "  12| code"; the number and "| " are NOT part of the file, never copy them into SEARCH blocks):
{files}

Answer in this exact format (as many FILE blocks as needed):
ROOT CAUSE: <one sentence>
FILE: <relative path>
<<<<<<< SEARCH
<exact lines copied from the current file, enough to be unique>
=======
<replacement lines>
>>>>>>> REPLACE
For a new file or a full rewrite of a short file:
FILE: <relative path>
<<<<<<< FULL
<entire file>
>>>>>>> END
If a pip package is missing: PACKAGES: <name>, <name>"""

_BLOCK = re.compile(
    r"FILE:\s*(?P<path>[^\n]+)\n(?:```[\w-]*\n)?<{5,9} ?(?P<kind>SEARCH|FULL)\s*\n(?P<a>.*?)(?:\n={5,9}\s*\n(?P<b>.*?))?\n>{5,9} ?(?:REPLACE|END)",
    re.S,
)


@dataclass
class Edit:
    path: str
    kind: str  # search | full
    search: str = ""
    replace: str = ""


@dataclass
class RepairPlan:
    root_cause: str = ""
    edits: List[Edit] = field(default_factory=list)
    packages: List[str] = field(default_factory=list)
    raw: str = ""


_NUM_PREFIX = re.compile(r"^ {0,6}\d{1,5}\| ?", re.M)


def _unnumber(block: str) -> str:
    """Models copy the '  12| ' line numbers they were shown; remove them."""
    lines = [ln for ln in block.split("\n") if ln.strip()]
    if lines and sum(1 for ln in lines if _NUM_PREFIX.match(ln)) >= max(
        1, len(lines) * 0.6
    ):
        return _NUM_PREFIX.sub("", block)
    return block


def parse(text: str) -> RepairPlan:
    plan = RepairPlan()
    m = re.search(r"ROOT CAUSE:\s*(.+)", text or "")
    if m:
        plan.root_cause = m.group(1).strip()[:300]
    for b in _BLOCK.finditer(text or ""):
        path = b.group("path").strip().strip("`*").strip()
        if b.group("kind") == "FULL":
            plan.edits.append(Edit(path, "full", replace=_unnumber(b.group("a"))))
        else:
            plan.edits.append(
                Edit(
                    path,
                    "search",
                    search=_unnumber(b.group("a")),
                    replace=_unnumber(b.group("b") or ""),
                )
            )
    m = re.search(r"PACKAGES:\s*(.+)", text or "")
    if m:
        plan.packages = [p.strip() for p in m.group(1).split(",") if p.strip()][:6]
    return plan


def _loose(text: str) -> str:
    return "\n".join(
        line.rstrip() for line in text.replace("\r\n", "\n").split("\n")
    ).strip("\n")


def apply_edit(content: str, edit: Edit) -> tuple:
    """(new content, ok). Exact match first, then whitespace-tolerant."""
    if edit.kind == "full":
        return edit.replace.rstrip() + "\n", True
    if not edit.search.strip():
        return content, False
    if edit.search in content:
        return content.replace(edit.search, edit.replace, 1), True
    lc, ls = _loose(content), _loose(edit.search)
    if ls and ls in lc:
        return lc.replace(ls, _loose(edit.replace), 1) + "\n", True
    # match ignoring indentation differences line by line
    c_lines = content.split("\n")
    s_lines = [x.strip() for x in edit.search.strip("\n").split("\n")]
    n = len(s_lines)
    for i in range(len(c_lines) - n + 1):
        if [x.strip() for x in c_lines[i : i + n]] == s_lines:
            indent = re.match(r"\s*", c_lines[i]).group(0)
            rep = [
                indent + x.lstrip() if x.strip() else x
                for x in edit.replace.strip("\n").split("\n")
            ]
            return "\n".join(c_lines[:i] + rep + c_lines[i + n :]), True
    return content, False


def files_for_prompt(
    files: Dict[str, str], focus: List[str], budget: int = 38000
) -> str:
    """Files named in the errors first and complete; the rest as space allows."""
    order = [p for p in focus if p in files] + [
        p for p in sorted(files) if p not in focus
    ]
    out, used = [], 0
    for p in order:
        c = files[p]
        if used + len(c) > budget and p not in focus:
            out.append(f"--- {p} --- ({len(c)} chars, not shown)")
            continue
        used += len(c)
        numbered = (
            "\n".join(f"{i + 1:4d}| {line}" for i, line in enumerate(c.split("\n")))
            if p in focus
            else c
        )
        out.append(f"--- {p} ---{' (read-only)' if p in READ_ONLY else ''}\n{numbered}")
    return "\n\n".join(out)


READ_ONLY = {
    "app/config.py",
    "app/database.py",
    "app/security.py",
    "run.py",
    "tests/conftest.py",
}


def ask(
    brain: Any,
    *,
    request: str,
    stack: str,
    problems: List[str],
    history: List[Dict[str, Any]],
    files: Dict[str, str],
    focus: List[str],
    extra: str = "",
) -> RepairPlan:
    hist = (
        "\n".join(
            f"- round {h.get('round')}: {h.get('root_cause', '')} -> changed {', '.join(h.get('files', [])) or 'nothing'}; result: {h.get('result', '')}"
            for h in history[-6:]
        )
        or "(none)"
    )
    prompt = REPAIR_PROMPT.format(
        request=request[:600],
        stack=stack,
        extra=extra,
        problems="\n".join(f"{i + 1}. {p}" for i, p in enumerate(problems))[:7000],
        history=hist,
        files=files_for_prompt(files, focus),
    )
    text = _ask(brain, prompt, 8000, lambda out: bool(_BLOCK.search(out) or "PACKAGES:" in out))
    plan = parse(text)
    plan.raw = text
    return plan


FULL_PROMPT = """Your previous edits could not be applied because the SEARCH text did not match the files exactly.
Return the COMPLETE corrected content of each file below instead, fixing these problems:
{problems}
Root cause you found: {cause}

{files}

Answer ONLY with blocks in this format (one per file you change):
FILE: <relative path>
<<<<<<< FULL
<entire corrected file>
>>>>>>> END"""


def ask_full(
    brain: Any, *, problems: List[str], cause: str, files: Dict[str, str]
) -> RepairPlan:
    """Fallback when targeted edits don't apply: whole corrected files (small set)."""
    listing = "\n\n".join(f"--- {p} ---\n{c}" for p, c in files.items())
    prompt = FULL_PROMPT.format(
        problems="\n".join(f"- {p}" for p in problems)[:4000],
        cause=cause or "(not given)",
        files=listing[:40000],
    )
    text = _ask(brain, prompt, 9000, lambda out: bool(_BLOCK.search(out)))
    plan = parse(text)
    plan.raw = text
    return plan


def _ask(brain: Any, prompt: str, max_tokens: int, validate: Any) -> str:
    """A reply with real edit blocks, from the first model that gives one."""
    try:
        return brain.write(prompt, max_tokens=max_tokens, strong=True, validate=validate, local=False)
    except TypeError:  # older/simple brains (tests)
        return brain.write(prompt, max_tokens=max_tokens, strong=True)
    except Exception as exc:  # no model gave usable edits this round
        return f"ROOT CAUSE: no model returned usable edits ({str(exc)[:120]})"
