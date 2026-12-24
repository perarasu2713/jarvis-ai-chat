# ruff: noqa: E501
"""Long website tasks in the background, and what to do with what you say meanwhile.

``WebTaskRunner`` runs website tasks (ordering food, searching, filling forms) on
ONE long-lived worker thread. It must be one thread: Playwright's sync objects
belong to the thread that created them, so the browser always lives there.

The agent never listens to the microphone itself any more. Its questions and
confirmations are posted as a ``Question``; the main voice loop speaks them and
routes your next words back. So Jarvis keeps listening during a task.

``triage`` decides what an utterance means while something runs, in priority
order (ULTRON master prompt, "voice interruption"):

1. emergency   "emergency stop"                    -> stop every task now
2. stop        "stop", "cancel the order"            -> stop the website task
3. answer      a reply to Jarvis's open question     -> goes to that question
4. change      "add a coke too", "make it large"     -> passed to the running task
5. new         anything else                         -> handled normally; another
               website task waits until this one finishes
"""

from __future__ import annotations

import queue
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional


@dataclass
class Question:
    text: str
    kind: str = "ask"  # ask | confirm
    asked_at: float = field(default_factory=time.time)
    answer: Optional[str] = None
    done: threading.Event = field(default_factory=threading.Event)


@dataclass
class WebJob:
    goal: str
    site: Optional[str]
    started: float = 0.0
    status: str = "queued"  # queued | running | done | failed | cancelled
    message: str = ""
    steps: List[str] = field(default_factory=list)


