# ruff: noqa: E501
"""Supported stacks and their fixed scaffolds.

The scaffold files (configuration, database session, password hashing, tokens,
test fixtures, run script, CI) are written by Jarvis itself, not by the AI, so
the part every project depends on is always correct and secure. The AI agents
write the project-specific code on top of it, against a written API contract.

Stacks:
* ``static``    modern HTML/CSS/JS (ES modules, CDN libraries allowed). Runs by
  opening index.html; no install.
* ``fullstack`` FastAPI + SQLAlchemy (SQLite by default, PostgreSQL through
  DATABASE_URL) + a no-build JS frontend served by the same server. JWT login,
  PBKDF2 password hashing, pytest API tests, Playwright browser tests.
* ``python``    a Python 3.11 program (standard library unless packages are needed).

React, Vite or Next.js need Node.js and an npm build on the laptop. With
``npm`` available they could be added as another stack here; the no-build
frontend is the default because it builds and tests reliably with free models.
"""

from __future__ import annotations

from typing import Dict, List

STACKS = {
    "static": "Static website: HTML5, modern CSS (custom properties, grid, flex, animations), vanilla JavaScript ES modules; CDN libraries only if needed (three.js, chart.js, gsap).",
    "fullstack": "Full-stack: Python FastAPI + SQLAlchemy 2 ORM (SQLite by default, PostgreSQL via DATABASE_URL) + JWT auth; frontend = HTML/CSS/vanilla JS ES modules served by FastAPI from /static (no build step), calling the REST API with fetch; pytest API tests; Playwright browser tests.",
    "python": "Python 3.11 application (standard library preferred), entry main.py, pytest tests.",
}

BASE_PACKAGES = {
    "fullstack": [
        "fastapi",
        "uvicorn",
        "sqlalchemy",
        "pyjwt",
        "python-dotenv",
        "email-validator",
        "httpx",
        "pytest",
    ],
    "python": ["pytest"],
    "static": [],
}

# Files the AI agents must not change (Jarvis owns them).
PROTECTED = {
    "app/config.py",
    "app/database.py",
    "app/security.py",
    "run.py",
    "tests/conftest.py",
    ".env",
    ".github/workflows/ci.yml",
}


def scaffold(stack: str, *, project: str, database_url: str = "") -> Dict[str, str]:
    if stack == "fullstack":
        return _fullstack(project)
    if stack == "python":
        return {".github/workflows/ci.yml": _ci_python()}
    return {}


def _fullstack(project: str) -> Dict[str, str]:
    return {
        "app/__init__.py": "",
        "app/routers/__init__.py": "",
        "app/config.py": '''"""Settings from the environment / .env (written by Jarvis)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./app.db")
if DATABASE_URL.startswith("sqlite:///./"):
    DATABASE_URL = "sqlite:///" + str(BASE_DIR / DATABASE_URL[len("sqlite:///./"):])
TOKEN_DAYS = int(os.getenv("TOKEN_DAYS", "7"))
STATIC_DIR = BASE_DIR / "static"
''',
        "app/database.py": '''"""Database engine and sessions (written by Jarvis)."""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import DATABASE_URL

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
''',
        "app/security.py": '''"""Passwords and login tokens (written by Jarvis).

hash_password / verify_password: PBKDF2-SHA256 with a random salt.
create_token / current_user / admin_user: JWT (HS256) in "Authorization: Bearer <token>".
"""
import base64
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import SECRET_KEY, TOKEN_DAYS
from app.database import get_db

_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return base64.b64encode(salt + digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        raw = base64.b64decode(stored.encode())
    except Exception:
        return False
    salt, digest = raw[:16], raw[16:]
    check = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return hmac.compare_digest(check, digest)


def create_token(user_id: int) -> str:
    payload = {"sub": str(user_id), "exp": datetime.now(timezone.utc) + timedelta(days=TOKEN_DAYS)}
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")


def current_user(creds: HTTPAuthorizationCredentials = Depends(_bearer), db: Session = Depends(get_db)):
    from app.models import User  # the project's User model

    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    try:
        data = jwt.decode(creds.credentials, SECRET_KEY, algorithms=["HS256"])
        user = db.get(User, int(data["sub"]))
    except Exception:
        user = None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired login")
    return user


def admin_user(user=Depends(current_user)):
    if not getattr(user, "is_admin", False):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only")
    return user
''',
        "run.py": f'''"""Start {project} (written by Jarvis): python run.py"""
import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.getenv("PORT", "8000")))
''',
        "tests/__init__.py": "",
        "tests/conftest.py": '''"""Test fixtures (written by Jarvis): a fresh database for every test run."""
import os
import tempfile

_db = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["DATABASE_URL"] = "sqlite:///" + _db.replace("\\\\", "/")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c
''',
        ".github/workflows/ci.yml": _ci_python(),
    }


