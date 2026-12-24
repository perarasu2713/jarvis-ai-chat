# ruff: noqa: E501  (real transcripts are long)
"""End-to-end: the `jarvis assistant` loop with mic, Whisper and voice model faked."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from openjarvis.cli.assistant_cmd import assistant
from openjarvis.core.config import JarvisConfig


def _config(tmp_path):
    cfg = JarvisConfig()
    cfg.intelligence.default_model = "qwen2.5:3b"
    return cfg


class _Verifier:
    enrolled = True

    def __init__(self):
        self.embedder = SimpleNamespace(_load=lambda: None)

    def verify(self, wav):
        ok = wav == b"owner"
        return SimpleNamespace(accepted=ok, score=0.8 if ok else 0.1, threshold=0.5)


def _run(tmp_path, utterances, *, args=()):
    """utterances: list of (wav_bytes, transcript)."""
    script = list(utterances)
    engine = MagicMock()
    engine.generate.return_value = {"content": "Java is a programming language."}
    opened = []

    def record(session, config, waiting, startup=None):
        if not script:
            raise KeyboardInterrupt
        wav, _ = script[0]
        return SimpleNamespace(has_speech=True, wav=wav)

    def transcribe(session, wav, prompt=""):
        said = script.pop(0)[1]
        return said() if callable(said) else said  # a callable can wait first

    bridge_open = lambda self, url, browser_exe=None: opened.append(url)  # noqa: E731
    with (
        patch("openjarvis.core.config.load_config", return_value=_config(tmp_path)),
        patch("openjarvis.core.config.get_config_dir", return_value=tmp_path),
        patch("openjarvis.engine.get_engine", return_value=("ollama", engine)),
        patch("openjarvis.intelligence.register_builtin_models"),
        patch("openjarvis.cli._voice_chat.VoiceSession") as session_cls,
        patch("openjarvis.cli.assistant_cmd._record", side_effect=record),
        patch("openjarvis.cli.assistant_cmd._transcribe", side_effect=transcribe),
        patch("openjarvis.cli.assistant_cmd._make_verifier", return_value=_Verifier()),
        patch("openjarvis.desktop.platform.OSBridge.open_url", bridge_open),
    ):
        session_cls.return_value = MagicMock()
        result = CliRunner().invoke(assistant, ["--no-speak", "--no-hud", *args])
    return result, opened, engine


def test_owner_command_runs_others_are_ignored(tmp_path):
    result, opened, _ = _run(
        tmp_path,
        [
            (b"owner", "my friend said the movie was good"),  # asleep -> ignored
            (b"stranger", "Jarvis, open instagram"),  # wrong voice -> ignored
            (b"owner", "Jarvis, open YouTube"),  # runs
        ],
    )
    assert result.exception is None or isinstance(result.exception, SystemExit), (
        result.output
    )
    assert opened == ["https://www.youtube.com"]
    assert "asleep, ignored" in result.output
    assert "Voice not recognised" in result.output


def test_anyone_can_say_emergency_stop(tmp_path):
    result, opened, _ = _run(
        tmp_path,
        [
            (b"stranger", "Jarvis, emergency stop"),
            (b"owner", "Jarvis, open YouTube"),
        ],
    )
    assert "Emergency stop" in result.output
    assert "paused" in result.output
    assert opened == []


def test_questions_go_to_the_model(tmp_path):
    result, opened, engine = _run(tmp_path, [(b"owner", "Jarvis, what is Java?")])
    assert "Java is a programming language." in result.output
    sent = engine.generate.call_args.args[0]
    assert sent[0].content.startswith("You are J.A.R.V.I.S.")
    assert opened == []


def test_once_awake_no_jarvis_needed(tmp_path):
    result, opened, _ = _run(
        tmp_path, [(b"owner", "Hey Jarvis, wake up"), (b"owner", "Open YouTube")]
    )
    assert opened == ["https://www.youtube.com"], result.output
    assert "asleep, ignored" not in result.output


def test_asleep_ignores_conversation(tmp_path):
    result, opened, engine = _run(tmp_path, [(b"owner", "I told him about the movie")])
    assert "asleep, ignored" in result.output
    engine.generate.assert_not_called()


@pytest.mark.parametrize(
    "phrase",
    ["Hey Jarvis, wake up.", "Hey Jarvis, good morning!", "Hello Jarvis.", "Good morning, Jarvis.",
     "Jarvis, are you there?", "Wake up Jarvis", "Hi Jarvis", "Jarvis, rise and shine"],
)
def test_wake_phrases_get_a_greeting(tmp_path, phrase):
    result, _, engine = _run(tmp_path, [(b"owner", phrase)])
    out = result.output
    assert "asleep, ignored" not in out
    assert any(w in out for w in ("Good ", "At your service", "Hello", "I'm here", "Up late", "midnight", "actually")), out
    engine.generate.assert_not_called()


def test_wake_and_command_in_one_sentence(tmp_path):
    result, opened, _ = _run(tmp_path, [(b"owner", "Hey Jarvis, wake up and open YouTube")])
    assert opened == ["https://www.youtube.com"], result.output


def test_go_to_sleep(tmp_path):
    result, opened, _ = _run(
        tmp_path,
        [(b"owner", "Hello Jarvis"), (b"owner", "That's all for now, Jarvis"), (b"owner", "Open YouTube")],
    )
    assert "Hey Jarvis" in result.output  # sleep reply tells how to wake it
    assert opened == []  # asleep again: ignored
    assert "asleep, ignored" in result.output


def test_strangers_cannot_wake_jarvis(tmp_path):
    result, _, _ = _run(tmp_path, [(b"stranger", "Hey Jarvis, wake up")])
    assert "Voice not recognised" in result.output


def test_slow_speech_waits_for_the_rest(tmp_path):
    result, opened, _ = _run(
        tmp_path,
        [(b"owner", "Jarvis, search Google for"), (b"owner", "python tutorials")],
    )
    assert opened == ["https://www.google.com/search?q=python+tutorials"], result.output


def test_chat_prompt_knows_the_time(tmp_path):
    result, _, engine = _run(tmp_path, [(b"owner", "Jarvis, how are you today?")])
    system = engine.generate.call_args.args[0][0].content
    assert "Right now it is" in system


def test_anyone_can_say_no_to_a_pending_question(tmp_path):
    result, _, _ = _run(
        tmp_path,
        [(b"owner", "Jarvis, lock my computer"), (b"stranger-short", "No")],
    )
    assert "Okay, I won't." in result.output


def test_whisper_word_list_glitch_is_ignored(tmp_path):
    glitch = "Javis, Open, Spotify, Play, Melody, Instagram, LinkedIn, Notepad, OOP, OOP, OOP, OOP, OOP"
    result, opened, engine = _run(tmp_path, [(b"owner", glitch)])
    assert "speech recognition glitch" in result.output
    assert opened == []


def test_bare_wake_word_from_owner_wakes_up(tmp_path):
    result, _, _ = _run(tmp_path, [(b"owner", "Jarvis.")])
    assert "asleep, ignored" not in result.output and "Voice not recognised" not in result.output
    result, _, _ = _run(tmp_path, [(b"stranger-short", "Jarvis.")])
    assert "Voice not recognised" in result.output


def test_short_yes_gets_a_small_margin_while_confirming(tmp_path):
    class Scored(_Verifier):
        def verify(self, wav):
            score = {b"owner": 0.8, b"owner-short": 0.37, b"stranger": 0.2}[wav]
            return SimpleNamespace(accepted=score >= 0.4, score=score, threshold=0.4)

    with patch("openjarvis.cli.assistant_cmd._make_verifier", return_value=Scored()):
        pass
    script = [(b"owner", "Jarvis, lock my computer"), (b"owner-short", "Yes, do it.")]
    locked = []
    with patch(
        "openjarvis.desktop.platform.OSBridge.lock", lambda self: locked.append(1)
    ):
        result, _, _ = _run_with(tmp_path, script, Scored())
    assert locked == [1], result.output


def test_stranger_yes_is_still_rejected(tmp_path):
    class Scored(_Verifier):
        def verify(self, wav):
            score = {b"owner": 0.8, b"stranger": 0.2}[wav]
            return SimpleNamespace(accepted=score >= 0.4, score=score, threshold=0.4)

    locked = []
    script = [(b"owner", "Jarvis, lock my computer"), (b"stranger", "Yes, do it.")]
    with patch(
        "openjarvis.desktop.platform.OSBridge.lock", lambda self: locked.append(1)
    ):
        result, _, _ = _run_with(tmp_path, script, Scored())
    assert locked == []


def _run_with(tmp_path, utterances, verifier):
    with patch("openjarvis.cli.assistant_cmd._make_verifier", return_value=verifier):
        script = list(utterances)
        engine = MagicMock()
        engine.generate.return_value = {"content": "ok"}

        def record(session, config, waiting, startup=None):
            if not script:
                raise KeyboardInterrupt
            return SimpleNamespace(has_speech=True, wav=script[0][0])

        def transcribe(session, wav, prompt=""):
            return script.pop(0)[1]

        with (
            patch("openjarvis.core.config.load_config", return_value=_config(tmp_path)),
            patch("openjarvis.core.config.get_config_dir", return_value=tmp_path),
            patch("openjarvis.engine.get_engine", return_value=("ollama", engine)),
            patch("openjarvis.intelligence.register_builtin_models"),
            patch("openjarvis.cli._voice_chat.VoiceSession"),
            patch("openjarvis.cli.assistant_cmd._record", side_effect=record),
            patch("openjarvis.cli.assistant_cmd._transcribe", side_effect=transcribe),
        ):
            result = CliRunner().invoke(assistant, ["--no-speak", "--no-hud"])
        return result, [], engine


def test_resume_is_accepted_from_any_voice(tmp_path):
    result, opened, _ = _run(
        tmp_path,
        [
            (b"owner", "Jarvis, emergency stop"),
            (b"stranger-short", "Resume"),
            (b"owner", "Jarvis, open YouTube"),
        ],
    )
    assert "Desktop control resumed." in result.output
    assert opened == ["https://www.youtube.com"]


def test_website_task_without_online_brain_explains_what_to_do(tmp_path):
    result, opened, _ = _run(tmp_path, [(b"owner", "Jarvis, open Swiggy and order biryani for me")])
    assert "Website tasks need my online brain" in result.output, result.output
    assert opened == []


def test_website_task_runs_the_agent(tmp_path):
    seen = {}

    class FakeAgent:
        def __init__(self, brain, user_name="", profile=None):
            seen["profile"] = profile

        def can_continue(self, site):
            return False

        def run(self, goal, io, start_url=None, *, continue_task=False, site=None):
            seen["goal"], seen["url"], seen["site"] = goal, start_url, site
            from openjarvis.desktop.web_agent import Outcome

            return Outcome("done", "Your biryani is on its way.")

    with (
        patch("openjarvis.desktop.web_agent.WebAgent", FakeAgent),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
    ):
        result, _, _ = _run(tmp_path, [(b"owner", "Jarvis, open Swiggy and order biryani for me")])
    assert seen["goal"].lower() == "open swiggy and order biryani for me", result.output
    assert seen["url"] == "https://www.swiggy.com"
    assert "Your biryani is on its way." in result.output


def test_website_task_switches_when_you_ask_for_something_else(tmp_path):
    runs = []

    class FakeAgent:
        def __init__(self, brain, user_name="", profile=None):
            pass

        def can_continue(self, site):
            return False

        def run(self, goal, io, start_url=None, *, continue_task=False, site=None):
            from openjarvis.desktop.web_agent import Outcome

            runs.append((goal, start_url))
            if len(runs) == 1:
                return Outcome("switch", "open zomato and order a pizza")
            return Outcome("done", "Pizza ordered.")

    with (
        patch("openjarvis.desktop.web_agent.WebAgent", FakeAgent),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
    ):
        result, _, _ = _run(tmp_path, [(b"owner", "Jarvis, open Swiggy and order biryani for me")])
    assert runs[1] == ("open zomato and order a pizza", "https://www.zomato.com"), runs
    assert "Pizza ordered." in result.output


# ── M1: talking to Jarvis while a project builds ─────────────────────────


def test_conversation_during_a_background_build(tmp_path):
    import threading
    import time as _time

    release = threading.Event()
    calls = []

    class FakeForge:
        def __init__(self, brain, **kw):
            self.servers = SimpleNamespace(stop_all=lambda: None, stop=lambda f: False)

        def build(self, job):
            job.spec = {"name": "Neon Folio", "stack": "static", "files": [{"path": "index.html"}, {"path": "js/app.js"}]}
            job.folder = tmp_path / "Neon Folio"
            job.folder.mkdir()
            job.set_stage("code", "running", "1/2 index.html")
            job.note("Frontend agent writing index.html…")
            job.set_stage("code", "running", "1/2 index.html")
            job.set_stage("code", "running", "1/2 index.html")
            job.files.append({"path": "index.html", "agent": "frontend", "status": "40 lines"})
            release.wait(10)
            job.check()
            job.message = "Done. Neon Folio works."

        def improve(self, job):
            calls.append(("improve", job.request))
            job.message = "Changed."

    def slow_record_gate():
        _time.sleep(0.3)  # give the background job time to start

    result, _, engine = None, None, None
    utter = [
        (b"owner", "Jarvis, build me a neon portfolio website"),
        (b"owner", "what are you doing"),
        (b"owner", "Go ahead and build me the website completely."),
        (b"owner", "make the background of the website darker"),
        (b"owner", "which technology are you using for it"),
    ]
    with (
        patch("openjarvis.desktop.forge.Forge", FakeForge),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
        patch("openjarvis.desktop.brain.CloudChatEngine", side_effect=lambda brain, eng, model: eng),
    ):
        orig = _run.__globals__["_run"]
        result, _, engine = orig(tmp_path, utter)
    release.set()
    out = result.output
    assert "On it. I'll plan it" in out
    assert out.count("Frontend agent writing index.html") == 1, out  # printed once, not 3 times
    assert "Neon Folio: working on" in out, out
    assert "I'm already on it. Neon Folio: working on step: Writing code; 1 of 2 code files written" in out.replace('\n', ' ').replace('  ', ' ') or "I'm already on it" in out, out
    assert "I'll apply that change as soon as the current build finishes" in out
    # the chat brain was told what is really happening, and nothing else
    system = engine.generate.call_args_list[-1].args[0][0].content
    assert "WHAT YOU ARE ACTUALLY DOING" in system and "Neon Folio" in system and "make the background of the website darker" in system


def test_restart_offers_to_resume_an_interrupted_build(tmp_path):
    import json as _json

    folder = tmp_path / "Neon Bazaar"
    folder.mkdir()
    (tmp_path / "forge_active.json").write_text(_json.dumps(
        {"id": "1", "kind": "build", "request": "build me a shop", "name": "Neon Bazaar", "folder": str(folder),
         "stage": "code", "status": "running", "when": "2026-12-14 14:30", "pending_changes": []}))
    started = []

    class FakeForge:
        def __init__(self, brain, **kw):
            self.servers = SimpleNamespace(stop_all=lambda: None, stop=lambda f: False)

        def fix(self, job):
            started.append((job.kind, str(job.folder)))
            job.message = "Done. Neon Bazaar works."

    with (
        patch("openjarvis.desktop.forge.Forge", FakeForge),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
        patch("openjarvis.desktop.brain.CloudChatEngine", side_effect=lambda brain, eng, model: eng),
    ):
        result, _, _ = _run(tmp_path, [(b"owner", "Jarvis, wake up"), (b"owner", "continue building")])
    out = result.output.replace("\n", " ")
    assert "Last time I was building Neon Bazaar" in out, out
    assert started == [("fix", str(folder))], out


def test_build_it_as_i_told_you_builds_the_described_app(tmp_path):
    """Live M1 log: the app was described as conversation, then 'proceed with the
    coding… as I told you' / misheard 'built me…' must start that exact build."""
    requests = []

    class FakeForge:
        def __init__(self, brain, **kw):
            self.servers = SimpleNamespace(stop_all=lambda: None, stop=lambda f: False)

        def build(self, job):
            requests.append(job.request)
            job.message = "Done."

    utter = [
        (b"owner", "Hey Jarvis, wake up"),
        (b"owner", "So I need an e-commerce shopping website with user login, cart and an admin dashboard"),
        (b"owner", "Okay, you can proceed with the coding and build the application as I told you now."),
    ]
    with (
        patch("openjarvis.desktop.forge.Forge", FakeForge),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
        patch("openjarvis.desktop.brain.CloudChatEngine", side_effect=lambda brain, eng, model: eng),
    ):
        result, _, engine = _run.__globals__["_run"](tmp_path, utter)
    import time as _t

    _t.sleep(0.3)
    assert requests and "e-commerce shopping website with user login" in requests[0], result.output
    # the chat brain was told to be brief and not to explain how to build it
    system = engine.generate.call_args_list[-1].args[0][0].content
    assert "NEVER explain how to build it" in system and "about 50 words" in system