class WebTaskRunner:
    def __init__(
        self,
        execute: Callable[["WebJob", Any], None],
        *,
        announce: Callable[[Any], None],
        note: Callable[[str], None] = lambda text: None,
        answer_timeout: float = 300.0,
    ) -> None:
        # execute(job, io) runs one task to the end (the web agent), using io.
        self.execute = execute
        self.announce = announce
        self.note = note
        self.answer_timeout = answer_timeout
        self.cancel = threading.Event()
        self.current: Optional[WebJob] = None
        self.question: Optional[Question] = None
        self.history: List[WebJob] = []
        self._inbox: List[str] = []
        self._jobs: "queue.Queue[Optional[WebJob]]" = queue.Queue()
        self._lock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()
        self._thread = threading.Thread(
            target=self._work, daemon=True, name="web-tasks"
        )
        self._thread.start()

    # ── state ──────────────────────────────────────────────────────
    @property
    def busy(self) -> bool:
        return not self._idle.is_set()

    @property
    def waiting(self) -> Optional[Question]:
        q = self.question
        return q if q is not None and not q.done.is_set() else None

    def queued(self) -> List[str]:
        with self._jobs.mutex:
            return [j.goal for j in list(self._jobs.queue) if j is not None]

    def summary(self) -> str:
        job = self.current
        if job is None or not self.busy:
            return "No website task is running."
        mins = int((time.time() - job.started) // 60) if job.started else 0
        last = job.steps[-1] if job.steps else "starting"
        text = f"Website task '{job.goal[:80]}': {last} ({mins} min so far)."
        if self.waiting:
            text += f" Waiting for your answer: {self.waiting.text}"
        if self.queued():
            text += " Next: " + "; ".join(self.queued()) + "."
        return text

    # ── control ────────────────────────────────────────────────────
    def start(self, goal: str, site: Optional[str]) -> str:
        """Run now, or queue behind the current task. Returns 'started' or 'queued'."""
        job = WebJob(goal, site)
        was_busy = self.busy
        self._idle.clear()
        self._jobs.put(job)
        return "queued" if was_busy else "started"

    def stop(self) -> bool:
        """Cancel the running task (queued ones too). False if nothing runs."""
        if not self.busy:
            return False
        with self._jobs.mutex:
            self._jobs.queue.clear()
        self.cancel.set()
        q = self.question
        if q is not None:
            q.done.set()  # wake the agent; it sees cancel
        return True

    def answer(self, text: str) -> bool:
        q = self.waiting
        if q is None:
            return False
        q.answer = text
        q.done.set()
        return True

    def tell(self, text: str) -> None:
        """A change for the running task ('add a coke too')."""
        with self._lock:
            self._inbox.append(text)

    def wait_idle(self, timeout: float) -> bool:
        return self._idle.wait(timeout)

    # ── what the agent calls (from the worker thread) ──────────────
    def _ask(self, text: str, kind: str = "ask") -> Optional[str]:
        q = Question(text, kind)
        self.question = q
        self.announce(("web_ask", self, q))
        q.done.wait(self.answer_timeout)
        self.question = None
        if self.cancel.is_set() or not q.done.is_set():
            return None
        return q.answer

    def _confirm(self, summary: str) -> bool:
        answer = self._ask(f"{summary} Say yes to go ahead, or no.", "confirm")
        return is_yes(answer or "")

    def _drain(self) -> List[str]:
        with self._lock:
            out, self._inbox = self._inbox, []
        return out

    def io(self, job: WebJob, is_new_request: Callable[[str], bool]) -> Any:
        from openjarvis.desktop.web_agent import TaskIO

        def note(text: str) -> None:
            job.steps.append(text[:160])
            self.note(text)

        return TaskIO(
            say=lambda text: self.announce(text),
            ask=self._ask,
            confirm=self._confirm,
            note=note,
            cancelled=self.cancel,
            is_new_request=is_new_request,
            inbox=self._drain,
        )

    # ── worker ────────────────────────────────────────────────────
    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            self.cancel.clear()
            with self._lock:
                self._inbox = []
            job.status, job.started = "running", time.time()
            self.current = job
            try:
                self.execute(job, self)
                if job.status == "running":
                    job.status = "done"
            except Exception as exc:  # a crash must not kill the worker
                job.status, job.message = "failed", f"The website task failed: {exc}"
                self.announce(job.message)
            self.history.append(job)
            del self.history[:-20]
            if self._jobs.empty():
                self._idle.set()

    def close(self) -> None:
        self.stop()
        self._jobs.put(None)


# ── priority triage ─────────────────────────────────────────────────

_YES = re.compile(
    r"^\W*(?:yes|yeah|yep|yup|sure|go ahead|do it|place it|confirm|okay|ok|pay|proceed|correct|right)\b",
    re.I,
)
_NOT = re.compile(r"\b(?:no|not|don'?t|cancel|stop|wait)\b", re.I)


def is_yes(text: str) -> bool:
    return bool(_YES.search(text or "")) and not _NOT.search(text or "")


_STOP_TASK = re.compile(
    r"^(?:(?:jarvis|ok|okay|no|please)[ ,]+)*(?:stop|cancel|abort|quit|leave)(?: it| that| this)?"
    r"(?: (?:the |this |my )?(?:task|order|ordering|search|booking|website task|shopping|it|that))?(?: now| please)?$"
    r"|\b(?:cancel|stop|abort) (?:the |this |my )?(?:order|ordering|booking|website task|web task|shopping)\b"
    r"|\bdon'?t (?:order|buy|book|pay)\b",
    re.I,
)
_CHANGE = re.compile(
    r"\b(?:add|also|instead|change|make it|remove|without|extra|more|less|large|medium|small|size|quantity|"
    r"cheaper|vegetarian|veg|spicy|deliver|address|coupon|only|two|three|2|3)\b",
    re.I,
)


def triage(
    text: str,
    *,
    kind: str,
    web_busy: bool,
    web_question: bool,
    new_request: bool,
) -> str:
    """What an utterance means while tasks run.

    kind: parse_rules(text).kind; new_request: it's clearly a different request
    (an app/system command or a new website job). Returns one of
    emergency | stop | answer | change | new.
    """
    t = (text or "").strip()
    if kind == "emergency":
        return "emergency"
    if web_busy and (kind == "stop" or _STOP_TASK.search(t)):
        return "stop"
    if web_question:
        # "yes", "the second one", "medium" ... but not "open youtube"
        return "new" if new_request and kind not in {"yes", "no"} else "answer"
    if (
        web_busy
        and not new_request
        and kind in {"chat", "unknown", "ask"}
        and _CHANGE.search(t)
    ):
        return "change"
    return "new"