def _ci_python() -> str:
    return """name: CI
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: pip install -r requirements.txt
      - run: python -m pytest -q --ignore=tests/e2e_test.py
"""


def requirements(stack: str, extra: List[str]) -> str:
    pkgs: List[str] = []
    for p in BASE_PACKAGES.get(stack, []) + list(extra or []):
        if p and p.lower() not in {x.lower() for x in pkgs}:
            pkgs.append(p)
    return "\n".join(pkgs) + ("\n" if pkgs else "")


RULES = {
    "fullstack": """Fixed files already written by Jarvis (import from them, never rewrite them):
- app/config.py: SECRET_KEY, DATABASE_URL, STATIC_DIR (Path to ./static), TOKEN_DAYS.
- app/database.py: engine, SessionLocal, Base (SQLAlchemy 2 DeclarativeBase), get_db() dependency.
- app/security.py: hash_password(pw)->str, verify_password(pw, stored)->bool, create_token(user_id)->str,
  current_user (FastAPI dependency -> User, 401 if not logged in), admin_user (403 if not admin).
  current_user imports `User` from app.models, so app/models.py MUST define class User with: id (int pk), email (unique str), name (str), password_hash (str), is_admin (bool, default False).
- run.py starts uvicorn "app.main:app" on $PORT. tests/conftest.py gives a `client` fixture (TestClient, fresh SQLite DB).
Rules for your files:
- SQLAlchemy 2 style: `from sqlalchemy.orm import Mapped, mapped_column, relationship`; models subclass app.database.Base.
- Pydantic v2 schemas (`model_config = ConfigDict(from_attributes=True)`), use `str` for email fields.
- app/main.py MUST: create `app = FastAPI(title=...)`; call `Base.metadata.create_all(bind=engine)` (import app.models first); include every router with prefix "/api/..."; define `GET /api/health` -> {"status": "ok"}; seed demo data on startup (lifespan) via app/seed.py if the database is empty, including an admin user admin@demo.local / Admin@123 and a normal user user@demo.local / User@123; mount the frontend LAST: `app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")`.
- All API routes under /api. Return JSON. Validate input with Pydantic. Use HTTPException with clear messages. No print-debugging.
- Frontend lives in static/: index.html (plus other pages if needed), static/css/*.css, static/js/*.js as ES modules (<script type="module">). static/js/api.js wraps fetch: base "/api", adds "Authorization: Bearer <token>" from localStorage, throws on !ok with the server's detail message. Every button and form must work against the real API, show loading and error states, and keep the user logged in (token in localStorage).
- Payments, if any, are SANDBOX/demo only: no real gateway, clearly labelled "Demo payment".
- tests/test_api.py: pytest tests using the `client` fixture for health, register, login, the main CRUD endpoints and permission checks (401/403).
- tests/e2e_test.py: Playwright sync API browser test (from playwright.sync_api import sync_playwright), reading BASE_URL from the environment; test the main workflow end to end (e.g. register or log in, use the main feature, see the result). Use generous timeouts and stable selectors (ids or data-testid).""",
    "static": """Rules: index.html is the entry. Separate css/ and js/ files. ES modules or plain scripts. No build step. Every interactive element must work. Data that would come from a server is kept in a JS module (clearly marked demo data) and persisted with localStorage when the user changes it.""",
    "python": """Rules: entry main.py; must run with `python main.py` and finish by itself (no input() when stdin is not a terminal: use sample values). Put logic in importable modules; tests/test_main.py with pytest tests of the logic.""",
}