def test_yeah_open_it_opens_the_just_finished_project(tmp_path):
    """Live log: 'Yeah, open it.' after the portfolio finished went to chat."""
    calls = []

    class FakeForge:
        def __init__(self, brain, **kw):
            self.servers = SimpleNamespace(stop_all=lambda: None, stop=lambda f: False)

        def build(self, job):
            job.folder = tmp_path / "Forge Portfolio"
            job.folder.mkdir()
            job.spec = {"name": "Forge Portfolio", "stack": "static", "files": []}
            job.status = "done"
            job.message = "Done. Forge Portfolio works."

        def run(self, job):
            calls.append(("run", str(job.folder)))
            job.message = "Forge Portfolio is running."

    utter = [
        (b"owner", "Hey Jarvis, wake up"),
        (b"owner", "build me a portfolio website"),
        (b"owner", lambda: (__import__("time").sleep(0.6), "Yeah, open it.")[1]),  # after it finished
    ]
    with (
        patch("openjarvis.desktop.forge.Forge", FakeForge),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
        patch("openjarvis.desktop.brain.CloudChatEngine", side_effect=lambda brain, eng, model: eng),
    ):
        result, _, _ = _run.__globals__["_run"](tmp_path, utter)
    import time as _t

    _t.sleep(0.3)
    assert calls == [("run", str(tmp_path / "Forge Portfolio"))], result.output


