# ruff: noqa: E501
"""The project workspace: where Forge may write, run and install.

Rules enforced here (not left to the AI):
* files are written only inside the project folder; ``..``, absolute paths
  and unexpected file types are refused;
* a new project never reuses an existing folder;
* before every repair round the project is committed to git (or copied to
  ``.jarvis/backups`` when git is missing), so any change can be undone;
* packages go into the project's own ``.venv``; only allow-listed packages
  install without asking;
* secrets are generated into ``.env`` (git-ignored) and masked in logs;
* app servers are started only from the project's venv, on a free local port,
  and tracked so they can be stopped.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path
from typing import Deque, Dict, Iterable, List, Optional, Tuple

TEXT_TYPES = {
    ".html",
    ".css",
    ".js",
    ".mjs",
    ".json",
    ".md",
    ".py",
    ".txt",
    ".svg",
    ".toml",
    ".ini",
    ".cfg",
    ".yml",
    ".yaml",
    ".sql",
    ".env",
    ".example",
    ".gitignore",
    ".jsx",
    ".ts",
    ".tsx",
}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Installed into a project's own venv without asking (well-known, popular).
SAFE_PACKAGES = {
    "fastapi",
    "uvicorn",
    "uvicorn[standard]",
    "sqlalchemy",
    "pydantic",
    "pydantic-settings",
    "python-multipart",
    "pyjwt",
    "passlib",
    "bcrypt",
    "httpx",
    "pytest",
    "email-validator",
    "jinja2",
    "aiofiles",
    "python-dotenv",
    "requests",
    "flask",
    "flask-cors",
    "flask-sqlalchemy",
    "psycopg2-binary",
    "psycopg[binary]",
    "alembic",
    "itsdangerous",
    "starlette",
    "pytest-asyncio",
    "rich",
    "click",
    "pillow",
    "numpy",
    "pandas",
    "matplotlib",
}

_SECRET_RE = re.compile(
    r"(?i)\b([A-Z_]*(?:secret|token|password|passwd|api[_-]?key)[A-Z_]*)\s*[=:]\s*['\"]?([^\s'\",]{6,})"
)
_URL_PW = re.compile(r"(://[^:/\s@]+:)([^@\s]+)(@)")


def mask(text: str) -> str:
    """Hide secret values in anything that goes to logs or the HUD."""
    text = _SECRET_RE.sub(lambda m: f"{m.group(1)}=***", text or "")
    return _URL_PW.sub(r"\1***\3", text)


def slug(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9 _-]+", "", name or "").strip()
    return re.sub(r"\s+", " ", name)[:40] or "Jarvis Project"


class UnsafePath(ValueError):
    pass


class Workspace:
    """One generated project."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.meta = self.folder / ".jarvis"

    # ── creation ─────────────────────────────────────────────────────
    @classmethod
    def create(cls, root: Path, name: str) -> "Workspace":
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        base = slug(name)
        folder, n = root / base, 2
        while folder.exists():  # never reuse (or overwrite) an existing project
            folder, n = root / f"{base} {n}", n + 1
        folder.mkdir(parents=True)
        ws = cls(folder)
        ws.meta.mkdir(exist_ok=True)
        return ws

    # ── files ────────────────────────────────────────────────────────
    def path(self, rel: str) -> Path:
        rel = (rel or "").replace("\\", "/").strip().lstrip("/")
        if not rel or ".." in rel.split("/") or ":" in rel or rel.startswith(".jarvis"):
            raise UnsafePath(f"unsafe path {rel!r}")
        target = (self.folder / rel).resolve()
        if self.folder.resolve() not in target.parents:
            raise UnsafePath(f"outside the project: {rel!r}")
        name = target.name.lower()
        if target.suffix.lower() not in TEXT_TYPES and name not in {
            ".env",
            ".gitignore",
            "procfile",
            "dockerfile",
        }:
            raise UnsafePath(f"file type not allowed: {rel!r}")
        if ".venv" in target.relative_to(self.folder.resolve()).parts:
            raise UnsafePath("the project environment is not editable")
        return target

    def write(self, rel: str, content: str) -> Path:
        target = self.path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def read(self, rel: str) -> str:
        return self.path(rel).read_text(encoding="utf-8", errors="replace")

    def files(self, limit: int = 200) -> List[str]:
        out = []
        for p in sorted(self.folder.rglob("*")):
            parts = p.relative_to(self.folder).parts
            if p.is_file() and not (
                {
                    ".venv",
                    ".git",
                    ".jarvis",
                    "__pycache__",
                    "node_modules",
                    ".pytest_cache",
                }
                & set(parts)
            ):
                out.append("/".join(parts))
                if len(out) >= limit:
                    break
        return out

    def snapshot(
        self, paths: Optional[Iterable[str]] = None, max_chars: int = 60000
    ) -> Dict[str, str]:
        out: Dict[str, str] = {}
        total = 0
        for rel in paths or self.files():
            if rel == ".env" or rel.endswith((".svg",)):
                continue
            try:
                text = self.read(rel)
            except (OSError, UnsafePath):
                continue
            total += len(text)
            if total > max_chars:
                break
            out[rel] = text
        return out

    # ── metadata ─────────────────────────────────────────────────────
    def save_meta(self, name: str, data: object) -> None:
        self.meta.mkdir(exist_ok=True)
        (self.meta / name).write_text(
            json.dumps(data, indent=1, default=str), encoding="utf-8"
        )

    def load_meta(self, name: str, default: object = None) -> object:
        try:
            return json.loads((self.meta / name).read_text(encoding="utf-8"))
        except Exception:
            return default

    # ── secrets ──────────────────────────────────────────────────────
    def ensure_env(self, extra: Optional[Dict[str, str]] = None) -> None:
        """A .env with a random secret key (never committed), plus .env.example."""
        env = self.folder / ".env"
        values = {
            "SECRET_KEY": secrets.token_urlsafe(32),
            "DATABASE_URL": "sqlite:///./app.db",
        }
        values.update(extra or {})
        if not env.exists():
            env.write_text(
                "".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8"
            )
        example = "".join(
            f"{k}={'change-me' if 'SECRET' in k else v}\n" for k, v in values.items()
        )
        (self.folder / ".env.example").write_text(example, encoding="utf-8")
        gi = self.folder / ".gitignore"
        lines = set(gi.read_text().splitlines()) if gi.exists() else set()
        need = [
            ".env",
            ".venv/",
            "__pycache__/",
            "*.db",
            ".jarvis/",
            "node_modules/",
            ".pytest_cache/",
        ]
        gi.write_text("\n".join(sorted(lines | set(need))) + "\n", encoding="utf-8")

    # ── version control / backups ────────────────────────────────────
    def git(self, *args: str) -> Tuple[bool, str]:
        if not shutil.which("git"):
            return False, "git not installed"
        try:
            r = subprocess.run(
                ["git", *args],
                cwd=self.folder,
                capture_output=True,
                text=True,
                timeout=60,
                creationflags=NO_WINDOW,
            )  # noqa: S603, S607
            return r.returncode == 0, (r.stdout + r.stderr).strip()
        except Exception as exc:
            return False, str(exc)

    def checkpoint(self, message: str) -> str:
        """Save the current state (git commit, or a backup copy)."""
        if shutil.which("git"):
            if not (self.folder / ".git").exists():
                self.git("init", "-q")
                self.git("config", "user.email", "jarvis@localhost")
                self.git("config", "user.name", "Jarvis Forge")
            self.git("add", "-A")
            ok, out = self.git("commit", "-q", "-m", message)
            if ok:
                return "git"
            if "nothing to commit" in out:
                return "git"
        backups = self.meta / "backups"
        n = len(list(backups.glob("*"))) + 1 if backups.exists() else 1
        dest = backups / f"{n:03d}"
        for rel in self.files():
            src = self.folder / rel
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
        return "backup"


