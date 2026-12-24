# ruff: noqa: E501  (prompt text)
"""Jarvis Core: understand -> plan -> act -> verify -> recover.

The fast rules in ``router`` still handle clear, simple commands instantly.
Everything else comes here:

1. **Understand with context.** The brain sees what just happened: the last
   folder, file, app and website, plus the last few requests and results, so
   "create a file inside it", "close that" or "now play the next one" work.
2. **Plan.** It answers in JSON: run steps from the fixed action catalog,
   chat, or ask one short clarifying question. It can never invent actions
   or run shell commands; every step is validated and risk-checked by the
   policy exactly like a voice command (risky steps still ask "yes / no").
3. **Verify.** Each step's result comes from the operating system (folder
   exists, window opened, file found). Jarvis only reports what happened.
4. **Recover.** If a step fails ("couldn't find the folder"), the brain gets
   the error once and may re-plan the remaining steps differently.
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

from openjarvis.desktop.catalog import ACTION_SPECS
from openjarvis.desktop.models import Action
from openjarvis.desktop.planner import _ACTIONS_DOC, repair

MAX_STEPS = 6

_SYSTEM = """You are the planning brain of JARVIS, a voice assistant that controls the user's Windows computer.
You receive a request transcribed from speech (words may be misheard: guess the most likely meaning, e.g. "chargivity" = ChatGPT, "may receiving" = my resume) and the current context.
Decide ONE of:
  "act"     - the user wants the computer to do something: give the steps.
  "chat"    - a question, conversation or knowledge request that needs no computer action.
  "clarify" - you truly cannot tell what to do (missing name, two very different meanings). Ask ONE short question.

Reply with JSON only:
{{"intent": "act" | "chat" | "clarify", "steps": [{{"action": "<name>", "params": {{...}}}}], "question": "<only for clarify>"}}

Rules:
- Use ONLY these actions and parameters:
{actions}
- One request can need several steps ("open my java folder and create notes.txt inside it" = open_location + create_file). Use the fewest steps that do exactly what was asked; never add extra steps.
- "it", "that", "there", "inside it" refer to the context (last folder / file / app / website).
- "open X and do Y in it" usually means do Y inside X (e.g. "open youtube and play believer" = play_youtube only; "open chrome and search cats" = search_web).
- A folder can be given by name in "location" (e.g. "java", "projects") or by a full path from the context.
- When the user asks for code/text to be written, use a "topic" describing it; the content is written later.
- Questions about this computer (battery, CPU, memory, disk, time) are "act" with system_info (topic can list several: "status,battery").
- Never pretend: if no action fits a computer task, use "clarify" and say what is missing.