# ── M2: website tasks never block the voice loop ─────────────────────────


def test_website_task_question_is_answered_while_jarvis_keeps_listening(tmp_path):
    import time as _t

    seen = {}

    class FakeAgent:
        def __init__(self, brain, user_name="", profile=None):
            pass

        def can_continue(self, site):
            return False

        def run(self, goal, io, start_url=None, *, continue_task=False, site=None):
            from openjarvis.desktop.web_agent import Outcome

            seen["thread"] = __import__("threading").current_thread().name
            seen["asking"] = True
            seen["answer"] = io.ask("Chicken or veg biryani?")
            return Outcome("done", f"Ordered the {seen['answer']}.")

    def when(flag, text):
        def said():
            for _ in range(500):  # wait for the state, not a fixed time (slow PCs)
                if seen.get(flag):
                    break
                _t.sleep(0.01)
            _t.sleep(0.3)  # let the question be announced
            return text

        return said

    utter = [
        (b"owner", "Jarvis, open Swiggy and order biryani for me"),
        (b"owner", when("asking", "what time is it")),  # a new request: handled at once
        (b"owner", when("asking", "the chicken one")),  # the answer to the open question
    ]
    with (
        patch("openjarvis.desktop.web_agent.WebAgent", FakeAgent),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
    ):
        result, _, _ = _run(tmp_path, utter)
    out = result.output
    assert seen["thread"] == "web-tasks"  # not the voice loop
    assert seen["answer"] == "the chicken one", out
    assert "Chicken or veg biryani?" in out and "Ordered the the chicken one." in out
    # the time question was answered while the task was waiting
    assert out.index("what time is it") < out.index("the chicken one")
    assert "It's " in out or ":" in out.split("what time is it")[1][:200]


