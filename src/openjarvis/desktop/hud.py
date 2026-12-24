# ruff: noqa: E501
"""The Jarvis HUD: a 3D control center for the voice assistant.

A tiny local web server (127.0.0.1 only) serves the HUD page and its bundled
3D library, pushes live events (listening, thinking, speaking, captions, mic
level) with Server-Sent Events, reports system status, and accepts typed
commands and button presses. Everything it receives goes through the same
DesktopAssistant pipeline (catalog actions, policy, confirmations) as voice.

The page opens as a frameless Chrome/Edge "app" window, so it looks like a
desktop app and needs no extra Python packages.

Security: POST requests must carry the ``X-Jarvis`` header and come from the
HUD's own origin. Browsers can't add custom headers to cross-site requests
without a CORS pre-flight (which this server never approves), so other
websites open in your browser cannot send commands to Jarvis.
"""

from __future__ import annotations

import json
import mimetypes
import os
import queue
import shutil
import subprocess
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

_HERE = Path(__file__).parent
_PAGE = _HERE / "hud_ar.html"  # full-screen 3D hologram / AR interface (default)
_HOLO = _HERE / "hud_holo.html"  # the Stage 8 control center, served at /holo
_CLASSIC = _HERE / "hud_page.html"  # the earlier HUD, still served at /classic
_BUILDER = _HERE / "hud_builder.html"  # Project Builder (Jarvis Forge) dashboard
_ASSETS = (_HERE / "hud_assets").resolve()
_MAX_BODY = 4096


