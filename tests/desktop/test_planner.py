# ruff: noqa: E501
"""AI planner: complex requests become validated steps; simple ones stay on rules."""

from __future__ import annotations

import json

import pytest

from openjarvis.core.config import DesktopConfig
from openjarvis.desktop.assistant import DesktopAssistant
from openjarvis.desktop.planner import build_prompt, plan
from tests.desktop.test_desktop import FakeBridge


class FakePlanner:
    """Stands in for Qwen in JSON mode: returns canned plans, records calls."""

    def __init__(self, plans):
        self.plans = plans
        self.calls = []

    def __call__(self, prompt):
        request = prompt.rsplit('Request: "', 1)[1].split('"\nJSON:')[0]
        self.calls.append(request)
        for key, steps in self.plans.items():
            if key in request:
                return json.dumps({"steps": steps})
        return json.dumps({"steps": []})


@pytest.fixture
def desk(tmp_path):
    bridge = FakeBridge(tmp_path / "home")
    exe = tmp_path / "Code.exe"
    exe.write_text("")
    cfg = DesktopConfig(apps={"vs code": str(exe)}, github_user="perarasu2713")
    planner = FakePlanner({})
    d = DesktopAssistant(
        cfg,
        bridge=bridge,
        generate=lambda prompt: (
            "public class Main { public static void main(String[] a) {} }"
        ),
        generate_json=planner,
    )
    d.fake_planner = planner
    d.exe = exe
    return d


def test_prompt_contains_catalog_and_request():
    prompt = build_prompt('open github and "portfolio"')
    assert "open_github(repo?, page?)" in prompt
    assert "Request: \"open github and 'portfolio'\"" in prompt


def test_plan_drops_actions_outside_the_catalog():
    reply = json.dumps(
        {
            "steps": [
                {"action": "run_powershell", "params": {"cmd": "rm -r C:"}},
                {"action": "open_website", "params": {"site": "youtube"}},
            ]
        }
    )
    steps = plan("x", lambda p: reply)
    assert [(s.name, s.params) for s in steps] == [
        ("open_website", {"site": "youtube"})
    ]


def test_plan_only_invalid_actions_is_a_failure():
    reply = json.dumps({"steps": [{"action": "format_disk", "params": {}}]})
    assert plan("x", lambda p: reply) is None


def test_plan_handles_garbage():
    assert plan("x", lambda p: "I think you should open youtube") is None


def test_simple_commands_never_call_the_planner(desk):
    for said in [
        "Jarvis, open YouTube",
        "Jarvis set the volume to 30%",
        "Jarvis play believer",
    ]:
        desk.handle(said)
    assert desk.fake_planner.calls == []


def test_vs_code_folder_and_program_becomes_one_code_project(desk):
    desk.fake_planner.plans = {
        "vs code": [
            {
                "action": "create_code_project",
                "params": {"topic": "a simple java program", "language": "java"},
            }
        ]
    }
    reply = desk.handle(
        "Jarvis open vs code and create a new folder inside it and write a small program"
    )
    assert reply.kind == "done", reply.text
    launch = [c for c in desk.bridge.calls if c[0] == "launch"][-1]
    folder, source = launch[2]
    assert source.endswith("Main.java")
    assert "public class Main" in open(source).read()
    assert "Simple Java" not in folder  # skip words dropped from the name
    assert "opened it in VS Code" in reply.text


def test_github_repository_by_name(desk):
    desk.fake_planner.plans = {
        "portfolio": [{"action": "open_github", "params": {"repo": "portfolio"}}]
    }
    reply = desk.handle("Jarvis open GitHub and open my portfolio repository")
    assert reply.kind == "done", reply.text
    assert (
        desk.bridge.calls[-1][1]
        == "https://github.com/perarasu2713?tab=repositories&q=portfolio"
    )


def test_github_new_repository(desk):
    desk.fake_planner.plans = {
        "new repository": [{"action": "open_github", "params": {"page": "new"}}]
    }
    desk.handle("Jarvis, Open, GitHub and create a new repository.")
    assert desk.bridge.calls[-1][1] == "https://github.com/new"


def test_search_and_tell_me(desk):
    desk.fake_planner.plans = {
        "release date": [
            {
                "action": "search_web",
                "params": {"query": "avengers doomsday release date"},
            }
        ]
    }
    desk.handle("search google and tell me the release date of avengers doomsday")
    assert (
        desk.bridge.calls[-1][1]
        == "https://www.google.com/search?q=avengers+doomsday+release+date"
    )


