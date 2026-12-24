# ruff: noqa: E501
"""Jarvis Core (context, plan, verify, recover), the brain, and round-8 fixes."""

from __future__ import annotations

import asyncio
import io
import json
from types import SimpleNamespace

import pytest

from openjarvis.core.config import DesktopConfig
from openjarvis.desktop.assistant import DesktopAssistant
from openjarvis.desktop.brain import (
    Brain,
    CloudChatEngine,
    CloudError,
    CloudModel,
    read_secrets,
)
from openjarvis.desktop.engine import JarvisCore, parse_decision
from openjarvis.desktop.router import parse_rules
from tests.desktop.test_desktop import Clock, FakeBridge


class FakeBrain:
    """Answers think_json from a list of canned JSON replies; records prompts."""

    def __init__(self, replies=(), cloud=True):
        self.replies = list(replies)
        self.prompts = []
        self.cloud = [object()] if cloud else []
        self.last_used = "fake"

    def think_json(self, system, user):
        self.prompts.append(user)
        if not self.replies:
            raise CloudError("no more replies")
        r = self.replies.pop(0)
        return r if isinstance(r, str) else json.dumps(r)

    def write(self, prompt):
        return "public class Main {}"


@pytest.fixture
def core_env(tmp_path):
    bridge = FakeBridge(tmp_path / "home")
    brain = FakeBrain()
    core = JarvisCore(brain)
    desk = DesktopAssistant(DesktopConfig(), bridge=bridge, confirm_typed=lambda d: True,
                            log_path=tmp_path / "log.jsonl", clock=Clock(), core=core, writer=brain.write)
    return SimpleNamespace(desk=desk, bridge=bridge, brain=brain, core=core, home=bridge.home())


# ── round 8: Mahisha's test log ──────────────────────────────────────────


@pytest.mark.parametrize(
    ("heard", "name", "params"),
    [
        ("Jarvis create a new folder in my desktop named Hulk", "create_folder", {"name": "Hulk", "location": "desktop"}),
        ("Jarvis, what is my CPU usage and my battery percentage?", "system_info", {"topic": "status,battery"}),
        ("Hello Jarvis open YouTube and play any song", "play_youtube", {"query": "any song"}),
    ],
)
def test_round8_rules(heard, name, params):
    intent = parse_rules(heard)
    assert intent.kind == "action"
    assert (intent.action.name, intent.action.params) == (name, params)


def test_round8_file_inside_the_folder_just_opened(core_env):
    (core_env.home / "Desktop" / "java").mkdir()
    reply = core_env.desk.handle("Jarvis open java folder and create a empty file inside it.")
    assert reply.kind == "done", reply.text
    assert (core_env.home / "Desktop" / "java" / "new file.txt").is_file()


def test_round8_cpu_and_battery_both_answered(core_env):
    core_env.bridge.usage = lambda: (18.0, 46.0)
    core_env.bridge.battery = lambda: (60.0, False)
    reply = core_env.desk.handle("Jarvis, what is my CPU usage and my battery percentage?")
    assert "CPU is at 18 percent" in reply.text and "Battery is at 60 percent" in reply.text


def test_round8_any_song_plays_something_popular(core_env, monkeypatch):
    core_env.bridge.fetch_text = lambda url: '"videoId":"abcdefghijk"'
    reply = core_env.desk.handle("Hello Jarvis open YouTube and play any song")
    assert reply.text == "Playing a trending song on YouTube."


# ── Jarvis Core ──────────────────────────────────────────────────────────


def test_parse_decision_kinds():
    assert parse_decision('{"intent": "chat", "steps": []}').kind == "chat"
    d = parse_decision('{"intent": "clarify", "question": "Which folder?"}')
    assert (d.kind, d.question) == ("clarify", "Which folder?")
    d = parse_decision('{"intent": "act", "steps": [{"action": "volume", "params": {"direction": "up"}}, {"action": "rm_rf", "params": {}}]}')
    assert d.kind == "act" and [s.name for s in d.steps] == ["volume"]  # unknown actions dropped
    assert parse_decision("not json").kind == "fail"
    assert parse_decision('{"intent": "act", "steps": [{"action": "format_disk"}]}').kind == "fail"


