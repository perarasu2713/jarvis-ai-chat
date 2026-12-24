# ruff: noqa: E501  (real transcripts are long)
"""Desktop control: routing, permissions, confirmations, actions, voice lock."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openjarvis.core.config import DesktopConfig
from openjarvis.desktop.assistant import DesktopAssistant
from openjarvis.desktop.models import Action, ActionError
from openjarvis.desktop.policy import DesktopPolicy
from openjarvis.desktop.router import parse_rules


class FakeBridge:
    """Records OS calls instead of making them."""

    def __init__(self, home: Path) -> None:
        self._home = home
        self.calls: list = []
        self.running = [(101, "chrome.exe"), (102, "notepad.exe"), (103, "Code.exe")]
        for name in ("Desktop", "Documents", "Downloads", "Pictures", "AppData"):
            (home / name).mkdir(parents=True, exist_ok=True)

    def home(self):
        return self._home

    def known_folder(self, key):
        return {
            "home": self._home,
            "desktop": self._home / "Desktop",
            "documents": self._home / "Documents",
            "downloads": self._home / "Downloads",
            "pictures": self._home / "Pictures",
            "screenshots": self._home / "Pictures" / "Screenshots",
        }.get(key, self._home / key.title())

    def startfile(self, target):
        self.calls.append(("startfile", target))

    def launch(self, exe, args=()):
        self.calls.append(("launch", exe, list(args)))

    def open_url(self, url, browser_exe=None):
        self.calls.append(("open_url", url, browser_exe))

    def which(self, name):
        return None

    def processes(self):
        return list(self.running)

    def terminate(self, pid):
        self.calls.append(("terminate", pid))

    def recycle(self, path):
        self.calls.append(("recycle", str(path)))
        trash = self._home / ".trash"
        trash.mkdir(exist_ok=True)
        path.rename(trash / path.name)

    def press_key(self, key, times=1):
        self.calls.append(("key", key, times))

    def lock(self):
        self.calls.append(("lock",))

    def sleep(self):
        self.calls.append(("sleep",))

    def shutdown(self, restart=False, delay=30):
        self.calls.append(("shutdown", restart, delay))

    def cancel_shutdown(self):
        self.calls.append(("cancel_shutdown",))

    def battery(self):
        return (76.0, True)

    def disk(self, path):
        return (120e9, 512e9)

    def screenshot(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"png")
        return path


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path):
    bridge = FakeBridge(tmp_path / "home")
    cfg = DesktopConfig()
    clock = Clock()
    typed = {"answer": True}
    log = tmp_path / "actions.jsonl"
    desk = DesktopAssistant(
        cfg,
        bridge=bridge,
        confirm_typed=lambda desc: typed["answer"],
        log_path=log,
        clock=clock,
    )
    return SimpleNamespace(
        desk=desk, bridge=bridge, cfg=cfg, clock=clock, typed=typed, log=log
    )


# ── routing ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("said", "name", "params"),
    [
        (
            "Hey Jarvis, open Visual Studio Code.",
            "open_app",
            {"app": "visual studio code"},
        ),
        ("Jarvis, open my OpenJarvis project.", "open_project", {}),
        (
            "Jarvis, create a folder named Java Practice on my Desktop.",
            "create_folder",
            {"name": "Java Practice", "location": "desktop"},
        ),
        (
            "Jarvis, open Chrome and search for Python tutorials.",
            "search_web",
            {"query": "python tutorials", "engine": "google", "browser": "chrome"},
        ),
        ("Jarvis, increase my system volume.", "volume", {"direction": "up"}),
        (
            "Jarvis, open my Downloads folder.",
            "open_location",
            {"location": "downloads"},
        ),
        ("Jarvis, find my resume PDF.", "find_files", {"query": "resume pdf"}),
        ("open youtube", "open_website", {"site": "youtube"}),
        ("Open Instagram.", "open_website", {"site": "instagram"}),
        (
            "play lofi music on youtube",
            "play_youtube",
            {"query": "lofi music"},
        ),
        ("open leetcode.com", "open_website", {"site": "leetcode.com"}),
        ("Jervis take a screenshot", "screenshot", {}),
        ("lock my computer", "lock_pc", {}),
        ("shut down the computer", "shutdown_pc", {}),
        ("volume down by 20", "volume", {"direction": "down", "steps": 10}),
        (
            "delete Java Practice from desktop",
            "delete_path",
            {"name": "Java Practice", "location": "desktop"},
        ),
        (
            "close the application I just opened",
            "close_app",
            {"app": "the application i just opened"},
        ),
        ("what's the time", "system_info", {"topic": "time"}),
        ("next song", "media", {"command": "next"}),
    ],
)
def test_router_maps_everyday_commands(said, name, params):
    intent = parse_rules(said)
    assert intent.kind == "action"
    assert intent.action.name == name
    assert intent.action.params == params


@pytest.mark.parametrize(
    ("said", "kind"),
    [
        ("Jarvis, emergency stop!", "emergency"),
        ("stop", "stop"),
        ("never mind", "stop"),
        ("yes", "yes"),
        ("go ahead", "yes"),
        ("no", "no"),
        ("resume", "resume"),
        ("What is Java?", "chat"),
        ("Explain the four pillars of OOP in Java", "chat"),
        ("download the latest report", "ask"),
    ],
)
def test_router_control_words_and_chat(said, kind):
    assert parse_rules(said).kind == kind


def test_create_file_with_described_content_asks_model_to_write_it():
    intent = parse_rules("Jarvis, create a text file containing my study plan.")
    assert intent.action.name == "create_file"
    assert intent.action.params["topic"] == "my study plan"
    assert "content" not in intent.action.params


# ── permissions ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "bad", ["..", "../x", "a/b", "C:\\Windows", "CON", "nul.txt", "a|b", ""]
)
def test_policy_rejects_unsafe_names(env, bad):
    with pytest.raises(ActionError):
        DesktopPolicy.clean_name(bad)


def test_policy_blocks_protected_and_outside_folders(env):
    policy = env.desk.policy
    home = env.bridge.home()
    with pytest.raises(ActionError):
        policy.check_path(home / "AppData" / "secrets")
    with pytest.raises(ActionError):
        policy.check_path(Path("/etc"))
    assert policy.check_path(home / "Desktop") == (home / "Desktop").resolve()


def test_extra_folders_are_allowed(tmp_path):
    bridge = FakeBridge(tmp_path / "home")
    extra = tmp_path / "D_drive" / "Study"
    extra.mkdir(parents=True)
    policy = DesktopPolicy(DesktopConfig(extra_folders=str(extra)), bridge)
    assert policy.check_path(extra / "notes") == (extra / "notes").resolve()


# ── safe actions run immediately and report real results ───────────────


def test_create_folder_on_desktop(env):
    reply = env.desk.handle(
        "Jarvis, create a folder named Java Practice on my Desktop."
    )
    assert reply.kind == "done", reply.text
    assert (env.bridge.home() / "Desktop" / "Java Practice").is_dir()
    entry = json.loads(env.log.read_text().splitlines()[-1])
    assert entry["action"] == "create_folder" and entry["ok"] is True


def test_create_file_never_overwrites_and_blocks_scripts(env):
    env.desk.handle("create file todo.txt with buy milk")
    env.desk.handle("create file todo.txt with call mom")
    desktop = env.bridge.home() / "Desktop"
    assert (desktop / "todo.txt").read_text() == "buy milk"
    assert (desktop / "todo (2).txt").read_text() == "call mom"
    reply = env.desk.handle("create file evil.bat with format c:")
    assert reply.kind == "error"
    assert not (desktop / "evil.bat").exists()


def test_create_file_topic_is_written_by_model(env):
    env.desk.generate = lambda prompt: "Monday: Java\nTuesday: DBMS"
    reply = env.desk.handle("create a text file containing my study plan")
    assert reply.kind == "done", reply.text
    path = env.bridge.home() / "Desktop" / "study plan.txt"
    assert path.read_text() == "Monday: Java\nTuesday: DBMS"


def test_websites_and_search(env):
    env.desk.handle("open youtube")
    env.desk.handle("Jarvis, open Chrome and search for Python tutorials")
    urls = [c[1] for c in env.bridge.calls if c[0] == "open_url"]
    assert urls[0] == "https://www.youtube.com"
    assert urls[1] == "https://www.google.com/search?q=python+tutorials"
    reply = env.desk.handle("open javascript:alert(1)")
    assert reply.kind == "error"


def test_open_app_and_close_the_one_just_opened(env):
    reply = env.desk.handle("open notepad")
    assert reply.kind == "done"
    assert ("startfile", "notepad.exe") in env.bridge.calls
    # Closing is polite (WM_CLOSE, apps still ask to save), so it runs directly.
    reply = env.desk.handle("close the application I just opened")
    assert reply.kind == "done", reply.text
    assert ("terminate", 102) in env.bridge.calls


def test_unknown_app_is_refused_not_guessed(env):
    reply = env.desk.handle("open diskpart")
    assert reply.kind == "error"
    assert not any(c[0] in {"startfile", "launch"} for c in env.bridge.calls)


def test_write_note_saves_file_and_opens_notepad(env):
    reply = env.desk.handle("open notepad and type: Hello world, this is my paragraph.")
    assert reply.kind == "done"
    launch = [c for c in env.bridge.calls if c[0] == "launch"][0]
    assert launch[1] == "notepad.exe"
    assert Path(launch[2][0]).read_text() == "Hello world, this is my paragraph"


def test_find_and_open_file(env):
    resume = env.bridge.home() / "Downloads" / "Mahisha_Resume.pdf"
    resume.write_bytes(b"%PDF")
    (env.bridge.home() / "Downloads" / "resume_notes.txt").write_text("x")
    reply = env.desk.handle("Jarvis, find my resume PDF")
    assert reply.kind == "done"
    assert "Mahisha_Resume.pdf" in reply.text
    reply = env.desk.handle("open it")
    assert ("startfile", str(resume)) in env.bridge.calls


def test_system_controls(env):
    env.desk.handle("increase the volume")
    env.desk.handle("mute")
    assert ("key", "volume_up", 5) in env.bridge.calls
    assert ("key", "volume_mute", 1) in env.bridge.calls
    assert "76 percent" in env.desk.handle("battery status").text


# ── confirmations ───────────────────────────────────────────────────────


def test_delete_asks_first_and_uses_recycle_bin(env):
    target = env.bridge.home() / "Desktop" / "old notes.txt"
    target.write_text("x")
    reply = env.desk.handle("delete old notes.txt")
    assert reply.kind == "confirm" and "Should I" in reply.text
    assert target.exists()
    assert env.desk.handle("no").text == "Okay, I won't."
    assert target.exists()
    env.desk.handle("delete old notes.txt")
    assert env.desk.handle("yes").kind == "done"
    assert not target.exists()
    assert any(c[0] == "recycle" for c in env.bridge.calls)


def test_confirmation_expires(env):
    env.desk.handle("lock my computer")
    env.clock.t += 31
    reply = env.desk.handle("yes")
    assert "timed out" in reply.text
    assert ("lock",) not in env.bridge.calls


def test_new_command_replaces_pending_question(env):
    env.desk.handle("lock my computer")
    env.desk.handle("open youtube")
    assert env.desk.handle("yes").kind == "chat"  # nothing pending: just conversation
    assert ("lock",) not in env.bridge.calls


def test_shutdown_needs_spoken_and_typed_yes(env):
    env.desk.handle("shut down my computer")
    env.typed["answer"] = False
    reply = env.desk.handle("yes")
    assert "keyboard" in reply.text
    assert not any(c[0] == "shutdown" for c in env.bridge.calls)
    env.typed["answer"] = True
    env.desk.handle("shut down my computer")
    assert env.desk.handle("yes").kind == "done"
    assert ("shutdown", False, 30) in env.bridge.calls


def test_always_confirm_can_raise_but_never_lower_risk(env):
    env.cfg.always_confirm = "open_website, shutdown_pc"
    desk = DesktopAssistant(env.cfg, bridge=env.bridge, clock=env.clock)
    assert desk.handle("open youtube").kind == "confirm"


# ── emergency stop ──────────────────────────────────────────────────────


def test_emergency_stop_pauses_until_resume(env):
    env.desk.handle("lock my computer")
    reply = env.desk.handle("Jarvis, emergency stop")
    assert reply.kind == "stopped"
    assert env.desk.handle("yes").kind == "chat"  # pending question was dropped: no action
    assert "paused" in env.desk.handle("open youtube").text
    assert not any(c[0] == "open_url" for c in env.bridge.calls)
    env.desk.handle("resume")
    assert env.desk.handle("open youtube").kind == "done"


# ── model fallback ──────────────────────────────────────────────────────


def test_model_fallback_is_validated(env):
    env.desk.generate = lambda prompt: (
        '{"action": "open_website", "params": {"site": "github"}}'
    )
    reply = env.desk.handle("navigate over to my code hosting site")
    assert reply.kind == "done"
    assert env.bridge.calls[-1][1] == "https://github.com"


def test_model_cannot_invent_actions(env):
    env.desk.generate = lambda prompt: (
        '{"action": "run_shell", "params": {"cmd": "del *"}}'
    )
    reply = env.desk.handle("download the latest report")
    assert reply.kind == "error"
    assert env.bridge.calls == []


def test_model_chosen_risky_action_still_asks(env):
    env.desk.generate = lambda prompt: '{"action": "lock_pc", "params": {}}'
    assert env.desk.handle("turn the screen into locked mode").kind == "confirm"


# ── voice lock ──────────────────────────────────────────────────────────


class FakeEmbedder:
    """Mahisha's recordings point one way, anyone else's another."""

    def __init__(self):
        rng = np.random.default_rng(0)
        self.me = rng.normal(size=192)
        self.other = rng.normal(size=192)
        self.rng = rng

    def embed(self, wav):
        base = self.me if wav.startswith(b"me") else self.other
        vec = base + self.rng.normal(scale=0.35, size=192)
        return vec / np.linalg.norm(vec)


def test_voice_lock_accepts_owner_and_rejects_others(tmp_path):
    from openjarvis.desktop.voiceprint import SpeakerVerifier

    verifier = SpeakerVerifier(tmp_path / "voiceprint.json", FakeEmbedder())
    assert verifier.verify(b"me").accepted is False  # nothing enrolled yet
    info = verifier.enroll([b"me1", b"me2", b"me3", b"me4", b"me5", b"me6"])
    assert 0.40 <= info["threshold"] <= 0.70
    assert verifier.verify(b"me-again").accepted
    assert not verifier.verify(b"someone else").accepted

    # Saved to disk and reloadable.
    reloaded = SpeakerVerifier(tmp_path / "voiceprint.json", verifier.embedder)
    assert reloaded.verify(b"me-later").accepted
    reloaded.delete()
    assert not reloaded.enrolled


def test_enrollment_needs_enough_samples(tmp_path):
    from openjarvis.desktop.voiceprint import SpeakerVerifier

    with pytest.raises(ValueError):
        SpeakerVerifier(tmp_path / "v.json", FakeEmbedder()).enroll([b"me1", b"me2"])


def test_wake_word_detection():
    from openjarvis.cli.assistant_cmd import _has_wake_word, _wake_words
    from openjarvis.core.config import JarvisConfig

    words = _wake_words(JarvisConfig())
    assert _has_wake_word("Hey Jarvis, open YouTube", words)
    assert _has_wake_word("Jervis open YouTube", words)
    assert not _has_wake_word("open youtube and then jarvis", words)
    assert not _has_wake_word("I told him about the movie", words)


def test_wake_word_alone_gets_a_prompt(env):
    assert env.desk.handle("Hey Jarvis.").text == "Yes?"


# ── Real transcripts from Mahisha's first hands-free test (2026-12-13) ────


@pytest.mark.parametrize(
    ("heard", "name", "params"),
    [
        ("Jarvis, OpenYouTube", "open_website", {"site": "youtube"}),
        ("Hey Jarvis, OpenYouTube for me", "open_website", {"site": "youtube"}),
        ("Jarvis Volume Up", "volume", {"direction": "up"}),
        ("Jarvis, VolumeUp", "volume", {"direction": "up"}),
        ("Hey Jarvis, watch the time right now", "system_info", {"topic": "time"}),
        ("Jarvis, LockMeComputed", "lock_pc", {}),
        ("Jarvis, OpenLingedIn.", "open_website", {"site": "linkedin"}),
        ("Jarvis, Open my Instagram", "open_website", {"site": "instagram"}),
        (
            "Jarvis, search for Python Tutorials in YouTube.",
            "search_web",
            {"query": "python tutorials", "engine": "youtube"},
        ),
        (
            "Jarvis, OpenYouTube and play some melodic songs",
            "play_youtube",
            {"query": "melodic songs"},
        ),
        (
            "Hey Jarvis, Open Notepad and write a simple Java program.",
            "write_note",
            {"topic": "a simple java program"},
        ),
        (
            "Jarvis, Open Notepad and write 5 lines about you",
            "write_note",
            {"topic": "5 lines about you"},
        ),
        (
            "Jarvis, open notepad and type hello everyone this is my note",
            "write_note",
            {"content": "hello everyone this is my note"},
        ),
        (
            "Hey Jarvis, create a folder named java in my desktop",
            "create_folder",
            {"name": "java", "location": "desktop"},
        ),
    ],
)
def test_real_transcripts(heard, name, params):
    intent = parse_rules(heard)
    assert intent.kind == "action", (heard, intent)
    assert intent.action.name == name
    assert intent.action.params == params


def test_volume_up_and_play_music_does_both(env):
    reply = env.desk.handle("Hey Jarvis, volume up and play some music in YouTube.")
    assert reply.kind == "done", reply.text
    assert ("key", "volume_up", 5) in env.bridge.calls
    assert env.bridge.calls[-1] == (
        "open_url",
        "https://www.youtube.com/results?search_query=trending+songs",
        None,
    )


def test_notepad_writes_generated_program(env):
    env.desk.generate = lambda prompt: "```java\npublic class Add {}\n```"
    reply = env.desk.handle("Hey Jarvis, Open Notepad and write a simple Java program.")
    assert reply.kind == "done", reply.text
    launch = [c for c in env.bridge.calls if c[0] == "launch"][0]
    assert Path(launch[2][0]).read_text() == "public class Add {}"


def test_unknown_command_never_pretends(env):
    env.desk.generate = lambda prompt: '{"action": "none"}'
    reply = env.desk.handle("Jarvis, download my college timetable")
    assert reply.kind == "error"
    assert reply.text.startswith("Sorry, I can't do that yet")


def test_unknown_app_name_is_reported(env):
    reply = env.desk.handle("Jarvis, open Zorblax")
    assert reply.kind == "error"
    assert "couldn't find an app called Zorblax" in reply.text.replace(
        "zorblax", "Zorblax"
    )


# ── Round 2: Mahisha's second test log + new abilities ───────────────────


@pytest.mark.parametrize(
    ("heard", "name", "params"),
    [
        (
            "Jarvis, Open Notepad, you should write a sample in Java program to add two numbers",
            "write_note",
            {"topic": "a sample in java program to add two numbers"},
        ),
        (
            "Jarvis, Open, Chrome, Search for Python Tutorials",
            "search_web",
            {"query": "python tutorials", "engine": "google", "browser": "chrome"},
        ),
        (
            "Jarvis, open VS Code and open Java Practice folder",
            "open_in_app",
            {"target": "java practice", "app": "vs code"},
        ),
        (
            "Jarvis, open java practice in VS Code",
            "open_in_app",
            {"target": "java practice", "app": "vs code"},
        ),
        (
            "Jarvis, open YouTube and play Believer by Imagine Dragons",
            "play_youtube",
            {"query": "believer by imagine dragons"},
        ),
        (
            "Jarvis, play Interstellar trailer",
            "play_youtube",
            {"query": "interstellar trailer"},
        ),
        (
            "Jarvis, play Shape of You on Spotify",
            "play_spotify",
            {"query": "shape of you"},
        ),
        ("Jarvis, open Discord", "open_app", {"app": "discord"}),
    ],
)
def test_round2_transcripts(heard, name, params):
    intent = parse_rules(heard)
    assert intent.kind == "action", (heard, intent)
    assert (intent.action.name, intent.action.params) == (name, params)


@pytest.mark.parametrize(
    "answer",
    [
        "No",
        "Snow",
        "You should not lock my computer, Jarvis.",
        "Jarvis, don't block my computer.",
        "no don't do that",
    ],
)
def test_natural_no_cancels(env, answer):
    env.desk.handle("lock my computer")
    reply = env.desk.handle(answer)
    assert reply.text == "Okay, I won't."
    assert ("lock",) not in env.bridge.calls


@pytest.mark.parametrize(
    "answer", ["Yes, do it.", "yeah go ahead", "Jarvis, yes do it", "ok"]
)
def test_natural_yes_confirms(env, answer):
    env.desk.handle("lock my computer")
    assert env.desk.handle(answer).kind == "done"
    assert ("lock",) in env.bridge.calls


def test_confirmation_prompt_tells_what_to_say(env):
    assert '"yes, do it"' in env.desk.handle("lock my computer").text


def test_play_youtube_opens_the_first_video(env):
    env.bridge.fetch_text = lambda url: (
        'xx "videoId":"dQw4w9WgXcQ" yy "videoId":"zzzzzzzzzzz"'
    )
    reply = env.desk.handle("Jarvis, play never gonna give you up")
    assert reply.text == "Playing never gonna give you up on YouTube."
    assert env.bridge.calls[-1][1] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_play_youtube_falls_back_to_results_when_offline(env):
    def offline(url):
        raise OSError("no internet")

    env.bridge.fetch_text = offline
    reply = env.desk.handle("Jarvis, play lofi beats")
    assert reply.kind == "done"
    assert (
        env.bridge.calls[-1][1]
        == "https://www.youtube.com/results?search_query=lofi+beats"
    )


def test_any_installed_app_opens_from_start_menu(env):
    env.bridge.start_apps = lambda: [
        ("Discord", "com.squirrel.Discord.Discord"),
        ("Spotify Music", "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"),
        ("Registry Editor", "Microsoft.Windows.RegEdit"),
        ("Uninstall Zoom", "zoom.uninstall"),
    ]
    env.bridge.launch_start_app = lambda app_id: env.bridge.calls.append(
        ("start_app", app_id)
    )
    assert env.desk.handle("Jarvis, open Discord").text == "Opening Discord."
    assert ("start_app", "com.squirrel.Discord.Discord") in env.bridge.calls
    # System tools and uninstallers are never launched by voice.
    assert env.desk.handle("Jarvis, open Registry Editor").kind == "error"
    assert env.desk.handle("Jarvis, open uninstall zoom").kind == "error"
    assert not any(
        c == ("start_app", "Microsoft.Windows.RegEdit") for c in env.bridge.calls
    )


def test_close_start_menu_app_by_process_name(env):
    env.bridge.running.append((200, "Discord.exe"))
    env.desk.handle("close discord")
    env.desk.handle("yes, do it")
    assert ("terminate", 200) in env.bridge.calls


def test_open_folder_in_vs_code(tmp_path):
    bridge = FakeBridge(tmp_path / "home")
    folder = bridge.home() / "Desktop" / "Java Practice"
    folder.mkdir()
    exe = tmp_path / "Code.exe"
    exe.write_text("")
    cfg = DesktopConfig(apps={"vs code": str(exe)})
    desk = DesktopAssistant(cfg, bridge=bridge)
    reply = desk.handle("Jarvis, open VS Code and open Java Practice folder")
    assert reply.text == "Opening Java Practice in VS Code.", reply.text
    assert bridge.calls[-1] == ("launch", str(exe), [str(folder.resolve())])


def test_open_folder_by_fuzzy_name(env):
    folder = env.bridge.home() / "Documents" / "college" / "DBMS_Notes"
    folder.mkdir(parents=True)
    reply = env.desk.handle("open dbms notes folder")
    assert reply.kind == "done", reply.text
    assert ("startfile", str(folder)) in env.bridge.calls


# ── Round 3: Mahisha's third test log ────────────────────────────────────


@pytest.mark.parametrize(
    ("heard", "name", "params"),
    [
        (
            "Jarvis open vs core and open Java folder each edit",
            "open_in_app",
            {"target": "java", "app": "vs code"},
        ),
        (
            "Jarvis a open vscore and inside it open Java folder you have created earlier",
            "open_in_app",
            {"target": "java", "app": "vs code"},
        ),
        (
            "Jarvis, Open VS Code and Open Java Folders",
            "open_in_app",
            {"target": "java", "app": "vs code"},
        ),
        ("Jarvis opens Spotify and play music", "play_spotify", {}),
        ("Jarvis locked my computer", "lock_pc", {}),
        (
            "Jarvis open YouTube and on don't stay Tyler",
            "play_youtube",
            {"query": "don't stay tyler"},
        ),
        ("open youtube and play", "open_website", {"site": "youtube"}),
        (
            "open youtube and play believer from Imagine Dragons",
            "play_youtube",
            {"query": "believer from imagine dragons"},
        ),
        (
            "Jarvis open java folder in vs code",
            "open_in_app",
            {"target": "java", "app": "vs code"},
        ),
    ],
)
def test_round3_transcripts(heard, name, params):
    intent = parse_rules(heard)
    assert intent.kind == "action", (heard, intent)
    assert (intent.action.name, intent.action.params) == (name, params)


def test_vs_code_opens_the_java_folder_from_desktop(tmp_path):
    bridge = FakeBridge(tmp_path / "home")
    folder = bridge.home() / "Desktop" / "java"
    folder.mkdir()
    exe = tmp_path / "Code.exe"
    exe.write_text("")
    desk = DesktopAssistant(DesktopConfig(apps={"vs code": str(exe)}), bridge=bridge)
    reply = desk.handle(
        "Jarvis a open vscore and inside it open Java folder you have created earlier"
    )
    assert reply.kind == "done", reply.text
    assert bridge.calls[-1] == ("launch", str(exe), [str(folder.resolve())])


def test_unclear_command_is_interpreted_by_the_model(env):
    env.desk.generate = lambda prompt: (
        '{"action": "volume", "params": {"direction": "up"}}'
    )
    reply = env.desk.handle(
        "Jarvis, the music is too soft, make it louder on the computer"
    )
    assert reply.kind == "done", reply.text
    assert ("key", "volume_up", 5) in env.bridge.calls


def test_unclear_name_asks_again_instead_of_config_lecture(env):
    env.desk.generate = lambda prompt: '{"action": "none"}'
    reply = env.desk.handle("Jarvis open the zorblax and flim")
    assert reply.kind == "error"
    assert "say it again" in reply.text


def test_spotify_open_and_play_presses_play(env, monkeypatch):
    import openjarvis.desktop.controller as ctl

    monkeypatch.setattr(ctl.time, "sleep", lambda s: None)
    env.bridge.running.append((300, "Spotify.exe"))
    reply = env.desk.handle("Jarvis opens Spotify and play music")
    assert reply.text == "Opening Spotify and pressing play."
    assert ("key", "play_pause", 1) in env.bridge.calls


# ── Round 4: Mahisha's fourth test log ───────────────────────────────────


@pytest.mark.parametrize(
    ("heard", "name", "params"),
    [
        ("Jarvis opens fortify and plays some music", "play_spotify", {}),
        ("Jarvis opens Spotify and plays some music", "play_spotify", {}),
        (
            "Jarvis reduce the volume to 40% each",
            "volume",
            {"direction": "set", "level": 40},
        ),
        (
            "Jarvis are completely reduce the volume",
            "volume",
            {"direction": "set", "level": 0},
        ),
        ("Jarvis make the volume full", "volume", {"direction": "set", "level": 100}),
        ("Jarvis close YouTube", "close_app", {"app": "youtube"}),
        (
            "Jarvis, see carefully, YouTube is running. Close it.",
            "close_app",
            {"app": "youtube"},
        ),
    ],
)
def test_round4_transcripts(heard, name, params):
    intent = parse_rules(heard)
    assert intent.kind == "action", (heard, intent)
    assert (intent.action.name, intent.action.params) == (name, params)


def test_volume_to_exact_level(env):
    env.desk.handle("Jarvis reduce the volume to 40%")
    assert env.bridge.calls[-2:] == [
        ("key", "volume_down", 50),
        ("key", "volume_up", 20),
    ]


def test_close_youtube_closes_the_browser_tab(env):
    env.bridge.close_tab = lambda word: (
        env.bridge.calls.append(("close_tab", word)) or 1
    )
    reply = env.desk.handle("Jarvis close YouTube")
    assert reply.text == "Closed the YouTube tab."
    assert ("close_tab", "YouTube") in env.bridge.calls
    assert not any(c[0] == "terminate" for c in env.bridge.calls)


def test_close_it_after_playing_a_video(env):
    env.bridge.close_tab = lambda word: (
        env.bridge.calls.append(("close_tab", word)) or 1
    )
    env.desk.handle("Jarvis play believer")
    env.desk.handle("Jarvis close it")
    assert ("close_tab", "YouTube") in env.bridge.calls


def test_close_tab_explains_when_not_visible(env):
    env.bridge.close_tab = lambda word: 0
    reply = env.desk.handle("Jarvis close YouTube")
    assert reply.kind == "error"
    assert "tab showing in the browser" in reply.text


@pytest.mark.parametrize(
    ("heard", "site"),
    [
        ("Jarvis open some online compiler and write a Java coordinate", "java compiler"),
        (
            "Jarvis open online compiler and write a python program to reverse a string",
            "python compiler",
        ),
        ("write a c++ program for bubble sort in an online compiler and run it", "c++ compiler"),
    ],
)
def test_online_compiler_is_a_web_task_that_types_and_runs(heard, site):
    intent = parse_rules(heard)
    assert intent.kind == "action" and intent.action.name == "web_task", intent
    assert intent.action.params["site"] == site
    assert "press Run" in intent.action.params["goal"]


# ── Round 5: new system controls ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("heard", "name", "params"),
    [
        ("Jarvis show desktop", "window", {"command": "show_desktop"}),
        ("Jarvis switch window", "window", {"command": "switch"}),
        ("Jarvis snap left", "window", {"command": "snap_left"}),
        (
            "Jarvis set brightness to 60",
            "brightness",
            {"direction": "set", "level": 60},
        ),
        ("Jarvis make the screen brighter", "brightness", {"direction": "up"}),
        ("Jarvis open wifi settings", "open_settings", {"page": "wifi"}),
        ("Jarvis open settings", "open_settings", {"page": "settings"}),
        ("Jarvis how is my PC", "system_info", {"topic": "status"}),
        (
            "Jarvis open vs code and create a folder inside it write a java code inside it",
            "create_code_project",
            {"topic": "a simple java program", "language": "java"},
        ),
    ],
)
def test_round5_commands(heard, name, params):
    intent = parse_rules(heard)
    assert intent.kind == "action", (heard, intent)
    assert (intent.action.name, intent.action.params) == (name, params)


def test_window_and_settings_and_status(env):
    env.bridge.hotkey = lambda keys: env.bridge.calls.append(("hotkey", tuple(keys)))
    env.bridge.usage = lambda: (23.0, 61.0)
    env.desk.handle("Jarvis show desktop")
    assert ("hotkey", (0x5B, 0x44)) in env.bridge.calls
    env.desk.handle("Jarvis open bluetooth settings")
    assert ("startfile", "ms-settings:bluetooth") in env.bridge.calls
    assert (
        env.desk.handle("Jarvis how is my PC").text
        == "CPU is at 23 percent and memory at 61 percent."
    )


def test_brightness_steps_and_levels(env):
    levels = []
    env.bridge.get_brightness = lambda: 50
    env.bridge.set_brightness = lambda level: levels.append(level)
    env.desk.handle("Jarvis make the screen brighter")
    env.desk.handle("Jarvis set brightness to 130")
    assert levels == [70, 100]


def test_brightness_on_external_monitor_explains(env):
    env.bridge.get_brightness = lambda: None
    reply = env.desk.handle("Jarvis increase brightness")
    assert reply.kind == "error"
    assert "laptop displays" in reply.text


# ── Round 6: one command must give ONE correct outcome ───────────────────


@pytest.mark.parametrize(
    ("heard", "name", "params"),
    [
        (
            "Jarvis open vs code and create a file inside it",
            "create_file",
            {"name": "new file", "location": "desktop", "open_with": "vs code"},
        ),
        (
            "Jarvis open Chrome and search for some movies",
            "search_web",
            {"query": "some movies", "engine": "google", "browser": "chrome"},
        ),
        (
            "Jarvis open downloads and search for access resume",
            "find_files",
            {"query": "access resume", "location": "downloads"},
        ),
        (
            "Jarvis open downloads and open my resume",
            "open_file",
            {"query": "resume", "location": "downloads"},
        ),
        (
            "open chargivity and ask for some tutorials",
            "ask_ai",
            {"question": "some tutorials", "service": "chatgpt"},
        ),
        (
            "Jarvis ask ChatGPT how to reverse a linked list",
            "ask_ai",
            {"question": "how to reverse a linked list", "service": "chatgpt"},
        ),
        (
            "open my github and search for new road drive AI repository",
            "open_github",
            {"repo": "new road drive ai"},
        ),
        ("Jarvis open my portfolio repository", "open_github", {"repo": "portfolio"}),
        ("Jarvis create a new repository", "open_github", {"page": "new"}),
    ],
)
def test_round6_one_command_one_action(heard, name, params):
    intent = parse_rules(heard)
    assert intent.kind == "action", (heard, intent)
    assert (intent.action.name, intent.action.params) == (name, params)


def test_resume_document_beats_zip_with_same_name(env):
    downloads = env.bridge.home() / "Downloads"
    (downloads / "ResumeAI_phone_upload_fix2.zip").write_bytes(b"zip")
    resume = downloads / "Mahisha_Resume.pdf"
    resume.write_bytes(b"%PDF")
    import os

    os.utime(resume, (1, 1))  # older than the zip: type must still win
    env.desk.handle("Jarvis open downloads and open my resume")
    assert ("startfile", str(resume)) in env.bridge.calls


def test_extra_misheard_word_still_finds_the_file(env):
    resume = env.bridge.home() / "Downloads" / "Mahisha_Resume.pdf"
    resume.write_bytes(b"%PDF")
    reply = env.desk.handle("Jarvis open downloads and search for access resume")
    assert reply.kind == "done", reply.text
    assert "Mahisha_Resume.pdf" in reply.text


def test_github_misheard_repo_opens_the_real_one(env):
    import json as _json

    env.cfg.github_user = "perarasu2713"
    env.bridge.fetch_text = lambda url: _json.dumps(
        [{"name": "NeuroDrive-AI"}, {"name": "ResumeAI"}, {"name": "portfolio"}]
    )
    reply = env.desk.handle(
        "open my github and search for new road drive AI repository"
    )
    assert reply.text == "Opening your NeuroDrive-AI repository."
    assert env.bridge.calls[-1][1] == "https://github.com/perarasu2713/NeuroDrive-AI"


def test_ask_chatgpt_prefills_the_question(env):
    env.desk.handle("open chargivity and ask for some tutorials")
    assert env.bridge.calls[-1][1] == "https://chatgpt.com/?q=some+tutorials"


def test_vs_code_new_file_opens_in_vs_code(tmp_path):
    bridge = FakeBridge(tmp_path / "home")
    exe = tmp_path / "Code.exe"
    exe.write_text("")
    desk = DesktopAssistant(DesktopConfig(apps={"vs code": str(exe)}), bridge=bridge)
    reply = desk.handle("Jarvis open vs code and create a file inside it")
    assert "opened it in VS Code" in reply.text, reply.text
    launch = bridge.calls[-1]
    assert launch[1] == str(exe) and launch[2][0].endswith("new file.txt")


# ── Round 7: Mahisha's hologram test log ─────────────────────────────────


@pytest.mark.parametrize(
    ("heard", "name", "params"),
    [
        ("Open Downloads. Open May Receiving.", "open_file", {"query": "resume", "location": "downloads"}),
        ("open downloads and open intern resume", "open_file", {"query": "intern resume", "location": "downloads"}),
        (
            "Jarvis open vs code and create a file inside it and write a Java code inside it",
            "create_file",
            {"name": "Main.java", "location": "desktop", "open_with": "vs code", "topic": "a java code"},
        ),
        ("Jarvis opens Spotify and play a song", "play_spotify", {}),
        ("Jarvis play Spotify", "play_spotify", {}),
        ("Jarvis play some songs on Spotify", "play_spotify", {}),
    ],
)
def test_round7_one_command_one_outcome(heard, name, params):
    intent = parse_rules(heard)
    assert intent.kind == "action", intent
    assert intent.action.name == name
    assert intent.action.params == params


def test_round7_separate_sentences_stay_separate_when_not_commands():
    intent = parse_rules("See carefully, YouTube is running. Close it.")
    assert intent.action.name == "close_app"
    assert intent.action.params == {"app": "youtube"}


def test_round7_planner_file_then_open_becomes_one_file_in_vs_code():
    from openjarvis.desktop.planner import repair

    steps = repair(
        [Action("create_file", {"name": "java_program.java"}), Action("open_file", {"query": "java_program.java"})]
    )
    assert len(steps) == 1
    assert steps[0].name == "create_file"
    assert steps[0].params["open_with"] == "vs code"


def test_round7_java_file_written_by_model_and_opened_in_vs_code(env, monkeypatch):
    prompts = []
    env.desk.generate = lambda prompt: prompts.append(prompt) or "```java\npublic class Main {}\n```"
    monkeypatch.setattr(env.desk.controller, "resolve_exe", lambda key: "code.exe")
    reply = env.desk.handle("Jarvis open vs code and create a file inside it and write a Java code inside it")
    path = env.bridge.home() / "Desktop" / "Main.java"
    assert path.read_text(encoding="utf-8") == "public class Main {}"
    assert "named Main" in prompts[0]
    assert ("launch", "code.exe", [str(path)]) in env.bridge.calls or any(
        c[0] == "launch" and str(path) in str(c) for c in env.bridge.calls
    )
    assert "opened it in" in reply.text


def test_round7_resume_in_downloads_opens_document(env):
    downloads = env.bridge.home() / "Downloads"
    (downloads / "Mahisha_Resume.pdf").write_text("x")
    (downloads / "resume_templates.zip").write_text("x")
    reply = env.desk.handle("Open Downloads. Open May Receiving.")
    assert reply.kind != "error", reply.text
    assert any("Mahisha_Resume.pdf" in str(c) for c in env.bridge.calls)


def test_round7_spotify_cold_start_waits_then_presses_play(env, monkeypatch):
    import openjarvis.desktop.controller as ctl

    monkeypatch.setattr(ctl.time, "sleep", lambda s: None)
    ticks = iter(range(0, 1000))
    monkeypatch.setattr(ctl.time, "monotonic", lambda: next(ticks) * 0.5)
    checks = {"n": 0}
    real = env.bridge.processes

    def processes():
        checks["n"] += 1
        if checks["n"] > 6:  # Spotify appears after a few seconds
            return real() + [(300, "Spotify.exe")]
        return real()

    env.bridge.processes = processes
    reply = env.desk.handle("Jarvis opens Spotify and play a song")
    assert reply.text == "Opening Spotify and pressing play."
    assert ("key", "play_pause", 1) in env.bridge.calls


def test_open_file_never_opens_a_half_match(env):
    (env.bridge.home() / "Documents" / "Computer Vision notes.pdf").write_bytes(b"%PDF")
    reply = env.desk.handle("Jarvis open computer networks pdf")
    assert ("startfile",) not in [c[:1] for c in env.bridge.calls if c and c[0] == "startfile"]
    assert "couldn't find" in reply.text.lower(), reply.text
    assert "Computer Vision notes" in reply.text


def test_open_file_prefers_the_file_matching_every_word(env):
    docs = env.bridge.home() / "Documents"
    (docs / "Computer Vision.pdf").write_bytes(b"%PDF")
    (docs / "Computer Networks unit 2.pdf").write_bytes(b"%PDF")
    reply = env.desk.handle("Jarvis open computer networks pdf")
    assert "Computer Networks unit 2.pdf" in reply.text, reply.text


@pytest.mark.parametrize(
    ("heard", "kind", "state"),
    [
        ("Jarvis turn on bluetooth", "bluetooth", "on"),
        ("switch off the wifi", "wifi", "off"),
        ("Jarvis disable wi-fi", "wifi", "off"),
    ],
)
def test_bluetooth_and_wifi_are_real_switches(heard, kind, state):
    intent = parse_rules(heard)
    assert intent.action.name == "radio", intent
    assert intent.action.params == {"kind": kind, "state": state}


def test_radio_reports_only_what_windows_confirms(env):
    env.bridge.set_radio = lambda kind, on: "On"
    assert env.desk.handle("Jarvis turn on bluetooth").text == "Bluetooth is on."
    env.bridge.set_radio = lambda kind, on: "Off"  # Windows refused
    reply = env.desk.handle("Jarvis turn on bluetooth")
    assert "didn't let me" in reply.text


@pytest.mark.parametrize(
    "heard",
    ["how's my whole system running", "Jarvis how is my laptop doing", "check system health"],
)
def test_system_health_questions_read_real_numbers(heard):
    intent = parse_rules(heard)
    assert intent.action.name == "system_info", intent
    assert intent.action.params["topic"] == "status,battery,disk"


@pytest.mark.parametrize(
    "heard",
    ["write a python code opening vs code", "write a java program and open it in vs code"],
)
def test_code_then_open_in_vs_code(heard):
    intent = parse_rules(heard)
    assert intent.action.name == "create_file", intent
    assert intent.action.params["open_with"] == "vs code"


# ── Stage 14: fixes from the live log ────────────────────────────────────


def test_answer_to_which_website_is_joined_to_the_request(env):
    reply = env.desk.handle("Jarvis order a biryani for me right now")
    assert reply.kind == "info" and "Swiggy or Zomato" in reply.text
    reply = env.desk.handle("Swiggy.")
    assert reply.kind == "task", reply
    assert "biryani" in reply.text.lower() and "swiggy" in reply.text.lower()


def test_misheard_swiggy_and_sizes_are_fixed():
    assert parse_rules("opens wiki and order a biryani for me").action.params.get("site") == "swiggy"
    from openjarvis.desktop.router import normalize

    assert normalize("Double Excel.") == "xxl"


def test_no_followed_by_a_real_request_is_the_request():
    intent = parse_rules(
        "No, no, no. Search for XXL shirt and order it for me from Amazon."
    )
    assert intent.action.name == "web_task"
    assert intent.action.params["site"] == "amazon"
    assert parse_rules("no").kind == "no"


def test_github_repo_with_a_name_is_prefilled(env):
    intent = parse_rules("open my github and create a new repository named python flow")
    assert intent.action.params == {"page": "new", "repo": "python-flow"}
    reply = env.desk.handle("open my github and create a new repository named python flow")
    assert "github.com/new?name=python-flow" in env.bridge.calls[-1][1]
    assert "press Create repository" in reply.text


def test_folder_in_a_named_place_and_misheard_name(env):
    (env.bridge.home() / "Desktop" / "Flutter Projects").mkdir(parents=True)
    reply = env.desk.handle("in my desktop open plutter projects folder")
    assert reply.kind == "done", reply.text
    assert "Flutter Projects" in reply.text


def test_open_file_needs_every_word(env):
    (env.bridge.home() / "Desktop" / "Infosys Questions (Day-2).pdf").write_bytes(b"%PDF")
    reply = env.desk.handle("Jarvis in my desktop open java day 2 pdf")
    assert "couldn't find" in reply.text.lower(), reply.text


def test_search_and_tell_me_is_answered_not_opened():
    intent = parse_rules("search and tell me the avengers doomsday release date")
    assert intent.kind == "chat"


def test_optimize_cpu_lists_heavy_apps():
    assert parse_rules("Can you optimize my CPU usage?").action.params == {"topic": "top"}


def test_compiler_from_the_planner_becomes_a_typed_web_task(env):
    reply = env.desk._handle_action(
        Action("write_code_online", {"topic": "reverse a string", "language": "python"}),
        "reverse a string in an online compiler",
    )
    assert reply.kind == "task"
    assert reply.action.params["site"] == "python compiler"


def test_todo_and_briefing_voice_commands(env, tmp_path):
    from openjarvis.desktop.today import TodoList

    env.desk.controller.todo = TodoList(tmp_path / "t.json")
    assert "Added finish the DBMS record" in env.desk.handle("add finish the DBMS record to my tasks").text
    assert "finish the DBMS record" in env.desk.handle("what's on my list").text
    assert "Marked" in env.desk.handle("mark dbms record as done").text
    env.desk.controller.briefing_provider = lambda: "Hello boss. Briefing."
    assert env.desk.handle("brief me").text == "Hello boss. Briefing."


def test_camera_question_and_follow_up(env):
    class FakeVision:
        def __init__(self):
            self.asked = []

        def identify(self, question=""):
            return "That's a ripe mango."

        def ask(self, question):
            self.asked.append(question)
            return "You can eat it fresh or make juice."

        def recent(self):
            return True

    env.desk.controller.vision = FakeVision()
    assert env.desk.handle("Jarvis, what am I holding?").text == "That's a ripe mango."
    reply = env.desk.handle("how can I eat it?")
    assert reply.text == "You can eat it fresh or make juice."
    assert env.desk.controller.vision.asked == ["how can I eat it?"]


def test_camera_without_setup_says_how_to_install(env):
    reply = env.desk.handle("what is this")
    assert "opencv-python" in reply.text


# ── Stage 15: fixes from the live log ────────────────────────────────────


@pytest.mark.parametrize(
    "heard",
    ["Can you see the object in my hand?", "There's this object in my hand.", "what am I holding"],
)
def test_hand_questions_look_through_the_camera(heard):
    assert parse_rules(heard).action.name == "vision"


@pytest.mark.parametrize(
    ("heard", "op"),
    [
        ("So Jarvis, add the DBMS task, my task", "add"),
        ("what are the tasks are left today to complete", "list"),
        ("Sometime before I have told you to add ABMS task, is that pending or completed.", "list"),
    ],
)
def test_task_list_phrasings(heard, op):
    intent = parse_rules(heard)
    assert intent.action.name == "todo" and intent.action.params["op"] == op


def test_system_status_reports_everything():
    assert parse_rules("Check my system status and update me.").action.params["topic"] == "status,battery,disk"


def test_task_list_says_what_is_done_today(env, tmp_path):
    from openjarvis.desktop.today import TodoList

    env.desk.controller.todo = TodoList(tmp_path / "t.json")
    env.desk.handle("add DBMS record to my tasks")
    env.desk.handle("mark DBMS record as done")
    reply = env.desk.handle("is my DBMS task pending or completed")
    assert "Done today: DBMS record" in reply.text, reply.text