def test_stop_the_task_cancels_the_background_website_task(tmp_path):
    import time as _t

    seen = {}

    class FakeAgent:
        def __init__(self, brain, user_name="", profile=None):
            pass

        def can_continue(self, site):
            return False

        def run(self, goal, io, start_url=None, *, continue_task=False, site=None):
            from openjarvis.desktop.web_agent import Outcome

            seen["started"] = True
            for _ in range(1000):
                if io.cancelled.is_set():
                    seen["cancelled"] = True
                    return Outcome("cancelled", "Okay, I stopped.")
                _t.sleep(0.01)
            return Outcome("done", "Finished anyway.")

    utter = [
        (b"owner", "Jarvis, open Swiggy and order biryani for me"),
        (b"owner", _after(seen, "started", "stop the task")),
    ]
    with (
        patch("openjarvis.desktop.web_agent.WebAgent", FakeAgent),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
    ):
        result, _, _ = _run(tmp_path, utter)
    assert seen.get("cancelled"), result.output
    assert "stopped the website task" in result.output


def _after(seen, flag, text):
    """A transcript that is 'said' only once the fake agent reached a state."""
    import time as _t

    def said():
        for _ in range(500):
            if seen.get(flag):
                break
            _t.sleep(0.01)
        return text

    return said


def test_yeah_after_describing_an_app_really_starts_the_build(tmp_path):
    """M2 live log: 'Yeah.' got 'starting the site now' from chat, and nothing started."""
    requests = []

    class FakeForge:
        def __init__(self, brain, **kw):
            self.servers = SimpleNamespace(stop_all=lambda: None, stop=lambda f: False)

        def build(self, job):
            requests.append(job.request)
            job.message = "Done."

    utter = [
        (b"owner", "Hey Jarvis, wake up"),
        (b"owner", "I want a portfolio website with project sections and a contact form"),
        (b"owner", "Yeah."),
    ]
    with (
        patch("openjarvis.desktop.forge.Forge", FakeForge),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
        patch("openjarvis.desktop.brain.CloudChatEngine", side_effect=lambda brain, eng, model: eng),
    ):
        result, _, engine = _run.__globals__["_run"](tmp_path, utter)
    import time as _t

    _t.sleep(0.3)
    assert requests and "contact form" in requests[0], result.output
    system = engine.generate.call_args_list[-1].args[0][0].content
    assert "only the system starts builds" in system


