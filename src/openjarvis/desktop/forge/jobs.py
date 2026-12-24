# ruff: noqa: E501
"""Background build jobs: progress, approvals, cancellation, history.

A job runs in its own thread, so Jarvis keeps listening and talking while a
project is built. Everything the HUD's Project Builder page shows comes from
``Job.state()``, which the pipeline updates as it really works.

Approvals: when the pipeline needs a yes (running code, installing a package
that isn't on the safe list, overwriting), ``Job.approve`` posts the question,
Jarvis says it, and your next "yes"/"no" answers it (``JobManager.answer``).
No answer within the time limit counts as "no".
"""

from __future__ import annotations

import json
import threading
import time
import traceback
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

from openjarvis.desktop.forge.workspace import mask

STAGES = [
    ("spec", "Requirements & plan"),
    ("design", "Architecture & design system"),
    ("scaffold", "Workspace & scaffold"),
    ("code", "Writing code"),
    ("install", "Dependencies"),
    ("static", "Static checks"),
    ("backend", "Backend & API"),
    ("unit", "Unit tests"),
    ("browser", "Browser tests"),
    ("e2e", "Workflow tests"),
    ("repair", "Self-repair"),
    ("cicd", "CI/CD & git"),
    ("launch", "Launch & preview"),
]


class Cancelled(Exception):
    pass