Examples:
{examples}"""

_EXAMPLES = """\
Context: last folder = C:\\Users\\me\\Desktop\\java | Request: "create a file called notes inside it" -> {"intent": "act", "steps": [{"action": "create_file", "params": {"name": "notes.txt", "location": "C:\\\\Users\\\\me\\\\Desktop\\\\java"}}]}
Request: "open my java folder and make an empty file in it" -> {"intent": "act", "steps": [{"action": "open_location", "params": {"location": "java"}}, {"action": "create_file", "params": {"name": "new file.txt", "location": "java"}}]}
Request: "write a python program for bubble sort and open it in vs code" -> {"intent": "act", "steps": [{"action": "create_file", "params": {"name": "bubble_sort.py", "location": "desktop", "topic": "a python program for bubble sort", "open_with": "vs code"}}]}
Context: last website = youtube | Request: "close it" -> {"intent": "act", "steps": [{"action": "close_app", "params": {"app": "youtube"}}]}
Request: "how much battery and memory do I have" -> {"intent": "act", "steps": [{"action": "system_info", "params": {"topic": "battery,status"}}]}
Request: "put on some relaxing music and lower the volume a bit" -> {"intent": "act", "steps": [{"action": "play_youtube", "params": {"query": "relaxing music"}}, {"action": "volume", "params": {"direction": "down"}}]}
Request: "ask chatgpt to explain recursion" -> {"intent": "act", "steps": [{"action": "ask_ai", "params": {"question": "explain recursion", "service": "chatgpt"}}]}
Request: "what is the difference between a list and a tuple" -> {"intent": "chat", "steps": []}
Request: "delete it" (no context) -> {"intent": "clarify", "steps": [], "question": "Which file or folder should I delete?"}"""

_EXTRA_ACTIONS = """\
ask_ai(question, service?) - open ChatGPT/Claude/Perplexity/Gemini with the question filled in
open_in_app(target, app) - open a folder in an app, e.g. VS Code
create_file(..., open_with?) - open_with: "vs code" or "notepad" to open the new file there
open_github(repo?, page?) - the user's own GitHub repositories
play_spotify(query?) / close_tab(site?) / cancel_shutdown()
web_task(goal, site?) - any multi-step job ON A WEBSITE: order food (swiggy, zomato), shop (amazon, flipkart, blinkit), book tickets, track an order, fill a web form. goal = the user's request in their words. The web agent asks the user for missing details and for a yes before paying.
radio(kind, state) - really switch bluetooth or wifi on/off (kind: bluetooth|wifi, state: on|off)
todo(op, text?) - the user's list for today: op add (text = the item), list, done (text = which item), clear
build_project(goal) - build a whole website, web app, game or Python project from scratch in a new folder, open it in VS Code, test it, fix errors and show it. goal = the user's request in their words.
project_op(op, request) - work on the project Jarvis built last: op fix (fix all errors), improve (request = the change, e.g. "improve the UI", "add a wishlist"), test (run all tests), run (show the working app), stop_server, open_folder, list, status, cancel
briefing() - spoken welcome/status report: time, weather, battery, CPU, today's list
vision(op, question?) - look through the webcam: op identify (question = what they asked about the object they are holding), ask (follow-up about the same object), close
system_info(topic) - also topic "top" = which apps use the most CPU/memory (for "optimize my PC")"""


@dataclass
class Decision:
    kind: str  # "act" | "chat" | "clarify" | "fail"
    steps: List[Action] = field(default_factory=list)
    question: str = ""


@dataclass
class Context:
    """What Jarvis just did: lets the user say "it", "that", "there"."""

    folder: str = ""
    file: str = ""
    app: str = ""
    site: str = ""
    turns: Deque[str] = field(default_factory=lambda: deque(maxlen=6))

    def describe(self) -> str:
        parts = [f"time = {datetime.now():%A %d %B %Y, %I:%M %p}"]
        for label, value in (
            ("last folder", self.folder),
            ("last file", self.file),
            ("last app", self.app),
            ("last website", self.site),
        ):
            if value:
                parts.append(f"{label} = {value}")
        return " | ".join(parts)

    def observe(
        self,
        action: Action,
        ok: bool,
        message: str,
        data: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.turns.append(
            f"{action.name}({_short(action.params)}) -> {'OK' if ok else 'FAILED'}: {message[:120]}"
        )
        if not ok:
            return
        data = data or {}
        path = str(data.get("path") or "")
        p = action.params
        if action.name == "create_folder" and path:
            self.folder = path
        elif action.name in {"create_file", "open_file", "write_note"} and path:
            self.file = path
            self.folder = str(Path(path).parent)
        elif action.name == "open_location" or (path and Path(path).is_dir()):
            self.folder = path or str(p.get("location", ""))
        elif action.name in {"open_app", "open_in_app"}:
            self.app = str(p.get("app", ""))
        elif action.name in {"open_website", "play_youtube", "search_web", "ask_ai"}:
            self.site = str(
                p.get("site")
                or (
                    "youtube"
                    if action.name == "play_youtube"
                    else p.get("engine") or p.get("service") or "google"
                )
            )
        if action.name == "create_file" and p.get("open_with"):
            self.app = str(p["open_with"])

    def note_request(self, text: str) -> None:
        self.turns.append(f'user: "{text[:160]}"')

    def resolve(self, value: str) -> Optional[str]:
        """'@it' (from the rules) -> the folder the user means, if known."""
        return self.folder or None


def _short(params: Dict[str, Any]) -> str:
    items = []
    for k, v in params.items():
        if k == "content":
            continue
        items.append(f"{k}={str(v)[:40]!r}")
    return ", ".join(items)


class JarvisCore:
    def __init__(self, brain: Any) -> None:
        self.brain = brain
        self.context = Context()

    # ── planning ─────────────────────────────────────────────────────────
    def system_prompt(self) -> str:
        return _SYSTEM.format(
            actions=_ACTIONS_DOC + "\n" + _EXTRA_ACTIONS, examples=_EXAMPLES
        )

    def decide(self, text: str) -> Decision:
        recent = "\n".join(self.context.turns) or "(nothing yet)"
        user = (
            f"Context: {self.context.describe()}\n"
            f"Recent:\n{recent}\n\n"
            f'Request: "{text.replace(chr(34), chr(39))}"\nJSON:'
        )
        return self._ask(user)

    def recover(
        self, text: str, done: List[str], failed: Action, error: str
    ) -> Decision:
        """One re-plan after a failed step: only for the part not done yet."""
        user = (
            f"Context: {self.context.describe()}\n"
            f'Original request: "{text}"\n'
            f"Already done: {'; '.join(done) or 'nothing'}\n"
            f"This step failed: {failed.name}({_short(failed.params)}) -> {error}\n"
            "Give corrected steps for what is still missing (different from the failed step), "
            'or {"intent": "clarify", "question": ...} if you need the user to tell you something.\nJSON:'
        )
        decision = self._ask(user)
        if decision.kind == "act" and any(
            (s.name, s.params) == (failed.name, failed.params) for s in decision.steps
        ):
            return Decision("fail")  # same mistake again: stop and report
        return decision

    def _ask(self, user: str) -> Decision:
        try:
            raw = self.brain.think_json(self.system_prompt(), user)
        except Exception:
            return Decision("fail")
        return parse_decision(raw)


def parse_decision(raw: str) -> Decision:
    match = re.search(r"\{.*\}", raw or "", re.S)
    if not match:
        return Decision("fail")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return Decision("fail")
    if not isinstance(data, dict):
        return Decision("fail")
    kind = str(data.get("intent", "")).lower().strip()
    raw_steps = data.get("steps")
    if raw_steps is None and "action" in data:
        raw_steps = [data]
    steps: List[Action] = []
    for item in (raw_steps or [])[:MAX_STEPS]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("action", "")).strip()
        params = item.get("params") or {}
        if name in ACTION_SPECS and isinstance(params, dict):
            params = {k: v for k, v in params.items() if v not in (None, "")}
            steps.append(Action(name, params, source="core"))
    if kind == "clarify":
        question = str(data.get("question") or "").strip()
        return Decision(
            "clarify", question=question or "Could you say that a different way?"
        )
    if kind == "chat" or (kind != "act" and not raw_steps):
        return Decision("chat")
    if not steps:
        return Decision("fail")  # wanted to act but produced nothing valid
    return Decision("act", repair(steps, keep_folders=True))