def test_core_keeps_real_folder_names_and_paths():
    d = parse_decision('{"intent": "act", "steps": [{"action": "create_file", "params": {"name": "notes.txt", "location": "java"}}]}')
    assert d.steps[0].params["location"] == "java"
    d = parse_decision('{"intent": "act", "steps": [{"action": "create_file", "params": {"name": "a.txt", "location": "vs code"}}]}')
    assert "location" not in d.steps[0].params  # an app is not a folder


def test_context_lets_the_user_say_it(core_env):
    (core_env.home / "Documents" / "dbms").mkdir()
    core_env.desk.handle("open documents")
    reply = core_env.desk.handle("open dbms")
    folder = core_env.home / "Documents" / "dbms"
    assert core_env.core.context.folder == str(folder), reply.text
    # rules: "create a file called notes inside it" -> location @it -> the folder above
    reply = core_env.desk.handle("create a file called notes inside it")
    assert reply.kind == "done", reply.text
    assert (folder / "notes.txt").is_file()


def test_inside_it_without_context_asks_which_folder(core_env):
    reply = core_env.desk.handle("create a file called notes inside it")
    assert reply.kind == "info" and "Which folder" in reply.text


def test_core_plans_what_rules_cannot(core_env):
    core_env.brain.replies = [{"intent": "act", "steps": [
        {"action": "create_folder", "params": {"name": "Semester 4", "location": "documents"}},
        {"action": "open_location", "params": {"location": "documents"}}]}]
    reply = core_env.desk.handle("set up a place in my documents for semester four stuff and show it to me")
    assert reply.kind == "done", reply.text
    assert (core_env.home / "Documents" / "Semester 4").is_dir()
    assert "Request:" in core_env.brain.prompts[0] and "Context:" in core_env.brain.prompts[0]


def test_core_chat_and_clarify(core_env):
    core_env.brain.replies = [{"intent": "chat", "steps": []}]
    assert core_env.desk.handle("Jarvis, can you open up about what makes a good engineer").kind == "chat"
    core_env.brain.replies = [{"intent": "clarify", "question": "Which project should I open?"}]
    reply = core_env.desk.handle("open the project thing from yesterday please")
    assert (reply.kind, reply.text) == ("info", "Which project should I open?")
    assert any("jarvis asked" in t for t in core_env.core.context.turns)


def test_core_recovers_once_after_a_failed_step(core_env):
    (core_env.home / "Desktop" / "Java Practice").mkdir()
    core_env.brain.replies = [
        {"intent": "act", "steps": [{"action": "create_file", "params": {"name": "loop.txt", "location": "qqq"}}]},
        {"intent": "act", "steps": [{"action": "create_file", "params": {"name": "loop.txt", "location": "java practice"}}]},
    ]
    reply = core_env.desk.handle("put a file named loop into my jav practise thing")
    assert reply.kind == "done", reply.text
    assert (core_env.home / "Desktop" / "Java Practice" / "loop.txt").is_file()
    assert "This step failed" in core_env.brain.prompts[1]


def test_core_does_not_repeat_the_same_mistake(core_env):
    bad = {"intent": "act", "steps": [{"action": "open_location", "params": {"location": "zzz unknown"}}]}
    core_env.brain.replies = [bad, bad]
    reply = core_env.desk.handle("i wanna see that zzz unknown folder thing")
    assert reply.kind == "error"
    assert len(core_env.brain.prompts) == 2  # one plan + one recovery, then stop


def test_core_risky_steps_still_ask_first(core_env):
    (core_env.home / "Desktop" / "old").mkdir()
    core_env.brain.replies = [{"intent": "act", "steps": [{"action": "delete_path", "params": {"name": "old", "location": "desktop"}}]}]
    reply = core_env.desk.handle("get rid of that old stuff on my desktop for me")
    assert reply.kind == "confirm"
    assert (core_env.home / "Desktop" / "old").exists()


def test_core_failure_falls_back_to_rules(core_env):
    core_env.brain.replies = ["garbage"]
    reply = core_env.desk.handle("open downloads and open my resume")  # multi -> core (smart) -> fails -> rules
    (core_env.home / "Downloads" / "resume.pdf").write_text("x")
    assert reply.kind in {"done", "error"}


def test_smart_brain_handles_multi_step_requests(core_env):
    core_env.brain.replies = [{"intent": "act", "steps": [{"action": "volume", "params": {"direction": "up"}}]}]
    core_env.desk.handle("open spotify and then turn it up")
    assert core_env.brain.prompts, "a multi-step sentence should go to Jarvis Core"