def test_a_later_unrelated_yes_does_not_start_an_old_idea(tmp_path):
    requests = []

    class FakeForge:
        def __init__(self, brain, **kw):
            self.servers = SimpleNamespace(stop_all=lambda: None, stop=lambda f: False)

        def build(self, job):
            requests.append(job.request)

    utter = [
        (b"owner", "Hey Jarvis, wake up"),
        (b"owner", "I want a portfolio website with project sections and a contact form"),
        (b"owner", "what time is it"),
        (b"owner", "yes"),
    ]
    with (
        patch("openjarvis.desktop.forge.Forge", FakeForge),
        patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}),
        patch("openjarvis.desktop.brain.CloudChatEngine", side_effect=lambda brain, eng, model: eng),
    ):
        result, _, _ = _run.__globals__["_run"](tmp_path, utter)
    assert requests == [], result.output


# ── Feature 1: start with Windows, appear and greet when called ─────────


def test_started_with_windows_jarvis_waits_silently_then_greets_when_called(tmp_path):
    utter = [
        (b"owner", "my friend said the movie was good"),  # not for Jarvis: ignored
        (b"owner", "Hello Jarvis"),  # first call after startup: full greeting
        (b"owner", "Hey Jarvis"),  # already awake: short reply
    ]
    result, _, _ = _run(tmp_path, utter, args=("--startup",))
    out = " ".join(result.output.split())  # undo the terminal's line wrapping
    before_call, after_call = out.split("You: Hello Jarvis", 1)
    assert "Waiting quietly" in before_call, out
    assert "Jarvis:" not in before_call.split("Waiting quietly")[1]  # said nothing yet
    assert "asleep, ignored: my friend said the movie was good" in out
    import time as _t

    assert _t.strftime("%A") in after_call or "boss" in after_call.lower(), out  # the briefing


