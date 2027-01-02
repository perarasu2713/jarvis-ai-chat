# ruff: noqa: E501
"""User accounts for the Jarvis web app.

* Accounts live in ``~/.openjarvis/accounts.db`` (SQLite).
* Passwords are hashed with scrypt (salted, never stored or logged in plain text).
* A signed-in browser holds a random session token in an HttpOnly cookie; only
  its SHA-256 hash is stored, so a copied database can't be used to sign in.
* Password reset: a random one-time token (hash stored), valid 30 minutes,
  sent by mail (Gmail app password, or Formspree; see ``send_reset_mail``).
  Resetting signs the user out everywhere.
* "Continue with Google": the browser gets a Google access token for *our*
  client id; the server checks with Google that the token was issued to our
  client id and that the email is verified, then signs that email in.

Settings (all optional) go in ``~/.openjarvis/auth.env``::

    GOOGLE_CLIENT_ID=1234-abc.apps.googleusercontent.com
    GMAIL_ADDRESS=you@gmail.com
    GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
    FORMSPREE_FORM_ID=xyzabcd
    JARVIS_PUBLIC_URL=http://localhost:8000
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import logging
import os
import re
import secrets
import smtplib
import sqlite3
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("openjarvis.server.accounts")

SESSION_COOKIE = "oj_session"
SESSION_DAYS_REMEMBER = 30
SESSION_HOURS_SHORT = 12
RESET_MINUTES = 30
MIN_PASSWORD = 8
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[A-Za-z]{2,}$")

# the signed-in user of the current request (set by the middleware)
current_user: contextvars.ContextVar[Optional["User"]] = contextvars.ContextVar(
    "oj_current_user", default=None
)


def home() -> Path:
    return Path(os.environ.get("OPENJARVIS_HOME") or (Path.home() / ".openjarvis"))


# ── settings ────────────────────────────────────────────────────────────


def settings() -> Dict[str, str]:
    """auth.env values; environment variables win (used by tests)."""
    out: Dict[str, str] = {}
    path = home() / "auth.env"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    for k in (
        "GOOGLE_CLIENT_ID", "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "FORMSPREE_FORM_ID", "JARVIS_PUBLIC_URL",
        "GMAIL_RELAY_URL", "GMAIL_RELAY_SECRET", "JARVIS_OWNER_EMAIL",
    ):
        if os.environ.get(k):
            out[k] = os.environ[k]
    return out


def mail_method(cfg: Optional[Dict[str, str]] = None) -> str:
    cfg = settings() if cfg is None else cfg
    # a Google Apps Script web app that sends from your Gmail over HTTPS:
    # works on cloud hosts that block email ports (Render's free plan)
    if cfg.get("GMAIL_RELAY_URL") and cfg.get("GMAIL_RELAY_SECRET"):
        return "gmail-relay"
    if cfg.get("GMAIL_ADDRESS") and cfg.get("GMAIL_APP_PASSWORD"):
        return "gmail"
    if cfg.get("FORMSPREE_FORM_ID"):
        return "formspree"
    return "none"


# ── passwords ───────────────────────────────────────────────────────────

_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${dk.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(dk) // 2
        )
        return hmac.compare_digest(got.hex(), dk)
    except Exception:
        return False


# a fixed hash so "no such user" takes as long as "wrong password"
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def password_problem(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters for your password."
    if len(password) > 200:
        return "That password is too long."
    if not (re.search(r"[A-Za-z]", password) and re.search(r"\d", password)):
        return "Use both letters and numbers in your password."
    return ""


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ── database ────────────────────────────────────────────────────────────


@dataclass
class User:
    id: int
    name: str
    email: str
    is_owner: bool
    has_password: bool
    google: bool
    created: float

    def public(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "is_owner": self.is_owner,
            "has_password": self.has_password,
            "google": self.google,
        }


_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT,
    google_sub TEXT,
    is_owner INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    last_login REAL,
    last_welcome TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created REAL NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS resets (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires REAL NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS user_data (
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated REAL NOT NULL,
    PRIMARY KEY (user_id, key)
);
CREATE TABLE IF NOT EXISTS file_owners (
    file_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL
);
"""