class Job:
    def __init__(
        self, kind: str, request: str, notify: Callable[[str, "Job"], None]
    ) -> None:
        self.id = time.strftime("%Y%m%d-%H%M%S")
        self.kind = kind  # build | fix | improve | test | run
        self.request = request
        self._notify = notify
        self.cancel = threading.Event()
        self.paused = threading.Event()
        self.status = "running"  # running | waiting | done | failed | cancelled
        self.stage = ""
        self.stages: Dict[str, str] = {k: "pending" for k, _ in STAGES}
        self.details: Dict[str, str] = {}
        self.log: Deque[str] = deque(maxlen=500)
        self.files: List[Dict[str, Any]] = []
        self.tests: Dict[str, Dict[str, Any]] = {}
        self.errors: List[str] = []
        self.error_history: List[Dict[str, Any]] = []
        self.repairs: List[Dict[str, Any]] = []
        self.screens: List[str] = []
        self.spec: Dict[str, Any] = {}
        self.folder: Optional[Path] = None
        self.url = ""
        self.message = ""
        self.question = ""
        self.question_details: Dict[str, str] = {}
        self._answer: Optional[bool] = None
        self._answered = threading.Event()
        self.started = time.time()
        self.finished = 0.0
        self.lock = threading.Lock()
        self.spoken = ""
        self.lines_total = 0

    # ── reporting ────────────────────────────────────────────────────
    def say(self, text: str) -> None:
        self.spoken = text
        self.log_line(f"JARVIS: {text}")
        self._notify("say", self)

    def note(self, text: str) -> None:
        self.log_line(text)
        self._notify("progress", self)

    def log_line(self, text: str) -> None:
        with self.lock:
            for line in mask(str(text)).splitlines() or [""]:
                self.log.append(f"{time.strftime('%H:%M:%S')}  {line}")
                self.lines_total += 1  # keeps counting after the log's 500-line window

    def set_stage(self, key: str, status: str = "running", detail: str = "") -> None:
        self.check()
        with self.lock:
            if status == "running":
                self.stage = key
            self.stages[key] = status
            if detail:
                self.details[key] = detail[:200]
        self._notify("progress", self)

    def check(self) -> None:
        """Called between steps: honours cancel, and waits here while paused."""
        if self.cancel.is_set():
            raise Cancelled()
        if self.paused.is_set():
            before = self.status
            self.status = "paused"
            self.log_line("Paused at a safe point. Say 'resume the build' to continue.")
            self._notify("progress", self)
            while self.paused.is_set() and not self.cancel.is_set():
                time.sleep(0.3)
            self.status = before if before != "paused" else "running"
            if self.cancel.is_set():
                raise Cancelled()
            self.log_line("Resumed.")

    # ── approvals ────────────────────────────────────────────────────
    def approve(
        self,
        question: str,
        timeout: float = 900.0,
        *,
        why: str = "",
        risk: str = "",
        undo: str = "",
    ) -> bool:
        """Ask before a consequential step, saying what, why, the risk and how to undo it."""
        self.check()
        self.question_details = {"what": question, "why": why, "risk": risk, "undo": undo}
        question = " ".join(
            part
            for part in (
                question,
                f"Why: {why}" if why else "",
                f"Risk: {risk}" if risk else "",
                f"Undo: {undo}" if undo else "",
            )
            if part
        )
        self.question = question
        self._answer = None
        self._answered.clear()
        self.status = "waiting"
        self.log_line(f"QUESTION: {question}")
        self._notify("ask", self)
        got = self._answered.wait(timeout)
        self.status = "running"
        self.question = ""
        self.check()
        self.unanswered = not got
        if not got:
            self.log_line("No answer: taking that as no.")
        return bool(self._answer) if got else False

    def answer(self, yes: bool) -> None:
        self._answer = yes
        self.log_line(f"ANSWER: {'yes' if yes else 'no'}")
        self._answered.set()

    def summary(self) -> str:
        """What Jarvis is really doing, from the job's own state (for voice and chat)."""
        name = self.spec.get("name") or "the project"
        label = dict(STAGES).get(self.stage, self.stage or "starting")
        written = [f for f in self.files if f.get("agent") != "jarvis"]
        done_files = [
            f
            for f in written
            if f.get("status") not in {"writing"}
            and not str(f.get("status", "")).startswith("skipped")
        ]
        passed = [k for k, v in self.tests.items() if v.get("status") == "done"]
        failed = [k for k, v in self.tests.items() if v.get("status") == "failed"]
        mins = int(((self.finished or time.time()) - self.started) // 60)
        state = {
            "running": "working on",
            "waiting": "waiting for your answer on",
            "paused": "paused on",
            "done": "finished",
            "failed": "finished with problems on",
            "cancelled": "stopped",
        }.get(self.status, self.status)
        parts = [
            f"{name}: {state} {('step: ' + label) if self.status not in {'done', 'cancelled'} else ''}".strip()
        ]
        total = len(self.spec.get("files") or [])
        if written:
            parts.append(
                f"{len(done_files)} of {total or len(written)} code files written"
            )
        if passed or failed:
            parts.append(
                f"tests passing: {', '.join(passed) or 'none yet'}"
                + (f"; failing: {', '.join(failed)}" if failed else "")
            )
        if self.errors and self.status in {"running", "waiting", "paused", "failed"}:
            parts.append(
                f"{len(self.errors)} open problem(s), first: {self.errors[0][:140]}"
            )
        elif not self.errors and self.status in {"running", "waiting", "paused"} and not (passed or failed):
            parts.append("no errors found yet; I test everything once the code is written")
        if self.repairs:
            parts.append(f"{len(self.repairs)} repair round(s) done")
        if self.url:
            parts.append(f"running at {self.url}")
        parts.append(
            f"{mins} minute(s) so far"
            if self.status in {"running", "waiting", "paused"}
            else f"took {mins} minute(s)"
        )
        if self.question:
            parts.append(f"waiting for you: {self.question}")
        return "; ".join(parts) + "."

    # ── snapshot for the HUD ─────────────────────────────────────────
    def state(self, log_lines: int = 120) -> Dict[str, Any]:
        done = sum(1 for v in self.stages.values() if v in {"done", "skipped"})
        with self.lock:
            return {
                "id": self.id,
                "kind": self.kind,
                "request": self.request,
                "status": self.status,
                "stage": self.stage,
                "stages": [
                    {
                        "key": k,
                        "label": label,
                        "status": self.stages[k],
                        "detail": self.details.get(k, ""),
                    }
                    for k, label in STAGES
                ],
                "progress": round(100 * done / len(STAGES)),
                "files": self.files[-60:],
                "tests": self.tests,
                "errors": self.errors[:20],
                "repairs": self.repairs[-20:],
                "error_history": self.error_history[-30:],
                "screens": self.screens[-8:],
                "spec": {
                    k: self.spec.get(k)
                    for k in (
                        "name",
                        "objective",
                        "stack",
                        "features",
                        "design",
                        "api",
                        "workflows",
                    )
                    if self.spec
                },
                "folder": str(self.folder or ""),
                "url": self.url,
                "message": self.message,
                "question": self.question,
                "question_details": dict(getattr(self, "question_details", {}) or {}),
                "log": list(self.log)[-log_lines:],
                "elapsed": int((self.finished or time.time()) - self.started),
            }


class JobManager:
    """One build at a time; history kept in ~/.openjarvis/forge_history.json."""

    def __init__(
        self,
        forge: Any,
        history_path: Path,
        notify: Optional[Callable[[str, Job], None]] = None,
    ) -> None:
        self.forge = forge
        self.history_path = Path(history_path)
        self.active_path = self.history_path.with_name("forge_active.json")
        user_notify = notify or (lambda kind, job: None)
        self._saved_at = 0.0

        def notify_and_save(kind: str, job: "Job") -> None:
            # Persist the running job (throttled), so a closed Jarvis can resume it.
            now = time.monotonic()
            if kind in {"say", "ask", "followup"} or now - self._saved_at > 3:
                self._saved_at = now
                self._save_active(job)
            user_notify(kind, job)

        self.notify = notify_and_save
        self.current: Optional[Job] = None
        self._thread: Optional[threading.Thread] = None
        self.pending_changes: List[str] = []

    # ── recovery ─────────────────────────────────────────────────────
    def _save_active(self, job: "Job") -> None:
        if job.status in {"done", "failed", "cancelled"}:
            return
        try:
            self.active_path.parent.mkdir(parents=True, exist_ok=True)
            self.active_path.write_text(
                json.dumps(
                    {
                        "id": job.id,
                        "kind": job.kind,
                        "request": job.request[:600],
                        "name": (job.spec or {}).get("name", ""),
                        "folder": str(job.folder or ""),
                        "stage": job.stage,
                        "status": job.status,
                        "when": time.strftime("%Y-%m-%d %H:%M"),
                        "pending_changes": list(self.pending_changes),
                    }
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _clear_active(self) -> None:
        try:
            self.active_path.unlink()
        except OSError:
            pass

    def interrupted(self) -> Optional[Dict[str, Any]]:
        """A build that was running when Jarvis last closed (checked once at start)."""
        try:
            data = json.loads(self.active_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        self._clear_active()
        folder = data.get("folder") or ""
        if not folder or not Path(folder).exists():
            return None  # it stopped before creating anything: nothing to resume
        items = [h for h in self.history() if h.get("folder") != folder]
        items.append(
            {
                "name": data.get("name") or Path(folder).name,
                "folder": folder,
                "stack": "",
                "request": data.get("request", ""),
                "status": "interrupted",
                "tests": {},
                "url": "",
                "when": data.get("when", ""),
            }
        )
        try:
            self.history_path.write_text(
                json.dumps(items[-40:], indent=1), encoding="utf-8"
            )
        except OSError:
            pass
        self.pending_changes = list(data.get("pending_changes") or [])
        return data

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def waiting(self) -> Optional[Job]:
        job = self.current
        return (
            job if job is not None and job.status == "waiting" and self.busy else None
        )

    def answer(self, yes: bool) -> bool:
        job = self.waiting
        if job is None:
            return False
        job.answer(yes)
        return True

    def queue_change(self, text: str) -> None:
        """A change said during a build ("use a darker background"): applied right after it."""
        self.pending_changes.append(text.strip())

    def start(self, kind: str, request: str = "", folder: Optional[Path] = None) -> Job:
        if self.busy:
            raise RuntimeError("busy")
        job = Job(kind, request, self.notify)
        job.folder = folder
        self.current = job

        def run() -> None:
            try:
                getattr(self.forge, kind)(job)
                if job.status not in {"failed", "cancelled"}:
                    job.status = "done"
            except Cancelled:
                job.status = "cancelled"
                job.message = job.message or "Stopped. The files so far are kept."
            except Exception as exc:  # report, never crash the assistant
                job.status = "failed"
                job.message = (
                    f"The build stopped on an internal error: {str(exc)[:200]}"
                )
                job.log_line(traceback.format_exc()[-2000:])
            finally:
                job.finished = time.time()
                self._remember(job)
                self._clear_active()
                self.notify("finished", job)
            # Changes you asked for while it was busy: apply them now, as one change job.
            if self.pending_changes and job.status != "cancelled" and job.folder:
                changes, self.pending_changes = "; ".join(self.pending_changes), []
                follow = Job("improve", changes, self.notify)
                follow.folder = job.folder
                self.current = follow
                self.notify("followup", follow)
                try:
                    self.forge.improve(follow)
                    if follow.status not in {"failed", "cancelled"}:
                        follow.status = "done"
                except Cancelled:
                    follow.status = "cancelled"
                except Exception as exc:
                    follow.status = "failed"
                    follow.message = (
                        f"The change stopped on an internal error: {str(exc)[:200]}"
                    )
                finally:
                    follow.finished = time.time()
                    self._remember(follow)
                    self.notify("finished", follow)

        self._thread = threading.Thread(target=run, name=f"forge-{kind}", daemon=True)
        self._thread.start()
        return job

    def stop(self) -> bool:
        if not self.busy or self.current is None:
            return False
        self.current.cancel.set()
        self.current._answered.set()  # wake a waiting question
        return True

    def pause(self) -> bool:
        if not self.busy or self.current is None:
            return False
        self.current.paused.set()
        return True

    def resume(self) -> bool:
        if not self.busy or self.current is None or not self.current.paused.is_set():
            return False
        self.current.paused.clear()
        return True

    # ── history ──────────────────────────────────────────────────────
    def history(self) -> List[Dict[str, Any]]:
        try:
            return json.loads(self.history_path.read_text(encoding="utf-8"))
        except Exception:
            return []

    def last_folder(self) -> Optional[Path]:
        if (
            self.current is not None
            and self.current.folder
            and Path(self.current.folder).exists()
        ):
            return Path(self.current.folder)
        for item in reversed(self.history()):
            f = Path(item.get("folder") or "")
            if item.get("folder") and f.exists():
                return f
        return None

    def _remember(self, job: Job) -> None:
        if not job.folder:
            return
        items = [h for h in self.history() if h.get("folder") != str(job.folder)]
        items.append(
            {
                "name": job.spec.get("name") or Path(job.folder).name,
                "folder": str(job.folder),
                "stack": job.spec.get("stack", ""),
                "request": job.request[:300],
                "status": job.status,
                "tests": {k: v.get("status") for k, v in job.tests.items()},
                "url": job.url,
                "when": time.strftime("%Y-%m-%d %H:%M"),
            }
        )
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            self.history_path.write_text(
                json.dumps(items[-40:], indent=1), encoding="utf-8"
            )
        except OSError:
            pass
