# ruff: noqa: E501
"""Frontend, backend, database, API, test and docs agents: they write the files.

Every file gets the spec, the API contract, the design system, the fixed
scaffold and the files written before it, so names stay consistent. When a
model stops because of its output limit, the agent asks it to continue
exactly where it stopped, so a file is never left cut off.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict

from openjarvis.desktop.forge.stacks import RULES

ROLES = {
    "frontend": "You are a senior frontend engineer and UI designer. Build a stunning, professional, accessible, responsive interface with the given design system: real layout, typography scale, depth, hover/focus states, micro-interactions, smooth transitions, loading skeletons, empty and error states. No lorem ipsum: write real product copy. Every control works.\n" + """UI/UX CHECKLIST (the browser tests check these):
- HTML: <html lang="en">, <meta name="viewport" content="width=device-width, initial-scale=1">, a real <title>, semantic landmarks (header, nav, main, footer).
- Every input/select/textarea has a <label for=...> (or aria-label); every image has alt; icon-only buttons have aria-label.
- Every button gives visible feedback when clicked: it changes the page, opens/closes something, filters, toggles a class, or shows a toast/message. No dead buttons; type="button" unless it submits a form.
- Forms: client-side validation with clear inline error messages and a success message.
- Text contrast at least 4.5:1 against its background; body text 15-18px; nothing below 12px.
- Mobile first: works at 375px wide with no horizontal scrolling (max-width: 100%, flex-wrap, responsive grid, a mobile menu); breakpoints around 768px and 1200px.
- Visible :focus-visible styles, hover states, transitions of 150-300ms, and @media (prefers-reduced-motion: reduce).
- JavaScript: wait for DOMContentLoaded, check elements exist before using them, never throw on an empty list, keep state in localStorage where it helps.""",
    "backend": "You are a senior backend engineer. Write clean, secure, working FastAPI/Python code with validation, clear errors and logging (logging module).",
    "database": "You are a database engineer. Design correct SQLAlchemy 2 models, relationships, constraints and realistic seed data.",
    "api": "You are an API engineer. Implement the API contract exactly: paths, methods, auth, request/response shapes, status codes.",
    "tests": "You are a QA automation engineer. Write reliable tests that prove the features really work.",
    "docs": "You are a technical writer. Write a clear README: what it is, features, how to run (python run.py / open index.html), demo accounts, API overview, tests, and how to switch DATABASE_URL to PostgreSQL.",
}

FILE_PROMPT = """{role}

PROJECT SPEC (JSON):
{spec}

{rules}

FIXED FILES BY JARVIS (read-only):
{scaffold}

ALL PROJECT FILES (the ONLY files that will exist; reference only these paths in <link>, <script>, import and fetch; never invent other files):
{plan}

FILES ALREADY WRITTEN (stay consistent with their names, ids, exports, endpoints):
{done}
The HTML already written is the source of truth: CSS must style exactly the classes and ids it uses (including
nav lists, buttons and forms); JavaScript must only use ids/classes that exist in it (or that it creates itself).