def test_rule_failure_is_retried_with_the_planner(desk, monkeypatch):
    import openjarvis.desktop.controller as ctl

    monkeypatch.setattr(ctl.time, "sleep", lambda s: None)
    desk.bridge.running.append((300, "Spotify.exe"))
    desk.fake_planner.plans = {"spotify": [{"action": "play_spotify", "params": {}}]}
    reply = desk.handle("Jarvis opens Spotify play a music")
    assert reply.text == "Opening Spotify and pressing play.", reply.text


def test_misheard_cloud_is_retried(desk):
    desk.fake_planner.plans = {
        "cloud": [{"action": "open_website", "params": {"site": "claude"}}]
    }
    reply = desk.handle("Jarvis Open Cloud")
    assert reply.text == "Opening Claude."


def test_planner_says_conversation_means_chat(desk):
    reply = desk.handle("Jarvis, when is the release date of Avengers Doomsday?")
    assert reply.kind == "chat"


def test_planned_risky_step_still_asks(desk):
    desk.fake_planner.plans = {
        "lock": [
            {"action": "volume", "params": {"direction": "mute"}},
            {"action": "lock_pc", "params": {}},
        ]
    }
    reply = desk.handle("Jarvis mute everything and then lock the computer")
    assert reply.kind == "confirm"
    assert ("lock",) not in desk.bridge.calls
    assert ("key", "volume_mute", 1) in desk.bridge.calls


# ── Round 5: what real Qwen 3B produced on Mahisha's PC ──────────────────


def test_repair_fixes_qwen_folder_mistakes():
    from openjarvis.desktop.models import Action
    from openjarvis.desktop.planner import repair

    qwen = [
        Action("open_location", {"location": "vs code"}),
        Action(
            "create_folder", {"name": "java_code_example", "location": "user_documents"}
        ),
        Action(
            "create_code_project",
            {"topic": "a java program", "location": "java_code_example"},
        ),
        Action("write_code_online", {"topic": "java code"}),
    ]
    fixed = repair(qwen)
    assert [(a.name, a.params) for a in fixed] == [
        ("create_code_project", {"topic": "a java program"}),
    ]


def test_repair_turns_app_folders_into_apps_and_drops_duplicates():
    from openjarvis.desktop.models import Action
    from openjarvis.desktop.planner import repair

    fixed = repair(
        [
            Action("open_location", {"location": "youtube"}),
            Action("open_location", {"location": "youtube"}),
            Action(
                "create_folder", {"name": "notes", "location": "my documents folder"}
            ),
        ]
    )
    assert [(a.name, a.params) for a in fixed] == [
        ("open_website", {"site": "youtube"}),
        ("create_folder", {"name": "notes", "location": "documents"}),
    ]


def test_vs_code_folder_code_never_reaches_the_planner(desk):
    reply = desk.handle(
        "Jarvis open vs code and create a folder inside it write a java code inside it"
    )
    assert desk.fake_planner.calls == []
    assert reply.kind == "done", reply.text
    assert "Main.java" in reply.text


def test_planner_is_not_used_when_rules_understood_everything(desk):
    (desk.bridge.home() / "Downloads" / "Resume.pdf").write_bytes(b"%PDF")
    for said in [
        "Jarvis open Chrome and search for some movies",
        "Jarvis open downloads and open my resume",
        "Hey Jarvis, volume up and play some music in YouTube.",
        "open my github and search for new road drive AI repository",
    ]:
        desk.handle(said)
    assert desk.fake_planner.calls == []


def test_planner_split_steps_are_merged_like_the_rules():
    from openjarvis.desktop.models import Action
    from openjarvis.desktop.planner import repair

    fixed = repair(
        [
            Action("open_app", {"app": "chrome"}),
            Action("search_web", {"query": "some movies"}),
        ]
    )
    assert [(a.name, a.params) for a in fixed] == [
        ("search_web", {"query": "some movies", "browser": "chrome"})
    ]
    fixed = repair(
        [
            Action("open_location", {"location": "downloads"}),
            Action("search_web", {"query": "resume"}),
        ]
    )
    assert [(a.name, a.params) for a in fixed] == [
        ("find_files", {"query": "resume", "location": "downloads"})
    ]
