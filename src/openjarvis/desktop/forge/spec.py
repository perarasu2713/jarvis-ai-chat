# ruff: noqa: E501
"""Requirement, planning, architecture and UI/UX design agents.

One model call turns a spoken request into a full specification:
objective, users, features, stack, database tables, API contract, auth,
design system, file plan, browser workflows. ``normalise`` then checks it and
fills gaps, so later stages can rely on its shape.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from openjarvis.desktop.forge.stacks import PROTECTED, RULES, STACKS

_FULLSTACK_HINT = re.compile(
    r"\b(full[- ]?stack|backend|back end|database|postgres\w*|mysql|mongo\w*|sqlite|login|log in|sign ?up|register|auth\w*|accounts?|"
    r"users?|admin|orders?|api|real (?:shop|store|website|app)|e-?commerce|shop|store|booking|crud|dashboard with data|"
    r"management system|chat app|real-?time)\b",
    re.I,
)
_PYTHON_HINT = re.compile(
    r"\b(python (?:script|program|project|app|cli)|command[- ]line|cli tool|automation script|terminal app)\b",
    re.I,
)

SPEC_PROMPT = """You are the requirement analyst, product planner, software architect and UI/UX designer of JARVIS Forge.
Turn the user's request into a complete, buildable specification for a small but genuinely working product.

Stack (already chosen, follow it): {stack} — {stack_desc}
{rules}

Design: invent a distinctive design system that fits THIS product (do not reuse a generic template):
e.g. e-commerce = premium shopping, SaaS = clean enterprise, portfolio = bold personal brand, healthcare = calm clinical,
finance = data-dense analytics, AI = futuristic. Honour the user's style words (neon, glassmorphism, 3D, dark, minimal...).
Accessibility and responsiveness are required (contrast, focus states, mobile-first).

Reply with JSON only, exactly these keys:
{{"name": "<2-4 word product name>",
 "objective": "<one sentence>",
 "users": ["..."],
 "features": ["<feature that will really work>", "..."],
 "pages": ["<page or view>", "..."],
 "design": {{"style": "<style words>", "palette": {{"bg": "#..", "surface": "#..", "primary": "#..", "accent": "#..", "text": "#..", "muted": "#.."}},
            "fonts": {{"heading": "<Google font>", "body": "<Google font>"}}, "radius": "<px>", "effects": ["..."], "motion": "<animation approach>"}},
 "database": {{"tables": [{{"name": "...", "fields": ["name:type", "..."], "relations": ["..."]}}]}},
 "api": [{{"method": "GET|POST|PUT|PATCH|DELETE", "path": "/api/...", "auth": "none|user|admin", "body": "<fields or ->", "returns": "<shape>"}}],
 "auth": "<how login works, or 'none'>",
 "files": [{{"path": "<relative path>", "agent": "frontend|backend|database|api|tests|docs", "purpose": "<what exactly goes in it>",
            "provides": "<the names other files rely on: element ids, CSS classes, JS functions/exports, Python functions, endpoints>"}}],
 "packages": ["<extra pip package only if really needed>"],
 "workflows": ["<an end-to-end user workflow the tests must prove, e.g. 'register, log in, add a product to the cart, place a demo order'>"],
 "questions": ["<only if something critical is impossible to guess; usually empty>"]}}