Write the COMPLETE content of: {path}
Purpose: {purpose}
Output ONLY the file content. No markdown fences, no explanations before or after."""

_CONTINUE = """You were writing {path} and your output stopped because of a length limit. Here are the last lines you wrote:
{tail}
Continue EXACTLY from where it stopped (do not repeat those lines, no fences, no comments about continuing)."""


def strip_fences(text: str) -> str:
    text = (text or "").strip("\n")
    m = re.match(r"^\s*```[\w.+-]*\s*\n(.*?)\n?```\s*$", text, re.S)
    if m:
        text = m.group(1)
    elif text.lstrip().startswith("```"):
        text = re.sub(r"^\s*```[\w.+-]*\s*\n", "", text)  # opened but never closed
        text = re.sub(r"\n```\s*$", "", text)
    return text.rstrip() + "\n"


def _done_text(done: Dict[str, str], budget: int = 14000) -> str:
    parts = []
    used = 0
    # newest files matter most for consistency, but keep api.js / models / schemas whole
    keys = sorted(
        done,
        key=lambda p: (
            0 if p.endswith(("api.js", "models.py", "schemas.py", "main.py")) else 1,
            p,
        ),
    )
    for p in keys:
        c = done[p]
        piece = c if len(c) < 5000 else c[:5000] + "\n... (truncated)"
        if used + len(piece) > budget:
            parts.append(f"--- {p} --- (exists, {len(c)} chars)")
            continue
        used += len(piece)
        parts.append(f"--- {p} ---\n{piece}")
    return "\n\n".join(parts) or "(none yet)"


def _plan_text(spec: Dict[str, Any], scaffold: Dict[str, str]) -> str:
    """Every file of the project and what it provides (the cross-file contract)."""
    lines = []
    for f in spec.get("files") or []:
        extra = f" | provides: {f['provides']}" if f.get("provides") else ""
        lines.append(f"- {f['path']} ({f.get('agent', '')}): {f.get('purpose', '')}{extra}")
    for p in scaffold:
        lines.append(f"- {p} (written by Jarvis, read-only)")
    return "\n".join(lines)[:5000] or "(none)"


def write_file(
    brain: Any,
    spec: Dict[str, Any],
    scaffold: Dict[str, str],
    done: Dict[str, str],
    file: Dict[str, str],
    *,
    max_tokens: int = 8000,
) -> str:
    brief = {
        k: spec.get(k)
        for k in (
            "name",
            "objective",
            "features",
            "pages",
            "design",
            "database",
            "api",
            "auth",
            "workflows",
        )
    }
    scaf = (
        "\n\n".join(
            f"--- {p} ---\n{c}" for p, c in scaffold.items() if c and p.endswith(".py")
        )
        or "(none)"
    )
    prompt = FILE_PROMPT.format(
        role=ROLES.get(file.get("agent", ""), ROLES["backend"]),
        spec=json.dumps(brief, indent=1)[:7000],
        rules=RULES[spec["stack"]],
        scaffold=scaf[:6000],
        done=_done_text(done),
        path=file["path"],
        purpose=file.get("purpose", ""),
        plan=_plan_text(spec, scaffold),
    )
    check = lambda out: looks_like_file(file["path"], strip_fences(out))  # noqa: E731
    text = strip_fences(
        _write(brain, prompt, max_tokens=max_tokens, strong=True, validate=check)
    )
    for _ in range(3):  # finish files that were cut off by the output limit
        if getattr(brain, "last_finish", "") != "length":
            break
        tail = "\n".join(text.rstrip().splitlines()[-25:])
        more = _write(
            brain,
            _CONTINUE.format(path=file["path"], tail=tail),
            max_tokens=max_tokens,
            strong=True,
            validate=lambda out: len(out.strip()) > 3,
        )
        text = text.rstrip("\n") + "\n" + strip_fences(more)
    return text


_REFUSAL = re.compile(r"^\s*(?:ok\.?|okay\.?|i'?m sorry|i cannot|i can'?t|as an ai|sure[,!.]? here)", re.I)


def looks_like_file(path: str, text: str) -> bool:
    """Is this plausibly the content of ``path``? Rejects "OK", refusals, chatter."""
    body = (text or "").strip()
    if len(body) < 25 or (_REFUSAL.match(body) and len(body) < 400):
        return False
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    if ext == "py":
        return bool(re.search(r"^\s*(?:import|from|def|class|@|[A-Za-z_][\w.]*\s*=|if __name__)", body, re.M))
    if ext == "html":
        return "<" in body and ">" in body
    if ext == "css":
        return "{" in body and "}" in body
    if ext in {"js", "mjs", "ts", "jsx"}:
        return bool(re.search(r"[=({]", body))
    if ext == "json":
        return body[:1] in "{["
    return True


def _write(brain: Any, prompt: str, **kw: Any) -> str:
    """brain.write with validation and cloud-only, tolerating older brains."""
    try:
        return brain.write(prompt, local=False, **kw)
    except TypeError:  # a brain without validate/local (tests, older versions)
        out = brain.write(prompt, max_tokens=kw.get("max_tokens", 8000), strong=kw.get("strong", True))
        if kw.get("validate") is not None and not kw["validate"](out):
            raise ValueError(f"unusable model answer for this file: {out[:60]!r}")
        return out
