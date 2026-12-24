# ruff: noqa: E501  (prompt text)
"""AI planner: turn a complex or unclear request into a list of safe steps.

Simple commands are handled by the fast rules in ``router``. When a sentence
is compound ("open VS Code, create a folder and write a Java program in it"),
or the rules can't make sense of it, the local model reads the whole sentence
and returns JSON steps chosen ONLY from the action catalog. Each step is then
validated and risk-checked by the policy exactly like a rule-based command;
the model can never run anything outside the catalog.
"""

from __future__ import annotations

import json
import re
from typing import Callable, List, Optional

from openjarvis.desktop.catalog import ACTION_SPECS
from openjarvis.desktop.models import Action

MAX_STEPS = 5

_ACTIONS_DOC = """\
open_app(app) - open an installed program: "vs code", "chrome", "notepad", "spotify", "discord", "calculator"...
close_app(app) - close a program, or a website tab like "youtube"
open_website(site) - youtube, instagram, facebook, linkedin, github, gmail, chatgpt, claude, leetcode, or a domain like "example.com"
search_web(query, engine?) - engine: google (default), youtube, github, wikipedia, amazon
play_youtube(query) - play a song or video on YouTube
play_spotify(query?) - play on Spotify; no query = just start the music
open_github(repo?, page?) - repo: name of one of the user's repositories; page: "new" to create a repository, "repositories" to list them
open_location(location) - open a folder: desktop, downloads, documents, pictures, or a folder's name
open_in_app(target, app) - open a folder in VS Code (app "vs code")
create_folder(name, location?)
create_file(name, location?, content?, topic?) - topic = what to write into it
create_code_project(topic, language?, name?) - make a new folder with a code file for the topic and open it in VS Code
write_note(content? or topic?) - open Notepad with text; content = exact words, topic = what to write
write_code_online(topic, language?) - write code and open an online compiler
find_files(query, location?) - find files on the computer
open_file(query) - open a document by name
delete_path(name, location?) / rename_path(name, new_name, location?) / move_path(name, destination, location?) / copy_path(name, destination, location?)
volume(direction, level?) - direction: up, down, mute, set (with level 0-100)
media(command) - play, pause, next, previous
system_info(topic) - battery, disk, time, date, status (CPU and memory)
window(command) - show_desktop, switch, task_view, maximize, minimize, snap_left, snap_right
brightness(direction, level?) - direction: up, down, set (with level 0-100)
radio(kind, state) - really switch bluetooth or wifi on/off (kind: bluetooth|wifi, state: on|off)
open_settings(page) - wifi, bluetooth, display, sound, battery, update, apps, wallpaper, storage, privacy...
screenshot() / lock_pc() / sleep_pc() / shutdown_pc() / restart_pc()"""

_EXAMPLES = """\
"open vs code and create a folder inside it and write a java code in it" -> {"steps": [{"action": "create_code_project", "params": {"topic": "a simple java program", "language": "java"}}]}
"open vs code and create a new folder inside it and write a small program" -> {"steps": [{"action": "create_code_project", "params": {"topic": "a small hello world program", "language": "java"}}]}
"open github and open my portfolio repository" -> {"steps": [{"action": "open_github", "params": {"repo": "portfolio"}}]}
"open github and create a new repository" -> {"steps": [{"action": "open_github", "params": {"page": "new"}}]}
"search google and tell me the release date of avengers doomsday" -> {"steps": [{"action": "search_web", "params": {"query": "avengers doomsday release date"}}]}
"open spotify play a music" -> {"steps": [{"action": "play_spotify", "params": {}}]}
"open some online compilers to write a java program to find a factorial" -> {"steps": [{"action": "write_code_online", "params": {"topic": "a java program to find the factorial of a number", "language": "java"}}]}
"play believer and set the volume to 40 percent" -> {"steps": [{"action": "play_youtube", "params": {"query": "believer"}}, {"action": "volume", "params": {"direction": "set", "level": 40}}]}
"make a folder called dbms notes in documents and open it" -> {"steps": [{"action": "create_folder", "params": {"name": "DBMS Notes", "location": "documents"}}, {"action": "open_location", "params": {"location": "dbms notes"}}]}
"open cloud" -> {"steps": [{"action": "open_website", "params": {"site": "claude"}}]}
"hide everything and show my desktop" -> {"steps": [{"action": "window", "params": {"command": "show_desktop"}}]}
"turn on bluetooth" -> {"steps": [{"action": "radio", "params": {"kind": "bluetooth", "state": "on"}}]}
"it's too bright, dim the screen to 30" -> {"steps": [{"action": "brightness", "params": {"direction": "set", "level": 30}}]}
"explain polymorphism in java" -> {"steps": []}
"how are you today" -> {"steps": []}"""