_PG_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id BIGSERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL UNIQUE,
        password_hash TEXT,
        google_sub TEXT,
        is_owner INTEGER NOT NULL DEFAULT 0,
        created DOUBLE PRECISION NOT NULL,
        last_login DOUBLE PRECISION,
        last_welcome TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id BIGINT NOT NULL,
        created DOUBLE PRECISION NOT NULL,
        expires DOUBLE PRECISION NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS resets (
        token_hash TEXT PRIMARY KEY,
        user_id BIGINT NOT NULL,
        expires DOUBLE PRECISION NOT NULL,
        used INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS user_data (
        user_id BIGINT NOT NULL,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        updated DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (user_id, key)
    )""",
    """CREATE TABLE IF NOT EXISTS file_owners (
        file_id TEXT PRIMARY KEY,
        user_id BIGINT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS blobs (
        key TEXT PRIMARY KEY,
        meta TEXT NOT NULL DEFAULT '',
        data BYTEA NOT NULL,
        size BIGINT NOT NULL DEFAULT 0,
        created DOUBLE PRECISION NOT NULL
    )""",
]


def cloud_accounts() -> Optional["Accounts"]:
    """The accounts database when it is Postgres (a cloud host), else None."""
    if not database_url():
        return None
    try:
        acc = get_accounts()
    except Exception as exc:
        logger.warning("database unavailable: %s", type(exc).__name__)
        return None
    return acc if acc.is_postgres else None


def keep_blob(key: str, data: bytes, meta: str = "") -> bool:
    """Keep a file in the database so it survives a restart. False when there
    is no database or the file is too large for it; never raises."""
    acc = cloud_accounts()
    limit = int(os.environ.get("JARVIS_DB_FILE_MB", "12") or 12) * 1024 * 1024
    if acc is None or len(data) > limit:
        return False
    later(_keep_blob_now, acc, key, data, meta)
    return True


def _keep_blob_now(acc: "Accounts", key: str, data: bytes, meta: str) -> None:
    acc.put_blob(key, data, meta)
    acc.trim_blobs(int(os.environ.get("JARVIS_DB_FILES_TOTAL_MB", "600") or 600) * 1024 * 1024)


# Copies for the database are sent one after the other in the background: the
# person's file or picture is already on this server and can be used meanwhile.
# (Python finishes this queue before the server stops.)
_background = ThreadPoolExecutor(max_workers=1, thread_name_prefix="db-copy")


def later(work, *args) -> "Future":  # noqa: ANN001
    def run() -> None:
        for attempt in (1, 2):
            try:
                work(*args)
                return
            except Exception as exc:
                logger.warning("database copy failed (try %d): %s", attempt, type(exc).__name__)
                time.sleep(1)

    return _background.submit(run)


def database_url() -> str:
    """Set DATABASE_URL (a Postgres address, e.g. from Neon) to keep accounts
    and pictures in a database instead of files; cloud hosts erase files."""
    return os.environ.get("DATABASE_URL", "").strip()


class _PgRow(dict):
    """Row readable both as row["name"] and row[0], like sqlite3.Row."""

    def __init__(self, cols, values) -> None:  # noqa: ANN001
        super().__init__(zip(cols, values))
        self._values = list(values)

    def __getitem__(self, k):  # noqa: ANN001
        if isinstance(k, int):
            return self._values[k]
        return super().__getitem__(k)


class _PgCursor:
    def __init__(self, cur) -> None:  # noqa: ANN001
        self._cur = cur
        self.lastrowid: Optional[int] = None

    def _wrap(self, row):  # noqa: ANN001
        if row is None:
            return None
        cols = [d.name for d in (self._cur.description or [])]
        return _PgRow(cols, row)

    def fetchone(self):  # noqa: ANN201
        return self._wrap(self._cur.fetchone())

    def fetchall(self):  # noqa: ANN201
        return [self._wrap(r) for r in self._cur.fetchall()]


class _PgConn:
    """Enough of the sqlite3 connection API for the queries in this file."""

    def __init__(self, pool) -> None:  # noqa: ANN001
        self._pool = pool
        self._conn = None

    def __enter__(self) -> "_PgConn":
        self._conn = self._pool.getconn()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        try:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._pool.putconn(self._conn)
            self._conn = None

    def execute(self, sql: str, params: Tuple = ()) -> _PgCursor:
        returning = False
        if sql.startswith("INSERT OR REPLACE INTO file_owners"):
            sql = ("INSERT INTO file_owners (file_id, user_id) VALUES (?,?) "
                   "ON CONFLICT (file_id) DO UPDATE SET user_id = excluded.user_id")
        if sql.startswith("INSERT INTO users "):
            sql += " RETURNING id"
            returning = True
        cur = self._conn.cursor()
        cur.execute(sql.replace("?", "%s"), params)
        out = _PgCursor(cur)
        if returning:
            out.lastrowid = cur.fetchone()[0]
        return out


_pools: Dict[str, Any] = {}


def _pg_pool(url: str):  # noqa: ANN202
    if url not in _pools:
        from psycopg_pool import ConnectionPool

        # no idle connections kept for long, so a free database (e.g. Neon)
        # can pause when nobody is using the site
        _pools[url] = ConnectionPool(
            url, min_size=0, max_size=4, max_idle=60, timeout=30, open=True,
            check=ConnectionPool.check_connection,  # replaces one the database closed
            kwargs={"prepare_threshold": None, "connect_timeout": 15},  # works with a pooled address too
        )
    return _pools[url]


class Accounts:
    def __init__(self, path: Optional[Path] = None, url: Optional[str] = None) -> None:
        self._lock = threading.Lock()
        self._sessions: Dict[str, Tuple[float, Optional["User"]]] = {}
        self._owners: Dict[str, int] = {}
        # the newest saved chats of the last few people (cloud: saves a trip to
        # the database for every question about earlier chats)
        self._recent: "OrderedDict[Tuple[int, str], Tuple[str, float]]" = OrderedDict()
        self.url = database_url() if (url is None and path is None) else (url or "")
        if self.url:
            self.path = None
            self._pool = _pg_pool(self.url)
            with self._db() as db:
                for stmt in _PG_SCHEMA:
                    db.execute(stmt)
            return
        self.path = Path(path) if path else home() / "accounts.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(_SCHEMA)

    @property
    def is_postgres(self) -> bool:
        return bool(self.url)

    def _db(self):  # noqa: ANN202
        if self.url:
            return _PgConn(self._pool)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    # pictures and other small files (database only)
    def put_blob(self, key: str, data: bytes, meta: str = "") -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO blobs (key, meta, data, size, created) VALUES (?,?,?,?,?) "
                "ON CONFLICT (key) DO UPDATE SET meta = excluded.meta, data = excluded.data, size = excluded.size",
                (key, meta, data, len(data), time.time()),
            )

    def delete_blob(self, key: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM blobs WHERE key = ?", (key,))

    def trim_blobs(self, max_bytes: int) -> int:
        """Keep the newest files up to this total size (a free database is
        small); returns how many older ones were removed."""
        with self._lock, self._db() as db:
            total = db.execute("SELECT COALESCE(SUM(size), 0) FROM blobs").fetchone()[0]
            if total <= max_bytes:
                return 0
            gone = 0
            for row in db.execute("SELECT key, size FROM blobs ORDER BY created").fetchall():
                if total <= max_bytes * 0.9:
                    break
                db.execute("DELETE FROM blobs WHERE key = ?", (row["key"],))
                total -= row["size"]
                gone += 1
            return gone

    def get_blob(self, key: str) -> Optional[Tuple[bytes, str]]:
        with self._db() as db:
            row = db.execute("SELECT data, meta FROM blobs WHERE key = ?", (key,)).fetchone()
        return (bytes(row["data"]), row["meta"]) if row else None

    @staticmethod
    def _user(row: sqlite3.Row) -> User:
        return User(
            id=row["id"],
            name=row["name"],
            email=row["email"],
            is_owner=bool(row["is_owner"]),
            has_password=bool(row["password_hash"]),
            google=bool(row["google_sub"]),
            created=row["created"],
        )

    # users
    def count(self) -> int:
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def by_email(self, email: str) -> Optional[sqlite3.Row]:
        with self._db() as db:
            return db.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()

    def by_id(self, user_id: int) -> Optional[User]:
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._user(row) if row else None

    def register(self, name: str, email: str, password: Optional[str], google_sub: str = "") -> User:
        name = " ".join(name.split())[:80]
        email = email.strip().lower()
        if not name:
            raise ValueError("Please enter your name.")
        if not EMAIL_RE.match(email):
            raise ValueError("Please enter a valid email address.")
        if password is not None:
            problem = password_problem(password)
            if problem:
                raise ValueError(problem)
        with self._lock, self._db() as db:
            if db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                raise ValueError("An account with this email already exists. Sign in instead.")
            owner_email = settings().get("JARVIS_OWNER_EMAIL", "").strip().lower()
            if owner_email:  # cloud: the owner is named, not "whoever signs up first"
                owner = email == owner_email
                if owner and not google_sub:  # a typed email proves nothing
                    raise ValueError("This is the owner's email. Use Continue with Google to sign in with it.")
            else:
                owner = db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
            cur = db.execute(
                "INSERT INTO users (name, email, password_hash, google_sub, is_owner, created) VALUES (?,?,?,?,?,?)",
                (name, email, hash_password(password) if password else None, google_sub or None, int(owner), time.time()),
            )
            row = db.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._user(row)

    def login(self, email: str, password: str) -> Optional[User]:
        row = self.by_email(email)
        if not row or not row["password_hash"]:
            check_password(password, _DUMMY_HASH)  # same timing either way
            return None
        if not check_password(password, row["password_hash"]):
            return None
        return self._user(row)

    def google_login(self, email: str, name: str, sub: str) -> User:
        row = self.by_email(email)
        if row:
            if row["google_sub"] and row["google_sub"] != sub:
                raise ValueError("This email is linked to a different Google account.")
            if not row["google_sub"]:
                with self._db() as db:
                    db.execute("UPDATE users SET google_sub = ? WHERE id = ?", (sub, row["id"]))
            return self.by_id(row["id"])  # type: ignore[return-value]
        return self.register(name or email.split("@")[0], email, None, google_sub=sub)

    def set_password(self, user_id: int, password: str) -> None:
        problem = password_problem(password)
        if problem:
            raise ValueError(problem)
        with self._db() as db:
            db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user_id))
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        self._sessions.clear()

    def welcome(self, user_id: int, today: str) -> bool:
        """True the first time this user is seen on ``today`` (their local date)."""
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", today or ""):
            today = time.strftime("%Y-%m-%d")
        with self._lock, self._db() as db:
            row = db.execute("SELECT last_welcome FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row or row["last_welcome"] == today:
                return False
            db.execute("UPDATE users SET last_welcome = ? WHERE id = ?", (today, user_id))
            return True

    # sessions
    def new_session(self, user_id: int, remember: bool) -> Tuple[str, int]:
        token = secrets.token_urlsafe(32)
        seconds = SESSION_DAYS_REMEMBER * 86400 if remember else SESSION_HOURS_SHORT * 3600
        now = time.time()
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE expires < ?", (now,))
            db.execute(
                "INSERT INTO sessions (token_hash, user_id, created, expires) VALUES (?,?,?,?)",
                (_sha(token), user_id, now, now + seconds),
            )
            db.execute("UPDATE users SET last_login = ? WHERE id = ?", (now, user_id))
        return token, seconds

    def session_user(self, token: str) -> Optional[User]:
        if not token:
            return None
        key = _sha(token)
        if self.url:  # a database over the internet: remember answers briefly
            hit = self._sessions.get(key)
            if hit and time.time() - hit[0] < 1800:
                return hit[1]
        with self._db() as db:
            row = db.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND s.expires > ?",
                (key, time.time()),
            ).fetchone()
        user = self._user(row) if row else None
        if self.url:
            if len(self._sessions) > 5000:
                self._sessions.clear()
            self._sessions[key] = (time.time(), user)
        return user

    def end_session(self, token: str) -> None:
        self._sessions.pop(_sha(token), None)
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (_sha(token),))

    # password reset
    def new_reset(self, user_id: int) -> str:
        """A long single-use token for a reset link."""
        return self._save_reset(user_id, secrets.token_urlsafe(32))

    def new_reset_code(self, user_id: int) -> str:
        """A 6-digit single-use code to type in (the router limits guesses)."""
        code = f"{secrets.randbelow(10**6):06d}"
        self._save_reset(user_id, f"code:{user_id}:{code}")
        return code

    def _save_reset(self, user_id: int, token: str) -> str:
        with self._db() as db:
            db.execute("DELETE FROM resets WHERE user_id = ? OR expires < ?", (user_id, time.time()))
            db.execute(
                "INSERT INTO resets (token_hash, user_id, expires) VALUES (?,?,?)",
                (_sha(token), user_id, time.time() + RESET_MINUTES * 60),
            )
        return token

    def reset_user(self, token: str) -> Optional[User]:
        if ":" in (token or ""):  # a code can't be tried through the link pages
            return None
        return self._reset_owner(token)

    def _reset_owner(self, token: str) -> Optional[User]:
        with self._db() as db:
            row = db.execute(
                "SELECT user_id FROM resets WHERE token_hash = ? AND used = 0 AND expires > ?",
                (_sha(token or ""), time.time()),
            ).fetchone()
        return self.by_id(row["user_id"]) if row else None

    def use_reset(self, token: str, password: str) -> User:
        user = self.reset_user(token)
        if not user:
            raise ValueError("This reset link has expired or was already used. Ask for a new one.")
        self.set_password(user.id, password)  # also signs out every session
        with self._db() as db:
            db.execute("UPDATE resets SET used = 1 WHERE token_hash = ?", (_sha(token),))
        return user

    def use_reset_code(self, email: str, code: str, password: str) -> User:
        row = self.by_email(email)
        token = f"code:{row['id'] if row else 0}:{re.sub(r'[^0-9]', '', code)}"
        user = self._reset_owner(token)
        if not row or not user:
            raise ValueError("That code isn't right, or it has expired. Use the code from the newest email.")
        self.set_password(user.id, password)  # also signs out every session
        with self._db() as db:
            db.execute("UPDATE resets SET used = 1 WHERE token_hash = ?", (_sha(token),))
        return user

    # per-user data (chats)
    def _remember(self, user_id: int, key: str, value: str, updated: float) -> None:
        if not self.url:
            return
        with self._lock:
            self._recent.pop((user_id, key), None)
            if len(value) <= 4_000_000:
                self._recent[(user_id, key)] = (value, updated)
            while len(self._recent) > 1 and (len(self._recent) > 12 or sum(len(v) for v, _ in self._recent.values()) > 16_000_000):
                self._recent.popitem(last=False)

    def get_data(self, user_id: int, key: str) -> Optional[Tuple[str, float]]:
        hit = self._recent.get((user_id, key))
        if hit:
            return hit
        with self._db() as db:
            row = db.execute("SELECT value, updated FROM user_data WHERE user_id = ? AND key = ?", (user_id, key)).fetchone()
        if row:
            self._remember(user_id, key, row["value"], row["updated"])
        return (row["value"], row["updated"]) if row else None

    def data_updated(self, user_id: int, key: str) -> float:
        """When it was last saved (0 = never), without reading all of it."""
        if (user_id, key) in self._recent:
            return self._recent[(user_id, key)][1]
        with self._db() as db:
            row = db.execute("SELECT updated FROM user_data WHERE user_id = ? AND key = ?", (user_id, key)).fetchone()
        return float(row["updated"]) if row else 0.0

    def put_data(self, user_id: int, key: str, value: str) -> float:
        now = time.time()
        with self._db() as db:
            db.execute(
                "INSERT INTO user_data (user_id, key, value, updated) VALUES (?,?,?,?) "
                "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, updated = excluded.updated",
                (user_id, key, value, now),
            )
        self._remember(user_id, key, value, now)
        return now

    # uploaded files
    def own_file(self, file_id: str, user_id: int) -> None:
        def save() -> None:
            with self._db() as db:
                db.execute("INSERT OR REPLACE INTO file_owners (file_id, user_id) VALUES (?,?)", (file_id, user_id))

        self._owners[file_id] = user_id  # known here at once
        if self.url:
            later(save)
        else:
            save()

    def file_owner(self, file_id: str) -> Optional[int]:
        if file_id in self._owners:  # a file never changes its owner
            return self._owners[file_id]
        with self._db() as db:
            row = db.execute("SELECT user_id FROM file_owners WHERE file_id = ?", (file_id,)).fetchone()
        if row:
            if len(self._owners) > 20000:
                self._owners.clear()
            self._owners[file_id] = row["user_id"]
        return row["user_id"] if row else None


_accounts: Optional[Accounts] = None
_accounts_lock = threading.Lock()


def get_accounts() -> Accounts:
    global _accounts
    with _accounts_lock:
        if _accounts is None:
            _accounts = Accounts()
        return _accounts


def set_accounts(acc: Optional[Accounts]) -> None:
    """Tests use a temporary database."""
    global _accounts
    _accounts = acc


def may_use_file(file_id: str) -> bool:
    """A signed-in user may use only files they uploaded (or files from before
    accounts existed). With accounts switched off, everything is allowed."""
    user = current_user.get()
    if user is None:
        return True
    owner = get_accounts().file_owner(file_id)
    return owner is None or owner == user.id


# ── a private token for tools on this computer (CLI, scripts) ────────────


def service_token() -> str:
    """Random token in ~/.openjarvis/service.token; tools on this computer can
    send ``Authorization: Bearer <token>`` instead of signing in."""
    path = home() / "service.token"
    try:
        token = path.read_text(encoding="utf-8").strip()
        if len(token) >= 32:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return token


# ── Google ──────────────────────────────────────────────────────────────

GOOGLE_TOKENINFO = "https://oauth2.googleapis.com/tokeninfo"
GOOGLE_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"


def verify_google(access_token: str, client_id: str) -> Dict[str, str]:
    """Ask Google who the token belongs to; refuse tokens made for another app."""
    import httpx

    base = os.environ.get("OPENJARVIS_GOOGLE_BASE", "")
    info_url = f"{base}/tokeninfo" if base else GOOGLE_TOKENINFO
    user_url = f"{base}/userinfo" if base else GOOGLE_USERINFO
    with httpx.Client(timeout=10) as client:
        r = client.get(info_url, params={"access_token": access_token})
        if r.status_code != 200:
            raise ValueError("Google sign-in didn't go through. Please try again.")
        info = r.json()
        if info.get("aud") != client_id and info.get("azp") != client_id:
            raise ValueError("This Google sign-in wasn't made for Jarvis.")
        if int(info.get("expires_in", "0") or 0) <= 0:
            raise ValueError("Google sign-in expired. Please try again.")
        u = client.get(user_url, headers={"Authorization": f"Bearer {access_token}"})
        if u.status_code != 200:
            raise ValueError("Couldn't read your Google profile. Please try again.")
        prof = u.json()
    email = (prof.get("email") or info.get("email") or "").lower()
    verified = str(prof.get("email_verified", info.get("email_verified", ""))).lower() == "true"
    if not email or not verified:
        raise ValueError("Your Google email isn't verified, so Jarvis can't use it to sign in.")
    return {"email": email, "name": prof.get("name") or prof.get("given_name") or "", "sub": prof.get("sub") or info.get("sub") or email}


# ── mail ────────────────────────────────────────────────────────────────


def _reset_text(name: str, link: str) -> str:
    return (
        f"Hi {name},\n\n"
        "We got a request to reset the password for your Jarvis account.\n"
        f"Open this link to choose a new password (it works once, for {RESET_MINUTES} minutes):\n\n"
        f"{link}\n\n"
        "If you didn't ask for this, you can ignore this email. Your password stays the same.\n\n"
        "Jarvis"
    )


def _reset_html(name: str, link: str) -> str:
    from html import escape

    return f"""<!doctype html><html><body style="margin:0;background:#f7f8fa;font-family:Segoe UI,Arial,sans-serif;color:#12151c">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:40px 16px">
<table role="presentation" width="480" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:14px;border:1px solid #e3e6ec">
<tr><td style="padding:32px 36px">
<div style="font-size:18px;font-weight:600;margin-bottom:24px">Jarvis</div>
<p style="font-size:15px;line-height:1.6;margin:0 0 12px">Hi {escape(name)},</p>
<p style="font-size:15px;line-height:1.6;margin:0 0 24px">We got a request to reset the password for your Jarvis account. Choose a new one below. The link works once, for {RESET_MINUTES} minutes.</p>
<a href="{escape(link)}" style="display:inline-block;background:#3b5bdb;color:#fff;text-decoration:none;font-weight:600;font-size:15px;padding:12px 22px;border-radius:10px">Reset password</a>
<p style="font-size:13px;line-height:1.6;color:#5b6272;margin:24px 0 0">If you didn't ask for this, ignore this email. Your password stays the same.</p>
</td></tr></table></td></tr></table></body></html>"""


def sends_codes(method: str) -> bool:
    """Mail sent by the Apps Script relay carries a code instead of a link:
    mail filters often take "reset your password" plus a link to a shared
    hosting address (onrender.com) for phishing."""
    return method == "gmail-relay"


def send_reset_code(to_email: str, name: str, code: str) -> None:
    from html import escape

    text = (
        f"Hi {name},\n\n"
        f"Your Jarvis code is {code}\n\n"
        "Type it on the page where you asked for it. "
        f"It works once, for {RESET_MINUTES} minutes.\n\n"
        "If you didn't ask for a code, you can ignore this email.\n\n"
        "Jarvis"
    )
    html = "<br>".join(escape(line) for line in text.split("\n")).replace(code, f"<b>{code}</b>")
    _relay(settings(), to_email, f"{code} is your Jarvis code", text, html)


def _relay(cfg: Dict[str, str], to_email: str, subject: str, text: str, html: str) -> None:
    import httpx

    r = httpx.post(
        cfg["GMAIL_RELAY_URL"],
        json={"secret": cfg["GMAIL_RELAY_SECRET"], "to": to_email, "subject": subject, "text": text, "html": html},
        timeout=30,
        follow_redirects=True,  # Apps Script answers through a redirect
    )
    if r.status_code >= 400 or r.text.strip() != "ok":
        raise RuntimeError(f"The Gmail relay didn't send the email (HTTP {r.status_code}: {r.text.strip()[:80]}).")


def send_reset_mail(to_email: str, name: str, link: str) -> str:
    """Send the reset link. Returns the method used ('gmail' / 'formspree').

    Gmail (free): sends from your Gmail with an app password, straight to the
    user's inbox. Formspree: the form's email gets the message; it reaches the
    user's own inbox only with Formspree's Auto Response (paid plans).
    """
    cfg = settings()
    method = mail_method(cfg)
    subject = "Reset your Jarvis password"
    if method == "gmail":
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"Jarvis <{cfg['GMAIL_ADDRESS']}>"
        msg["To"] = to_email
        msg.set_content(_reset_text(name, link))
        msg.add_alternative(_reset_html(name, link), subtype="html")
        host = os.environ.get("OPENJARVIS_SMTP_HOST", "smtp.gmail.com")
        port = int(os.environ.get("OPENJARVIS_SMTP_PORT", "465"))
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20) as s:
                s.login(cfg["GMAIL_ADDRESS"], cfg["GMAIL_APP_PASSWORD"].replace(" ", ""))
                s.send_message(msg)
        else:  # tests: a plain local SMTP server
            with smtplib.SMTP(host, port, timeout=20) as s:
                s.send_message(msg)
        return method
    if method == "gmail-relay":
        _relay(cfg, to_email, subject, _reset_text(name, link), _reset_html(name, link))
        return method
    if method == "formspree":
        import httpx

        form = cfg["FORMSPREE_FORM_ID"].rstrip("/").split("/")[-1]
        base = os.environ.get("OPENJARVIS_FORMSPREE_BASE", "https://formspree.io")
        r = httpx.post(
            f"{base}/f/{form}",
            json={
                "email": to_email,  # Formspree's Auto Response sends to this field
                "name": name,
                "_subject": subject,
                "message": _reset_text(name, link),
                "reset_link": link,
            },
            headers={"Accept": "application/json"},
            timeout=20,
        )
        if r.status_code >= 400:
            detail = ""
            try:
                detail = "; ".join(e.get("message", "") for e in r.json().get("errors", []))
            except Exception:
                pass
            raise RuntimeError(f"Formspree refused the message (HTTP {r.status_code}). {detail}".strip())
        return method
    raise RuntimeError("Password reset email isn't set up yet.")


# ── command line: reset a password without email ────────────────────────


def main(argv: Optional[list] = None) -> int:
    """``python -m openjarvis.server.accounts reset-password you@example.com``"""
    import argparse
    import getpass

    p = argparse.ArgumentParser(prog="python -m openjarvis.server.accounts")
    sub = p.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("reset-password", help="set a new password for an account")
    rp.add_argument("email")
    sub.add_parser("list", help="list accounts (names and emails only)")
    mo = sub.add_parser("make-owner", help="make this account the owner (full access from anywhere)")
    mo.add_argument("email")
    args = p.parse_args(argv)
    acc = get_accounts()
    if args.cmd == "list":
        with acc._db() as db:
            for r in db.execute("SELECT name, email, is_owner FROM users ORDER BY id"):
                print(f"{r['name']} <{r['email']}>{'  (owner)' if r['is_owner'] else ''}")
        return 0
    row = acc.by_email(args.email)
    if not row:
        print("No account with that email.")
        return 1
    if args.cmd == "make-owner":
        with acc._db() as db:
            db.execute("UPDATE users SET is_owner = CASE WHEN id = ? THEN 1 ELSE 0 END", (row["id"],))
        acc._sessions.clear()
        print(f"{row['email']} is now the owner. Other accounts can use chat, files, pictures and voice only.")
        return 0
    pw = getpass.getpass("New password: ")
    if pw != getpass.getpass("Repeat new password: "):
        print("The passwords don't match.")
        return 1
    try:
        acc.set_password(row["id"], pw)
    except ValueError as exc:
        print(exc)
        return 1
    print("Password changed. Sign in with the new password.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