# ── project environment ──────────────────────────────────────────────


def venv_python(folder: Path) -> Path:
    return (
        folder / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )


def ensure_venv(folder: Path, log) -> Path:
    py = venv_python(folder)
    if py.exists():
        return py
    uv = shutil.which("uv")
    if uv:
        cmd = [
            uv,
            "venv",
            str(folder / ".venv"),
            "--python",
            f"{sys.version_info.major}.{sys.version_info.minor}",
            "-q",
        ]
    else:
        cmd = [sys.executable, "-m", "venv", str(folder / ".venv")]
    log(f"$ {' '.join(Path(c).name if i == 0 else c for i, c in enumerate(cmd))}")
    r = subprocess.run(
        cmd, capture_output=True, text=True, timeout=300, creationflags=NO_WINDOW
    )  # noqa: S603
    if r.returncode != 0 or not py.exists():
        raise RuntimeError(
            f"couldn't create the project environment: {(r.stderr or r.stdout)[-400:]}"
        )
    return py


def split_requirements(packages: Iterable[str]) -> Tuple[List[str], List[str]]:
    """(allow-listed, needs approval)."""
    safe, ask = [], []
    for raw in packages:
        pkg = raw.strip()
        if not pkg or pkg.startswith("#"):
            continue
        if not re.match(
            r"^[A-Za-z0-9_.\-\[\],]+(?:\s*[<>=!~]{1,2}\s*[A-Za-z0-9_.*]+)?$", pkg
        ):
            ask.append(pkg)  # odd syntax (URLs, options...) always asks
            continue
        name = re.split(r"[<>=!~ ]", pkg, maxsplit=1)[0].lower()
        (safe if name in SAFE_PACKAGES else ask).append(pkg)
    return safe, ask