_PROMPT = """You control a Windows computer for the user by choosing steps from a fixed list of actions.
The request comes from speech recognition, so some words may be misheard: guess the most likely meaning.
Reply with JSON only: {{"steps": [{{"action": "<name>", "params": {{...}}}}, ...]}}
Use as few steps as possible (at most 5). If the request is a question or conversation and not a computer task, reply {{"steps": []}}.
Never invent actions that are not in the list.

Actions:
{actions}

Examples:
{examples}

Request: "{request}"
JSON:"""


def build_prompt(request: str) -> str:
    return _PROMPT.format(
        actions=_ACTIONS_DOC, examples=_EXAMPLES, request=request.replace('"', "'")
    )


def repair(steps: List[Action], *, keep_folders: bool = False) -> List[Action]:
    """Fix typical small-model mistakes before anything is validated or run.

    Qwen 3B sometimes treats app names as folders ("open_location: vs code")
    or invents folder locations ("java_code_example"); the rest of the plan
    is usually right, so correct those instead of failing the whole request.
    """
    from openjarvis.desktop.catalog import APP_ALIASES, APPS, LOCATIONS, WEBSITES

    apps = set(APPS) | set(APP_ALIASES)
    fixed: List[Action] = []
    for step in steps:
        name, params = step.name, dict(step.params)
        if name == "open_location":
            target = str(params.get("location", "")).lower().strip()
            if target in apps:
                name, params = "open_app", {"app": target}
            elif target in WEBSITES:
                name, params = "open_website", {"site": target}
        elif name == "open_app":
            target = str(params.get("app", "")).lower().strip()
            if target in WEBSITES and target not in apps:
                name, params = "open_website", {"site": target}
        if "location" in params and name != "open_location":
            loc = str(params.get("location") or "").lower().strip()
            loc = loc.replace("my ", "").replace(" folder", "")
            is_path = "\\" in loc or "/" in loc
            if loc in apps or (
                not keep_folders
                and not is_path
                and loc not in LOCATIONS
                and loc != "project"
            ):
                params.pop("location")  # default: Desktop
            elif loc not in LOCATIONS and loc != "project":
                params["location"] = str(
                    params["location"]
                ).strip()  # a real folder name or path
            elif loc in LOCATIONS or loc == "project":
                params["location"] = loc
        if (
            name in {"create_folder", "create_file", "create_code_project"}
            and "name" in params
        ):
            params["name"] = str(params["name"]).replace("_", " ").strip()
        action = Action(name, params, step.source)
        if fixed and (fixed[-1].name, fixed[-1].params) == (action.name, action.params):
            continue  # drop duplicates
        fixed.append(action)
    # "open X" + "do Y inside X" -> one step, exactly like the rules.
    from openjarvis.desktop.router import _merge_pair

    merged: List[Action] = []
    for action in fixed:
        if merged:
            joined = _merge_pair(merged[-1], action)
            if joined is not None:
                merged[-1] = Action(joined.name, joined.params, action.source)
                continue
        merged.append(action)
    fixed = merged
    # "open vs code" followed by a code project: the project step opens VS Code.
    if any(a.name == "create_code_project" for a in fixed):
        fixed = [
            a
            for a in fixed
            if not (
                a.name == "open_app"
                and a.params.get("app") in {"vs code", "visual studio code", "code"}
            )
        ]
        fixed = [
            a
            for a in fixed
            if a.name not in {"create_folder", "write_code_online", "write_note"}
        ]
    return fixed


def plan(text: str, generate_json: Callable[[str], str]) -> Optional[List[Action]]:
    """Steps for ``text``; [] = not a computer task; None = the model failed."""
    try:
        reply = generate_json(build_prompt(text))
    except Exception:
        return None
    match = re.search(r"\{.*\}", reply or "", re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    raw_steps = data.get("steps") if isinstance(data, dict) else None
    if raw_steps is None and isinstance(data, dict) and "action" in data:
        raw_steps = [data]  # a single step without the wrapper
    if not isinstance(raw_steps, list):
        return None
    steps: List[Action] = []
    for item in raw_steps[:MAX_STEPS]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("action", "")).strip()
        params = item.get("params") or {}
        if name in ACTION_SPECS and isinstance(params, dict):
            steps.append(Action(name, params, source="llm"))
    if raw_steps and not steps:
        return None  # the model only produced invalid actions
    return repair(steps)