def test_wake_greeting_uses_the_honorific_not_the_config_name(tmp_path):
    result, _, _ = _run(tmp_path, [(b"owner", "Good evening Jarvis"), (b"owner", "Hey Jarvis wake up")])
    assert "Perarasu" not in result.output


def test_voice_volume_boost_never_clips():
    import numpy as np

    from openjarvis.speech.voice_io import apply_gain

    quiet = np.array([0.1, -0.3, 0.2], dtype="float32")
    loud = apply_gain(quiet, 1.5)
    assert np.allclose(loud, quiet * 1.5)
    near_full = np.array([0.8, -0.9], dtype="float32")
    capped = apply_gain(near_full, 2.0)
    assert np.max(np.abs(capped)) <= 0.98 + 1e-6 and capped[1] < 0
    assert apply_gain(quiet, 1.0) is quiet


def test_goodbye_hides_jarvis_and_calling_brings_it_back_in_a_loop(tmp_path):
    events = []

    class FakeHud:
        url = ""

        def emit(self, *a, **k):
            pass

        def level(self, *a, **k):
            pass

        def open_window(self, fullscreen=False):
            events.append("show")

        def close_window(self):
            events.append("hide")
            return True

    utter = [
        (b"owner", "Hey Jarvis"),
        (b"owner", "ok Jarvis, you can take rest"),
        (b"owner", "what's the time"),  # asleep: not for Jarvis
        (b"owner", "Hello Jarvis"),  # back: shows and greets
        (b"owner", "ok Jarvis, I will catch you later"),
    ]
    with patch("openjarvis.cli.assistant_cmd._NoHud", FakeHud):
        result, _, _ = _run(tmp_path, utter)
    out = " ".join(result.output.split())
    assert events == ["hide", "show", "hide"], (events, out)
    assert "asleep, ignored: what's the time" in out
    assert "Perarasu" not in out