def test_writer_writes_code(core_env, monkeypatch):
    monkeypatch.setattr(core_env.desk.controller, "resolve_exe", lambda key: "code.exe")
    core_env.brain.replies = [{"intent": "act", "steps": [
        {"action": "create_file", "params": {"name": "Main.java", "location": "desktop", "topic": "a java program for factorial", "open_with": "vs code"}}]}]
    reply = core_env.desk.handle("open vs code and create a file inside it and write a java code for factorial")
    assert reply.kind == "done", reply.text
    assert (core_env.home / "Desktop" / "Main.java").read_text() == "public class Main {}"


# ── the brain ────────────────────────────────────────────────────────────


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_brain_uses_cloud_then_falls_back_to_local(tmp_path, monkeypatch):
    monkeypatch.setattr("openjarvis.desktop.brain.read_secrets", lambda path=None: {})
    calls = []

    def opener(req, timeout):
        calls.append(req.full_url)
        assert req.headers["Authorization"] == "Bearer k-groq"
        body = json.loads(req.data)
        assert body["response_format"] == {"type": "json_object"}
        return FakeResponse(json.dumps({"choices": [{"message": {"content": '{"intent": "chat"}'}}]}).encode())

    brain = Brain(DesktopConfig(), local_json=lambda p: "LOCAL", env={"GROQ_API_KEY": "k-groq"}, opener=opener)
    assert brain.think_json("sys", "user") == '{"intent": "chat"}' and brain.last_used == "groq"
    assert "groq" in brain.description and "k-groq" not in repr(brain.cloud)

    def broken(req, timeout):
        raise OSError("offline")

    brain = Brain(DesktopConfig(), local_json=lambda p: "LOCAL", env={"GROQ_API_KEY": "k", "GEMINI_API_KEY": "g"}, opener=broken)
    assert list(dict.fromkeys(c.name for c in brain.cloud)) == ["groq", "gemini"]
    assert brain.think_json("sys", "user") == "LOCAL" and brain.last_used == "local"


def test_brain_local_mode_ignores_keys(monkeypatch):
    monkeypatch.setattr("openjarvis.desktop.brain.read_secrets", lambda path=None: {})
    cfg = DesktopConfig()
    cfg.brain = "local"
    brain = Brain(cfg, local_json=lambda p: "L", env={"GROQ_API_KEY": "k"})
    assert brain.cloud == [] and brain.description == "local only"


def test_read_secrets_file(tmp_path):
    f = tmp_path / "secrets.env"
    f.write_text('# my keys\nGROQ_API_KEY="abc"\n\nGEMINI_API_KEY = xyz\nbroken line\n', encoding="utf-8")
    assert read_secrets(f) == {"GROQ_API_KEY": "abc", "GEMINI_API_KEY": "xyz"}
    assert read_secrets(tmp_path / "missing.env") == {}


def test_cloud_chat_streams_and_falls_back(monkeypatch):
    monkeypatch.setattr("openjarvis.desktop.brain.read_secrets", lambda path=None: {})
    sse = b'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\ndata: {"choices":[{"delta":{"content":"Mahisha"}}]}\n\ndata: [DONE]\n'
    brain = Brain(DesktopConfig(), env={"GROQ_API_KEY": "k"}, opener=lambda req, timeout: FakeResponse(sse))

    class Local:
        def generate(self, messages, model, **kw):
            return {"content": "local"}

        async def stream(self, messages, model, **kw):
            yield "local stream"

    eng = CloudChatEngine(brain, Local(), "qwen")

    async def collect(e):
        return [t async for t in e.stream([{"role": "user", "content": "hi"}])]

    assert asyncio.run(collect(eng)) == ["Hello ", "Mahisha"]
    down = Brain(DesktopConfig(), env={"GROQ_API_KEY": "k"}, opener=lambda req, timeout: (_ for _ in ()).throw(OSError("x")))
    assert asyncio.run(collect(CloudChatEngine(down, Local(), "qwen"))) == ["local stream"]
    assert CloudChatEngine(down, Local(), "qwen").generate([{"role": "user", "content": "hi"}]) == {"content": "local"}


def test_cloud_model_reports_http_errors():
    import urllib.error

    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"rate limited"))

    m = CloudModel("groq", "https://x", "secret", "m", opener=opener)
    with pytest.raises(CloudError) as err:
        m.chat([{"role": "user", "content": "hi"}])
    assert "429" in str(err.value) and "secret" not in str(err.value)