def pip_install(
    folder: Path, packages: List[str], log, timeout: float = 900
) -> Tuple[bool, str]:
    if not packages:
        return True, ""
    py = ensure_venv(folder, log)
    uv = shutil.which("uv")
    cmd = (
        [uv, "pip", "install", "--python", str(py), *packages]
        if uv
        else [str(py), "-m", "pip", "install", "-q", *packages]
    )
    log(f"$ pip install {' '.join(packages)}")
    r = subprocess.run(
        cmd,
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=NO_WINDOW,
    )  # noqa: S603
    out = (r.stdout + r.stderr)[-1500:]
    return r.returncode == 0, out


def run_cmd(
    args: List[str],
    cwd: Path,
    timeout: float = 120,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[int, str]:
    e = dict(os.environ)
    e.update(env or {})
    e["PYTHONIOENCODING"] = "utf-8"
    try:
        r = subprocess.run(
            args,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=e,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
            encoding="utf-8",
            errors="replace",
        )  # noqa: S603
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        return 124, (out or "") + f"\n(timed out after {timeout:.0f} s)"


# ── servers ──────────────────────────────────────────────────────────


def free_port(start: int = 8100, end: int = 8999) -> int:
    for port in range(start, end):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                try:
                    s2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s2.bind(("127.0.0.1", port))
                    s2.close()
                    return port
                except OSError:
                    continue
    raise RuntimeError("no free local port")


def http_get(url: str, timeout: float = 5.0) -> Tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - local app
            return r.status, r.read(200_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(4000).decode("utf-8", "replace") if exc.fp else ""
    except Exception as exc:
        return 0, str(exc)


class Server:
    """A running app server with its log."""

    def __init__(
        self, name: str, proc: subprocess.Popen, port: int, folder: Path
    ) -> None:
        self.name, self.proc, self.port, self.folder = name, proc, port, folder
        self.log: Deque[str] = deque(maxlen=400)
        threading.Thread(target=self._pump, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def _pump(self) -> None:
        for line in iter(self.proc.stdout.readline, ""):
            self.log.append(mask(line.rstrip()))

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None

    def tail(self, n: int = 40) -> str:
        return "\n".join(list(self.log)[-n:])

    def stop(self) -> None:
        if self.alive:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except Exception:
                self.proc.kill()


class Servers:
    """All app servers Forge started (one per project)."""

    def __init__(self) -> None:
        self._by_folder: Dict[str, Server] = {}
        self._lock = threading.Lock()

    def start(
        self,
        folder: Path,
        args: List[str],
        port: int,
        health: str = "/",
        wait: float = 40.0,
        env: Optional[Dict[str, str]] = None,
    ) -> Server:
        self.stop(folder)
        e = dict(os.environ)
        e.update(env or {})
        e.update(
            {"PORT": str(port), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        )
        proc = subprocess.Popen(  # noqa: S603 - the project's own venv, approved by the user
            args,
            cwd=folder,
            env=e,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=NO_WINDOW,
        )
        server = Server(folder.name, proc, port, folder)
        with self._lock:
            self._by_folder[str(folder)] = server
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if not server.alive:
                break
            code, _ = http_get(f"http://127.0.0.1:{port}{health}", timeout=2)
            if 200 <= code < 500:
                return server
            time.sleep(0.6)
        return server  # caller checks .alive / health and reports the log

    def get(self, folder: Path) -> Optional[Server]:
        s = self._by_folder.get(str(folder))
        return s if s and s.alive else None

    def stop(self, folder: Path) -> bool:
        with self._lock:
            s = self._by_folder.pop(str(folder), None)
        if s:
            s.stop()
            return True
        return False

    def stop_all(self) -> None:
        for key in list(self._by_folder):
            self.stop(Path(key))