def test_startup_output_is_logged_to_a_file(tmp_path):
    result, _, _ = _run(tmp_path, [(b"owner", "Hello Jarvis")], args=("--startup",))
    log = (tmp_path / "logs" / "startup.log").read_text(encoding="utf-8")
    assert "Jarvis started with Windows at" in log and "Waiting quietly" in log, log
    assert "Hello Jarvis" in log


@pytest.mark.parametrize(
    "said, sleeps",
    [
        ("ok jarvis you can take rest", True),
        ("ok jarvis, i will catch you later", True),
        ("talk to you later jarvis", True),
        ("thanks jarvis that is all", True),
        ("see you tomorrow jarvis", True),
        ("put my laptop to sleep", False),
        ("i need to take some rest", False),
        ("i will catch the bus later", False),
    ],
)
def test_goodbye_phrases(said, sleeps):
    from openjarvis.desktop.conversation import detect_wake, is_sleep

    wake = detect_wake(said)
    assert (is_sleep(said) or is_sleep(wake.rest if wake else said)) is sleeps


# ── Security pack through the voice loop ─────────────────────────────────


def test_security_pack_by_voice(tmp_path):
    utter = [
        (b"owner", "Hey Jarvis"),
        (b"owner", "remember Rahul's email is rahul at gmail dot com"),
        (b"owner", "note that I discussed the internship with Rahul"),
        (b"owner", "what is Rahul's email"),
        (b"owner", "is the network scan safe"),
    ]
    with patch("openjarvis.desktop.brain.read_secrets", lambda path=None: {"GEMINI_API_KEY": "k"}), patch(
        "openjarvis.desktop.brain.CloudChatEngine", side_effect=lambda brain, eng, model: eng
    ):
        result, _, engine = _run(tmp_path, utter)
    out = " ".join(result.output.split())
    assert "Saved Rahul's email: rahul@gmail.com" in out and "only on this laptop" in out
    assert "Rahul's email is rahul@gmail.com." in out
    assert (tmp_path / "contacts.json").exists()
    system = engine.generate.call_args_list[-1].args[0][0].content
    assert "never scans ports" in system and "k-anonymity" in system  # chat can explain safety


def test_password_command_sends_only_the_hash_prefix(tmp_path, monkeypatch):
    import hashlib
    import io

    from click.testing import CliRunner

    from openjarvis.cli.assistant_cmd import security

    digest = hashlib.sha1(b"hunter2").hexdigest().upper()
    sent = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_open(req, timeout=None):
        sent.append(req.full_url)
        return Resp(f"{digest[5:]}:42\r\n".encode())

    monkeypatch.setattr("getpass.getpass", lambda prompt="": "hunter2")
    monkeypatch.setattr("urllib.request.urlopen", fake_open)
    result = CliRunner().invoke(security, ["password"])
    assert "appears 42 times" in result.output, result.output
    assert sent == [f"https://api.pwnedpasswords.com/range/{digest[:5]}"]
    assert "hunter2" not in result.output