File plan rules: {file_rules}
Do NOT list these files (Jarvis writes them): {protected}.
Keep it buildable: at most {max_files} files, each under ~350 lines. A small site needs few files: fewer files
that agree beat many files that don't. Split only a genuinely big product (one router per area, one JS file per page).
Interactivity: every feature must be something a user can click, type into or see change (filters, toggles, modals,
validation messages, toasts, saved state), not static text."""

FILE_RULES = {
    "fullstack": "app/models.py, app/schemas.py, app/routers/<area>.py (one per area: auth, products, cart...), app/seed.py, app/main.py, static/index.html (+ other .html pages if needed), static/css/styles.css, static/js/api.js, static/js/<views>.js, tests/test_api.py, tests/e2e_test.py, README.md. Order files so models/schemas come before routers, routers before main.py, api.js before other js.",
    "static": "index.html, css/style.css, js/app.js, README.md. Keep a small site to these 4 files (one coherent stylesheet and one script); add js/data.js only for a long content list. Put the real content (sections, text, project cards, the contact form) in index.html; JavaScript adds behaviour, it does not build the whole page.",
    "python": "main.py, <module>.py files, tests/test_main.py, README.md.",
}


def choose_stack(request: str) -> str:
    if _PYTHON_HINT.search(request):
        return "python"
    if _FULLSTACK_HINT.search(request):
        return "fullstack"
    return "static"


def wants_postgres(request: str) -> bool:
    return bool(re.search(r"\bpostgre\w*|\bpsql\b", request, re.I))


def prompt_for(request: str, stack: str, max_files: int = 16) -> str:
    return SPEC_PROMPT.format(
        stack=stack,
        stack_desc=STACKS[stack],
        rules=RULES[stack],
        file_rules=FILE_RULES[stack],
        protected=", ".join(sorted(PROTECTED)),
        max_files=max_files,
    )


def parse_json(raw: str) -> Dict[str, Any]:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    try:
        return json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


_REQUIRED = {
    "fullstack": [
        ("app/models.py", "database", "SQLAlchemy models incl. User"),
        ("app/schemas.py", "api", "Pydantic schemas"),
        ("app/seed.py", "database", "demo data + admin/user accounts"),
        ("app/main.py", "backend", "FastAPI app, routers, health, static mount"),
        ("static/index.html", "frontend", "main page"),
        ("static/css/styles.css", "frontend", "design system styles"),
        ("static/js/api.js", "frontend", "fetch wrapper with auth"),
        ("static/js/app.js", "frontend", "UI logic"),
        ("tests/test_api.py", "tests", "API tests"),
        ("README.md", "docs", "how to run, demo accounts, features"),
    ],
    "static": [
        ("index.html", "frontend", "page"),
        ("css/style.css", "frontend", "styles"),
        ("js/app.js", "frontend", "logic"),
        ("README.md", "docs", "readme"),
    ],
    "python": [
        ("main.py", "backend", "entry"),
        ("tests/test_main.py", "tests", "tests"),
        ("README.md", "docs", "readme"),
    ],
}

_ORDER = {"database": 0, "api": 1, "backend": 2, "frontend": 3, "tests": 4, "docs": 5}


def normalise(spec: Dict[str, Any], stack: str, max_files: int = 16) -> Dict[str, Any]:
    """Check the model's spec and fill anything missing."""
    out: Dict[str, Any] = dict(spec or {})
    out["stack"] = stack
    out["name"] = str(out.get("name") or "Jarvis Project")[:40]
    for key in ("features", "pages", "users", "workflows", "packages", "questions"):
        val = out.get(key) or []
        out[key] = (
            [str(v) for v in val if str(v).strip()]
            if isinstance(val, list)
            else [str(val)]
        )
    out["api"] = [
        a for a in out.get("api") or [] if isinstance(a, dict) and a.get("path")
    ]
    design = out.get("design") if isinstance(out.get("design"), dict) else {}
    design.setdefault(
        "palette",
        {
            "bg": "#070b14",
            "surface": "#0f1726",
            "primary": "#38bdf8",
            "accent": "#a78bfa",
            "text": "#e6f1ff",
            "muted": "#8aa0b8",
        },
    )
    design.setdefault("fonts", {"heading": "Space Grotesk", "body": "Inter"})
    out["design"] = design
    files: List[Dict[str, str]] = []
    seen = set()
    for f in out.get("files") or []:
        if not isinstance(f, dict) or not f.get("path"):
            continue
        path = str(f["path"]).replace("\\", "/").lstrip("./").strip()
        if (
            stack == "fullstack"
            and not path.startswith(("app/", "static/", "tests/"))
            and path != "README.md"
        ):
            if path.endswith((".html", ".css", ".js")):
                path = "static/" + path  # frontend belongs in static/
        if path in seen or path in PROTECTED or path.endswith("__init__.py"):
            continue
        seen.add(path)
        files.append(
            {
                "path": path,
                "agent": str(f.get("agent") or _guess_agent(path)),
                "purpose": str(f.get("purpose") or "")[:300],
                "provides": str(f.get("provides") or "")[:300],
            }
        )
    for path, agent, purpose in _REQUIRED[stack]:
        if path not in seen:
            files.append({"path": path, "agent": agent, "purpose": purpose})
            seen.add(path)
    if stack == "fullstack" and "tests/e2e_test.py" not in seen:
        files.append(
            {
                "path": "tests/e2e_test.py",
                "agent": "tests",
                "purpose": "Playwright workflow test",
            }
        )

    # main.py after routers; api.js before other js; tests and docs last
    def key(f: Dict[str, str]) -> tuple:
        p = f["path"]
        rank = _ORDER.get(f["agent"], 3)
        if p == "app/main.py":
            rank = 2.5
        if p.endswith("api.js"):
            rank = 2.9
        if p.endswith(".html"):
            rank = 2.95  # the page first: CSS and JS are then written to match it
        elif p.endswith(".css"):
            rank = 3.1
        return (rank, p)

    files = sorted(files, key=key)
    if stack == "static":
        # A small site stays coherent: page, stylesheet, one or two scripts, README.
        keep = [f for f in files if f["path"] in {"index.html", "css/style.css", "js/app.js", "README.md"}]
        extra = [f for f in files if f not in keep and not f["path"].endswith(".md")]
        files = sorted(keep + extra[: max(0, 6 - len(keep))], key=key)
    out["files"] = files[: max_files + 2]
    out["entry"] = {"fullstack": "run.py", "static": "index.html", "python": "main.py"}[
        stack
    ]
    return out


def _guess_agent(path: str) -> str:
    if path.startswith("tests/"):
        return "tests"
    if path.endswith(".md"):
        return "docs"
    if path.endswith(("models.py", "seed.py")):
        return "database"
    if "routers/" in path or path.endswith("schemas.py"):
        return "api"
    if path.endswith(".py"):
        return "backend"
    return "frontend"


def summary(spec: Dict[str, Any]) -> str:
    """One spoken sentence about the plan."""
    feats = spec.get("features") or []
    stack = {
        "fullstack": "a FastAPI backend with a database and a live frontend",
        "static": "a fast static site",
        "python": "a Python app",
    }[spec["stack"]]
    lead = ", ".join(feats[:4])
    return (
        f"{spec['name']}: {stack}"
        + (f", with {lead}" if lead else "")
        + f". {len(spec['files'])} files."
    )