class Hud:
    def __init__(
        self,
        on_stop: Optional[Callable[[], None]] = None,
        on_command: Optional[Callable[[str], Dict[str, Any]]] = None,
        status: Optional[Callable[[], Dict[str, Any]]] = None,
        live: Optional[Any] = None,
    ) -> None:
        self.live = live  # LiveData: GPU, weather, network (optional)
        self.on_stop = on_stop
        self.on_command = on_command
        self.status = status
        self._clients: List[queue.Queue] = []
        self._lock = threading.Lock()
        self._server: Optional[ThreadingHTTPServer] = None
        self._last_level = 0.0
        self.recent: Deque[Dict[str, str]] = deque(maxlen=8)
        # The mic button: when False the assistant stops listening entirely.
        self.listening = True
        self.port = 0
        # Jarvis Forge JobManager (set by the assistant when the builder is used)
        self.builder: Optional[Any] = None

    # ── events ────────────────────────────────────────────────────────────
    def emit(self, state: str = "", *, you: str = "", jarvis: str = "") -> None:
        event: Dict[str, Any] = {"state": state}
        if you:
            event["you"] = you[:400]
        if jarvis:
            event["jarvis"] = jarvis[:600]
            if state in {"done", "error", "speaking", "stopped"}:
                self.recent.appendleft(
                    {
                        "time": time.strftime("%H:%M"),
                        "text": jarvis[:140],
                        "kind": state,
                    }
                )
        self._broadcast(event)

    def level(self, value: float) -> None:
        now = time.monotonic()
        if now - self._last_level < 0.06:  # ~15 updates a second is plenty
            return
        self._last_level = now
        self._broadcast({"type": "level", "value": round(float(value), 3)})

    def _broadcast(self, event: dict) -> None:
        data = json.dumps(event)
        with self._lock:
            for q in list(self._clients):
                try:
                    q.put_nowait(data)
                except queue.Full:
                    pass

    def status_payload(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {}
        if self.status is not None:
            try:
                data.update(self.status())
            except Exception:
                pass
        if self.live is not None:
            try:
                data.update(self.live.snapshot())
            except Exception:
                pass
        data["recent"] = list(self.recent)
        job = getattr(self.builder, "current", None)
        if job is not None:
            try:
                st = job.state(0)
                data["build"] = {
                    k: st[k] for k in ("status", "stage", "progress", "url", "question")
                }
                data["build"]["name"] = (job.spec or {}).get("name", "")
                data["build"]["errors"] = len(st["errors"])
            except Exception:
                pass
        data["listening"] = self.listening
        return data

    def builder_state(self) -> Dict[str, Any]:
        jobs = self.builder
        if jobs is None:
            return {"job": None, "history": [], "busy": False, "ready": False}
        job = jobs.current
        return {
            "job": job.state() if job is not None else None,
            "history": list(reversed(jobs.history()))[:20],
            "busy": jobs.busy,
            "ready": True,
        }

    # ── server ────────────────────────────────────────────────────────────
    def start(self, port: int = 8765) -> int:
        hud = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep the terminal clean
                pass

            def _send(
                self, code: int, body: bytes = b"", ctype: str = "application/json"
            ) -> None:
                self.send_response(code)
                if body:
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path in {"/", "/index.html"}:
                    self._send(200, _PAGE.read_bytes(), "text/html; charset=utf-8")
                    return
                if path == "/holo":
                    self._send(200, _HOLO.read_bytes(), "text/html; charset=utf-8")
                    return
                if path == "/classic":
                    self._send(200, _CLASSIC.read_bytes(), "text/html; charset=utf-8")
                    return
                if path.startswith("/assets/"):
                    target = (_ASSETS / path[len("/assets/") :]).resolve()
                    if _ASSETS not in target.parents or not target.is_file():
                        self._send(404)
                        return
                    ctype = (
                        "application/javascript"
                        if target.suffix == ".js"
                        else (
                            mimetypes.guess_type(target.name)[0]
                            or "application/octet-stream"
                        )
                    )
                    self._send(200, target.read_bytes(), ctype)
                    return
                if path == "/builder":
                    self._send(200, _BUILDER.read_bytes(), "text/html; charset=utf-8")
                    return
                if path == "/builder/state":
                    self._send(
                        200, json.dumps(hud.builder_state(), default=str).encode()
                    )
                    return
                if path == "/builder/screen":
                    self._screen()
                    return
                if path == "/status":
                    self._send(200, json.dumps(hud.status_payload()).encode())
                    return
                if path == "/events":
                    self._events()
                    return
                self._send(204 if path == "/favicon.ico" else 404)

            def _events(self) -> None:
                q: queue.Queue = queue.Queue(maxsize=200)
                with hud._lock:
                    hud._clients.append(q)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    self.wfile.write(b'data: {"state": "idle"}\n\n')
                    self.wfile.flush()
                    while True:
                        try:
                            data = q.get(timeout=15)
                            self.wfile.write(f"data: {data}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")  # keep-alive
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with hud._lock:
                        if q in hud._clients:
                            hud._clients.remove(q)

            def _screen(self) -> None:
                import re as _re
                from urllib.parse import parse_qs, urlparse

                name = (parse_qs(urlparse(self.path).query).get("name") or [""])[0]
                job = getattr(hud.builder, "current", None)
                if (
                    not _re.match(r"^[\w.-]+\.png$", name)
                    or job is None
                    or not job.folder
                ):
                    self._send(404)
                    return
                shots = (Path(job.folder) / ".jarvis" / "screens").resolve()
                target = (shots / name).resolve()
                if shots not in target.parents or not target.is_file():
                    self._send(404)
                    return
                self._send(200, target.read_bytes(), "image/png")

            def _trusted(self) -> bool:
                origin = self.headers.get("Origin", "")
                same_origin = not origin or origin.startswith(
                    ("http://127.0.0.1", "http://localhost")
                )
                return same_origin and self.headers.get("X-Jarvis") == "1"

            def do_POST(self):  # noqa: N802
                if not self._trusted():
                    self._send(403)
                    return
                length = min(int(self.headers.get("Content-Length") or 0), _MAX_BODY)
                try:
                    body = (
                        json.loads(self.rfile.read(length) or b"{}") if length else {}
                    )
                except json.JSONDecodeError:
                    body = {}
                if self.path == "/stop":
                    if hud.on_stop is not None:
                        try:
                            hud.on_stop()
                        except Exception:
                            pass
                    self._send(204)
                    return
                if self.path == "/listen":
                    hud.listening = bool(body.get("enabled", True))
                    hud.emit("idle" if hud.listening else "muted")
                    self._send(204)
                    return
                if self.path == "/builder/answer":
                    ok = bool(hud.builder and hud.builder.answer(bool(body.get("yes"))))
                    self._send(200 if ok else 409)
                    return
                if self.path in ("/builder/pause", "/builder/resume"):
                    act = getattr(hud.builder, self.path.rsplit("/", 1)[1], None)
                    ok = bool(act and act())
                    self._send(200 if ok else 409)
                    return
                if self.path == "/builder/cancel":
                    ok = bool(hud.builder and hud.builder.stop())
                    self._send(200 if ok else 409)
                    return
                if self.path == "/command":
                    text = str(body.get("text", "")).strip()[:500]
                    if not text or hud.on_command is None:
                        self._send(400)
                        return
                    try:
                        result = hud.on_command(text)
                    except Exception as exc:
                        result = {"kind": "error", "reply": f"Error: {exc}"}
                    self._send(200, json.dumps(result).encode())
                    return
                self._send(404)

        last_error: Optional[Exception] = None
        for candidate in [port, port + 1, port + 2, 0] if port else [0]:
            try:
                self._server = ThreadingHTTPServer(("127.0.0.1", candidate), Handler)
                break
            except OSError as exc:
                last_error = exc
        if self._server is None:
            raise RuntimeError(f"HUD could not start: {last_error}")
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(
            target=self._server.serve_forever, name="jarvis-hud", daemon=True
        ).start()
        return self.port

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def open_window(
        self, width: int = 1600, height: int = 900, fullscreen: bool = False
    ) -> None:
        """Open the HUD as a frameless app window (Chrome or Edge).

        It uses its own small browser profile, so the window flags (full
        screen) work even when your normal Chrome is already open.
        """
        candidates = [
            os.path.expandvars(r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(
                r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe"
            ),
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(
                r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe"
            ),
            os.path.expandvars(r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe"),
            shutil.which("chrome") or "",
            shutil.which("msedge") or "",
        ]
        exe = next((c for c in candidates if c and Path(c).exists()), None)
        if exe is None:
            webbrowser.open(self.url)
            return
        args = [
            exe,
            f"--app={self.url}",
            f"--window-size={width},{height}",
            "--window-position=0,0",
            "--start-maximized",
            "--no-first-run",
            "--no-default-browser-check",
            "--autoplay-policy=no-user-gesture-required",
        ]
        try:
            from openjarvis.core.config import get_config_dir

            profile = get_config_dir() / "hud-window"
            profile.mkdir(parents=True, exist_ok=True)
            args.append(f"--user-data-dir={profile}")
        except Exception:
            pass
        if fullscreen:
            args.append("--start-fullscreen")
        self._window = subprocess.Popen(args, close_fds=True)  # noqa: S603

    @property
    def window_open(self) -> bool:
        w = getattr(self, "_window", None)
        return w is not None and w.poll() is None

    def close_window(self) -> bool:
        """Hide the HUD (Jarvis went to sleep). It reopens when you call Jarvis."""
        w = getattr(self, "_window", None)
        self._window = None
        if w is None or w.poll() is not None:
            return False
        try:
            w.terminate()  # its own browser profile: only the HUD window closes
            w.wait(timeout=5)
        except Exception:
            try:
                w.kill()
            except Exception:
                pass
        return True

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server = None