def test_local_only_keeps_the_proven_planner_but_gains_context(tmp_path):
    bridge = FakeBridge(tmp_path / "home")
    brain = FakeBrain(cloud=False)
    planned = []

    def generate_json(prompt):
        planned.append(prompt)
        return '{"steps": [{"action": "volume", "params": {"direction": "up"}}]}'

    desk = DesktopAssistant(DesktopConfig(), bridge=bridge, generate_json=generate_json, log_path=None,
                            clock=Clock(), core=JarvisCore(brain))
    desk.handle("i need the zorblax running so open it up quickly and then something")
    assert planned and not brain.prompts  # old planner, not the core prompt
    (bridge.home() / "Desktop" / "java").mkdir()
    desk.handle("open java")
    assert desk.handle("create a file called notes inside it").kind == "done"
    assert (bridge.home() / "Desktop" / "java" / "notes.txt").is_file()
    cfg = DesktopConfig()
    cfg.core_local = True
    assert DesktopAssistant(cfg, bridge=bridge, core=JarvisCore(brain))._smart


# ── M1 audit regressions (Stage 16 log) ──────────────────────────────────


def test_a_question_never_swallows_later_commands(core_env):
    """After 'Which project folder?', real commands must still run (no clarify loop)."""
    core_env.brain.replies = [{"intent": "clarify", "question": "Which project folder?"}] * 10
    assert core_env.desk.handle("open the project thing from yesterday please").kind == "info"
    for heard in [
        "Fix all the errors and go ahead.",
        "The current project you are working on, that only you should fix the errors and continue building and open it in a browser.",
        "Yes Jarvis, go ahead fix the errors and build me the complete website",
    ]:
        reply = core_env.desk.handle(heard)
        assert (reply.kind, reply.action.name) == ("project", "project_op"), heard
        assert reply.action.params["op"] in {"fix", "continue"}, heard


def test_short_answers_still_complete_the_question(core_env):
    core_env.brain.replies = [{"intent": "clarify", "question": "Which website?"}]
    core_env.desk.handle("order a biryani for me")
    reply = core_env.desk.handle("Swiggy.")
    assert reply.kind == "task" and "swiggy" in reply.text.lower()


def test_questions_about_a_joined_request_do_not_chain(core_env):
    core_env.brain.replies = [{"intent": "clarify", "question": "Which one?"}] * 5
    core_env.desk.handle("open the project thing from yesterday please")
    assert core_env.desk.asked is not None
    core_env.desk.handle("the java one")  # joined once; the planner asks again
    assert core_env.desk.asked is None  # ...but that second question is not chained


import pytest as _pytest  # noqa: E402


@_pytest.mark.parametrize(
    "said, name, op",
    [
        ("built me an e commerce website with login and record", "build_project", None),
        ("So, I need to build an e-commerce shopping website for users", "build_project", None),
        ("Okay, you can proceed with the coding and build the application as I told you now.", "project_op", "continue"),
        ("stop explaining me and you can go ahead write the code and build it", "project_op", "continue"),
        ("picks all errors on the code overhead", "project_op", "fix"),
        ("build it", "project_op", "continue"),
        ("open youtube", "open_website", None),
        # M1.1 live log: questions about the running build
        ("are you building right now", "project_op", "status"),
        ("How you are building that project right?", "project_op", "status"),
        ("Is there any errors you have noticed?", "project_op", "status"),
        ("Right now, for building shops we are right, and that is there any error.", "project_op", "status"),
        # Forge Portfolio live log
        ("Start Building Unreal Portfolio.", "build_project", None),
        ("can we build a new portfolio", "build_project", None),
        ("go ahead and open main the vs code while writing the code", "project_op", "open_folder"),
        ("Let's open the VS Code when writing the PDF code right now.", "project_op", "open_folder"),
        ("show me the life review in the building", "project_op", "preview"),
        ("start building it now", "project_op", "continue"),
        ("open vs code", "open_app", None),
    ],
)
def test_live_m1_misroutes(said, name, op):
    from openjarvis.desktop.router import parse_rules

    intent = parse_rules(said)
    assert intent.action is not None and intent.action.name == name, said
    assert intent.action.params.get("op") == op
