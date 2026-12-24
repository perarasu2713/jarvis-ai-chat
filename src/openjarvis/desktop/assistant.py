# ruff: noqa: E501
"""Decides what to do with one utterance: act, ask to confirm, stop, or chat."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, List, Optional

from openjarvis.desktop.controller import DesktopController
from openjarvis.desktop.models import Action, ActionError, Reply, Risk
from openjarvis.desktop.planner import plan
from openjarvis.desktop.platform import OSBridge
from openjarvis.desktop.policy import DesktopPolicy
from openjarvis.desktop.router import (
    _COMMANDISH,
    _STRONG_VERBS,
    normalize,
    parse_rules,
    parse_with_model,
)


@dataclass
class _Pending:
    action: Action
    risk: Risk
    expires: float


class ActionLog:
    """Append-only history of every action request (JSON lines)."""

    def __init__(self, path: Optional[Path]) -> None:
        self.path = path

    def write(self, **entry: Any) -> None:
        if self.path is None:
            return
        entry = {"time": datetime.now().isoformat(timespec="seconds"), **entry}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass


class DesktopAssistant:
    def __init__(
        self,
        cfg: Any,
        *,
        bridge: Any = None,
        generate: Optional[Callable[[str], str]] = None,
        generate_json: Optional[Callable[[str], str]] = None,
        confirm_typed: Optional[Callable[[str], bool]] = None,
        log_path: Optional[Path] = None,
        clock: Callable[[], float] = time.monotonic,
        core: Any = None,
        writer: Optional[Callable[[str], str]] = None,
    ) -> None:
        # Jarvis Core (engine.JarvisCore): context-aware planning, verify, recover.
        self.core = core
        # Writes code / notes; the cloud brain when available, else the local model.
        self.writer = writer
        self.cfg = cfg
        self.bridge = bridge or OSBridge()
        self.policy = DesktopPolicy(cfg, self.bridge)
        self.controller = DesktopController(self.policy, self.bridge, cfg)
        self.generate = generate
        self.generate_json = generate_json
        self.confirm_typed = confirm_typed
        self.log = ActionLog(log_path)
        self.clock = clock
        self.paused = False
        self.pending: Optional[_Pending] = None
        # Jarvis asked a question ("Which website?"): (request, question, expires).
        self.asked: Optional[tuple] = None

    @property
    def awaiting_confirmation(self) -> bool:
        return self.pending is not None and self.pending.expires > self.clock()

    def handle(self, text: str) -> Reply:
        reply = self._handle(text)
        return reply

    def _remember_question(
        self, text: str, question: str, *, joined: bool = False
    ) -> None:
        # A question asked about an already-joined request is not joined again:
        # that chain is what made every later command answer "Which folder?".
        self.asked = None if joined else (text, question, self.clock() + 90.0)

    def _with_answer(self, text: str, intent: Any) -> Optional[str]:
        """Join an answer ("Swiggy.", "XXL") to the request Jarvis asked about.

        Anything that is a complete request on its own (a recognised command of
        3+ words, a stop/yes/no, or a long sentence) is NOT an answer: it is
        handled by itself, and the old question is dropped.
        """
        asked, self.asked = self.asked, None
        if asked is None or asked[2] <= self.clock():
            return None
        if intent.kind in {"stop", "emergency", "resume", "no", "yes"}:
            return None
        words = normalize(text).split()
        if intent.kind in {"action", "multi"} and len(words) >= 3:
            return None
        if len(words) > 8:
            return None
        original, question, _ = asked
        return f"{original.rstrip(' .?!')}. {text.strip()}"

    def _handle(self, text: str, *, followup: bool = True) -> Reply:
        if not normalize(text):
            # Just "Jarvis": answer and keep listening for the follow-up.
            return Reply("Yes?", kind="info")
        intent = parse_rules(
            text,
            user_apps={k.lower() for k in (getattr(self.cfg, "apps", {}) or {})},
            user_sites={k.lower() for k in (getattr(self.cfg, "websites", {}) or {})},
        )

        # Safety words always work, even while paused.
        if intent.kind == "emergency":
            self.pending = None
            self.paused = True
            self.log.write(text=text, event="emergency_stop")
            return Reply(
                "Emergency stop. Everything is stopped and desktop control is paused. "
                "Say 'resume' when you want me to continue.",
                kind="stopped",
            )
        if intent.kind == "resume":
            self.paused = False
            self.log.write(text=text, event="resume")
            return Reply("Desktop control resumed.", kind="done")
        if intent.kind == "stop":
            had = self.pending is not None
            self.pending = None
            return Reply("Cancelled." if had else "Stopped.", kind="stopped")

        # Answer to "Should I ...?"
        if self.pending is not None:
            pending = self.pending
            if pending.expires <= self.clock():
                self.pending = None
                if intent.kind in {"yes", "no"}:
                    return Reply(
                        "That request timed out, so I did nothing. Ask again.",
                        kind="info",
                    )
            elif intent.kind == "yes":
                self.pending = None
                return self._run(pending.action, pending.risk, text, confirmed=True)
            elif intent.kind == "no":
                self.pending = None
                self.log.write(text=text, action=pending.action.name, event="declined")
                return Reply("Okay, I won't.", kind="info")
            else:
                self.pending = None  # a new request replaces the old question

        # "What is it used for?" right after "what is this?": about the object.
        vision = getattr(self.controller, "vision", None)
        if (
            vision is not None
            and intent.kind in {"chat", "ask", "unknown"}
            and _VISION_FOLLOWUP.search(text)
        ):
            try:
                recent = bool(vision.recent())
            except Exception:
                recent = False
            if recent:
                return self._run(
                    Action("vision", {"op": "ask", "question": text}), Risk.SAFE, text
                )

        if followup and self.asked is not None:
            joined = self._with_answer(text, intent)
            if joined:
                reply = self._handle(joined, followup=False)
                # One join per question: a new question about a joined request
                # would glue every later command onto it (the "clarify loop").
                self.asked = None
                return reply

        if intent.kind in {"yes", "no"}:
            # "Yeah, it's pretty good" is conversation, not an answer to a question.
            return Reply(text, kind="chat")

        norm = normalize(text)
        actions: List[Action] = []
        if self.core is not None:
            self.core.context.note_request(text)

        # Jarvis Core: anything the fast rules can't fully explain.
        if self._smart and _needs_planner(
            intent, norm, text, smart=True, context=self.core.context
        ):
            decision = self.core.decide(norm)
            if decision.kind == "clarify":
                self.core.context.turns.append(f'jarvis asked: "{decision.question}"')
                self._remember_question(text, decision.question, joined=not followup)
                return Reply(decision.question, kind="info")
            if decision.kind == "chat":
                return Reply(text, kind="chat")
            if decision.kind == "act":
                actions = decision.steps

        # Complex or unclear request: let the AI planner read the whole thing.
        if (
            not actions
            and not self._smart
            and self.generate_json is not None
            and _needs_planner(intent, norm, text)
        ):
            steps = plan(norm, self.generate_json)
            if steps:
                actions = steps
            elif steps == [] and intent.kind in {"chat", "ask", "unknown"}:
                if intent.kind == "chat" or not _STRONG_VERBS.match(norm):
                    return Reply(text, kind="chat")
                self.log.write(text=text, event="not_understood")
                return Reply(f"Sorry, I can't do that yet: {norm}.", kind="error")

        if not actions:
            # Unclear but command-like and no planner: single-action guess.
            if intent.kind == "unknown" or (
                intent.kind == "chat" and _COMMANDISH.search(norm)
            ):
                guess = parse_with_model(norm, self.generate) if self.generate else None
                if guess is not None:
                    intent = type(intent)("action", guess, text=text)
                elif intent.kind == "unknown":
                    self.log.write(
                        text=text, event="unknown_target", target=intent.text
                    )
                    return Reply(
                        f"Sorry, I couldn't find {intent.text}. Could you say it again?",
                        kind="error",
                    )
            if intent.kind == "chat":
                return Reply(text, kind="chat")
            if intent.kind == "ask":
                action = (
                    parse_with_model(intent.text, self.generate)
                    if self.generate
                    else None
                )
                if action is None:
                    if _STRONG_VERBS.match(intent.text):
                        # Never let the chat model pretend it did something.
                        self.log.write(text=text, event="not_understood")
                        return Reply(
                            f"Sorry, I can't do that yet: {intent.text}.", kind="error"
                        )
                    return Reply(text, kind="chat")
                actions = [action]
            elif intent.kind == "multi":
                actions = list(intent.actions or [])
            elif intent.action is not None:
                actions = [intent.action]
        if not actions:
            return Reply(text, kind="chat")

        if not getattr(self.cfg, "enabled", True):
            return Reply("Desktop control is turned off in config.", kind="info")
        if self.paused:
            return Reply("Desktop control is paused. Say 'resume' first.", kind="info")

        if len(actions) == 1:
            reply = self._handle_action(actions[0], text)
            # A rule guessed wrong ("couldn't find an app called spotify play
            # a music")? Give the planner one chance to understand it.
            if reply.kind == "error" and self._smart and _recoverable(reply.text):
                return self._recover(text, [], actions[0], reply)
            if (
                reply.kind == "error"
                and not self._smart
                and actions[0].source == "rules"
                and self.generate_json is not None
                and re.search(r"couldn't find|don't know|not a valid", reply.text)
            ):
                steps = plan(norm, self.generate_json)
                if steps and [(a.name, a.params) for a in steps] != [
                    (actions[0].name, actions[0].params)
                ]:
                    return (
                        self._handle_many(steps, text)
                        if len(steps) > 1
                        else self._handle_action(steps[0], text)
                    )
            return reply
        return self._handle_many(actions, text)

    @property
    def _smart(self) -> bool:
        """A strong (cloud) brain is available: trust it with more requests."""
        if self.core is None:
            return False
        if getattr(self.cfg, "core_local", False):
            return True  # use Jarvis Core even with only the local model
        return bool(getattr(self.core.brain, "cloud", None))

    def _recover(
        self,
        text: str,
        done: List[str],
        failed: Action,
        reply: Reply,
        rest: Optional[List[Action]] = None,
    ) -> Reply:
        """A step failed: let Jarvis Core re-plan once, then report honestly."""
        decision = self.core.recover(text, done, failed, reply.text)
        prefix = " ".join(done)
        if decision.kind == "clarify":
            self.core.context.turns.append(f'jarvis asked: "{decision.question}"')
            self._remember_question(text, decision.question)
            return Reply(
                (prefix + " " if prefix else "") + decision.question, kind="info"
            )
        if decision.kind != "act" or not decision.steps:
            if rest:
                reply = Reply(
                    reply.text + " I stopped there.", kind="error", action=reply.action
                )
            return reply
        fixed = self._handle_many(decision.steps, text, recover=False)
        return Reply(
            fixed.text, kind=fixed.kind, action=fixed.action, result=fixed.result
        )

    def _handle_many(
        self, actions: List[Action], text: str, recover: bool = True
    ) -> Reply:
        """Run several commands in order; stop and ask at the first risky one."""
        said: List[str] = []
        replies: List[Reply] = []
        for index, action in enumerate(actions):
            if action.name in {"web_task", "build_project", "project_op"}:
                # Steps before it ran already; the long job takes over from here.
                task = self._handle_action(action, text)
                return Reply(task.text, kind=task.kind, action=task.action, result=None)
            reply = self._handle_action(action, text)
            if (
                reply.kind == "error"
                and self._smart
                and _recoverable(reply.text)
                and recover
            ):
                done = [r.text for r in replies if r.kind == "done"]
                fixed = self._recover(
                    text, done, action, reply, rest=actions[index + 1 :]
                )
                said.append(fixed.text)
                replies.append(fixed)
                break
            said.append(reply.text)
            replies.append(reply)
            if reply.kind == "confirm":
                if index < len(actions) - 1:
                    said.append("Then repeat the rest of your request.")
                break
        if replies[-1].kind == "confirm":
            kind = "confirm"
        elif any(r.kind == "error" for r in replies):
            kind = "error"
        else:
            kind = "done"
        return Reply(" ".join(said), kind=kind, action=replies[-1].action)

    def _handle_action(self, action: Action, text: str) -> Reply:
        if action.name == "write_code_online":
            # Type the code into the compiler and run it, instead of the clipboard.
            lang = str(action.params.get("language") or "java").lower()
            lang = {"cpp": "c++"}.get(lang, lang)
            topic = str(action.params.get("topic") or text)
            action = Action(
                "web_task",
                {
                    "goal": f"{topic}. In the online compiler: write complete, correct {lang} "
                    "code for this, select everything in the code editor and replace it with "
                    "your code, press Run, then read the output panel and tell me the result "
                    "(and any error).",
                    "site": f"{lang} compiler",
                },
                action.source,
            )
        if action.name == "project_op":
            self.log.write(
                text=text,
                action="project_op",
                event="project",
                op=action.params.get("op"),
            )
            return Reply(
                str(action.params.get("request") or text), kind="project", action=action
            )
        if action.name == "build_project":
            goal = str(action.params.get("goal") or text)
            self.log.write(text=text, action="build_project", event="build", goal=goal)
            return Reply(goal, kind="build", action=action)
        if action.name == "web_task":
            # A multi-step job on a website: the web agent (run by the voice
            # loop) does it and asks before anything that costs money.
            goal = str(action.params.get("goal") or text)
            from openjarvis.desktop.web_agent import site_from_text

            if not action.params.get("site") and not site_from_text(goal):
                if not re.search(
                    r"https?://|\.(?:com|in|org|net)\b|\bwebsite\b", goal, re.I
                ):
                    question = _which_site_question(goal)
                    self._remember_question(text, question)
                    return Reply(question, kind="info", action=action)
            self.log.write(text=text, action="web_task", event="task", goal=goal)
            return Reply(goal, kind="task", action=action)
        if any(v == "@it" for v in action.params.values()):
            folder = self.core.context.resolve("@it") if self.core is not None else None
            if not folder:
                self._remember_question(text, "Which folder do you mean?")
                return Reply("Which folder do you mean?", kind="info", action=action)
            action = Action(
                action.name,
                {k: (folder if v == "@it" else v) for k, v in action.params.items()},
                action.source,
            )
        try:
            action = self.policy.validate(action)
        except ActionError as exc:
            self.log.write(text=text, action=action.name, ok=False, message=str(exc))
            return Reply(str(exc), kind="error", action=action)

        risk = self.policy.risk_for(action)
        if risk == Risk.SAFE:
            return self._run(action, risk, text)

        timeout = float(getattr(self.cfg, "confirm_timeout_seconds", 30) or 30)
        self.pending = _Pending(action, risk, self.clock() + timeout)
        self.log.write(
            text=text, action=action.name, params=action.params, event="asked"
        )
        extra = (
            " You'll also need to type yes on the keyboard."
            if risk == Risk.CRITICAL
            else ""
        )
        return Reply(
            f'Should I {action.describe()}? Say "yes, do it" or "no".{extra}',
            kind="confirm",
            action=action,
        )

    def _run(
        self, action: Action, risk: Risk, text: str, *, confirmed: bool = False
    ) -> Reply:
        if risk == Risk.CRITICAL:
            # A voice (or a recording of one) is not enough for these.
            approved = False
            if self.confirm_typed is not None:
                try:
                    approved = bool(self.confirm_typed(action.describe()))
                except Exception:
                    approved = False
            if not approved:
                self.log.write(
                    text=text, action=action.name, event="typed_confirmation_missing"
                )
                return Reply(
                    "Not confirmed on the keyboard, so I didn't do it.",
                    kind="info",
                    action=action,
                )

        if (
            action.name
            in {"create_file", "write_note", "write_code_online", "create_code_project"}
            and action.params.get("topic")
            and not action.params.get("content")
        ):
            action = self._fill_content(action)

        result = self.controller.execute(action)
        if self.core is not None:
            self.core.context.observe(action, result.ok, result.message, result.data)
        self.log.write(
            text=text,
            action=action.name,
            params=action.params,
            source=action.source,
            risk=risk.value,
            confirmed=confirmed,
            ok=result.ok,
            message=result.message,
        )
        return Reply(
            result.message,
            kind="done" if result.ok else "error",
            action=action,
            result=result,
        )

    def _fill_content(self, action: Action) -> Action:
        topic = action.params.get("topic", "")
        write = self.writer or self.generate
        if write is None:
            return action
        suffix = str(action.params.get("name", "")).rsplit(".", 1)[-1].lower()
        file_lang = {
            "java": "java",
            "py": "python",
            "js": "javascript",
            "cpp": "c++",
            "c": "c",
        }
        is_code = action.name in {"write_code_online", "create_code_project"} or (
            action.name == "create_file" and suffix in file_lang
        )
        if is_code:
            lang = action.params.get("language") or file_lang.get(suffix) or "java"
            extra = " The public class must be named Main." if lang == "java" else ""
            prompt = (
                f"Write {topic} in {lang}. Output only complete, runnable {lang} "
                f"code with short comments, no explanation before or after.{extra}"
            )
        else:
            prompt = (
                f"Write {topic}. Output only the content itself, as plain text that "
                "goes straight into a text file: no introduction, no explanation "
                "after it, no markdown symbols. If it is code, output only the code."
            )
        try:
            text = write(prompt) or ""
        except Exception:
            return action
        fenced = re.search(r"```[\w+-]*\s*\n(.*?)```", text, re.S)
        if fenced:
            text = fenced.group(1)
        text = re.sub(r"^```[\w+-]*\s*\n|\n?```\s*$", "", text.strip())
        params = dict(action.params, content=text.strip()[:8000])
        return Action(action.name, params, action.source)


# Single actions the rules get right even from compound sentences.
_RELIABLE_MERGES = {
    "play_youtube",
    "play_spotify",
    "open_in_app",
    "volume",
    "write_code_online",
    "create_code_project",
}


_LEFTOVER = re.compile(r"\b(and|then|also|tell me|after that|inside it|in it)\b")


_PRONOUN = re.compile(r"\b(it|that|this|there|them)\b")


def _recoverable(text: str) -> bool:
    return bool(
        re.search(
            r"couldn't find|don't know|not a valid|isn't installed|no such|not found",
            text,
            re.I,
        )
    )


def _needs_planner(
    intent: Any, norm: str, raw: str, *, smart: bool = False, context: Any = None
) -> bool:
    """Use the AI planner only when the rules could not explain the sentence.

    If the rules turned the whole sentence into actions (single or several),
    those are trusted: the planner on a 3B model is more likely to split one
    request into several wrong steps than to improve a correct rule result.
    The planner is used when the rules gave up, or left words unexplained
    ("search google and tell me the release date" -> query "and tell me ...").
    """
    if intent.kind in {"ask", "unknown"}:
        return True
    if (
        intent.kind == "action"
        and intent.action is not None
        and intent.action.name
        in {"web_task", "build_project", "project_op", "todo", "vision", "briefing", "security"}
    ):
        # Long jobs ask for their own details; their text is the whole request.
        return False
    if (
        intent.kind == "chat"
        and re.search(r"\b(weather|forecast|rain|temperature|climate)\b", norm)
        and not re.search(r"\b(open|google|website|app)\b", norm)
    ):
        return False  # answered with live weather data in the chat prompt
    if intent.kind == "chat" and re.match(
        r"^(?:search|look up|google|find out|check)\b.*\b(?:tell|let|show) me\b", norm
    ):
        return False  # answered with live web results
    if intent.kind == "chat":
        has_context = context is not None and len(getattr(context, "turns", ())) > 1
        return bool(_COMMANDISH.search(norm)) or (
            smart and has_context and bool(_PRONOUN.search(norm))
        )
    if smart and intent.kind == "multi":
        return True  # a strong brain plans multi-step requests better than rules
    actions = intent.actions if intent.kind == "multi" else [intent.action]
    has_context = context is not None and len(getattr(context, "turns", ())) > 1
    for action in actions or []:
        if action is None:
            return True
        for value in action.params.values():
            if (
                has_context
                and isinstance(value, str)
                and value.strip() in {"it", "that", "this", "them"}
            ):
                return True  # "close it", "open that": the context says what "it" is
            if isinstance(value, str) and _LEFTOVER.search(value):
                return True
    return False


def _which_site_question(goal: str) -> str:
    g = goal.lower()
    if re.search(
        r"\b(food|biryani|pizza|burger|meal|lunch|dinner|breakfast|snacks?|dessert|cake|shawarma|dosa)\b",
        g,
    ):
        return "Should I order it on Swiggy or Zomato?"
    if re.search(r"\b(grocer\w*|milk|vegetables?|fruits?|eggs|bread)\b", g):
        return "Should I use Blinkit, Zepto or Instamart?"
    if re.search(r"\b(ticket|movie|flight|train|bus|hotel)\b", g):
        return (
            "Which site should I book it on? BookMyShow, IRCTC, MakeMyTrip or redBus?"
        )
    return "Which website should I use? Amazon, Flipkart, or another one?"


_VISION_FOLLOWUP = re.compile(
    r"\b(it|this|that|its|they|them|these|those|the object|the thing)\b.*\?*|"
    r"^\W*(?:how much|how many|where|when|who|is it|can i|should i|what about)\b",
    re.I,
)
