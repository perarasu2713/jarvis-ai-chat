# ruff: noqa: E501
import random
from datetime import datetime

from openjarvis.cli.assistant_cmd import _startup_script
from openjarvis.desktop.today import TodoList, briefing


def test_todo_list_add_done_and_leftovers(tmp_path):
    todo = TodoList(tmp_path / "today.json")
    todo.add("finish the DBMS record")
    todo.add("push Jarvis to GitHub")
    todo.add("finish the DBMS record")  # no duplicates
    assert todo.pending() == ["finish the DBMS record", "push Jarvis to GitHub"]
    assert todo.done("dbms record") == "finish the DBMS record"
    assert todo.done("something else entirely") is None
    assert TodoList(tmp_path / "today.json").pending() == ["push Jarvis to GitHub"]


def test_briefing_is_classy_and_complete():
    text = briefing(
        honorific="boss",
        now=datetime(2026, 12, 14, 8, 5),
        weather={
            "temp": 27,
            "city": "Chennai",
            "sky": "Partly cloudy",
            "rain_chance": 60,
        },
        system={"battery": 15, "plugged": False, "cpu": 12, "ram": 61},
        tasks=["finish the DBMS record", "push Jarvis to GitHub"],
        rng=random.Random(0),
    )
    assert text.startswith(("Hello boss", "Good morning, boss"))
    assert "8:05 AM on Monday, the 14th of December" in text
    assert (
        "Chennai is 27 degrees and partly cloudy, with a 60 percent chance of rain"
        in text
    )
    assert "battery is at 15 percent" in text.lower() and "plug in the charger" in text
    assert "finish the DBMS record and push Jarvis to GitHub" in text


def test_briefing_with_nothing_known_still_greets():
    text = briefing(
        now=datetime(2026, 12, 14, 19, 0), returning=True, rng=random.Random(2)
    )
    assert "boss" in text and "evening" in text.lower()


def test_autostart_script_starts_jarvis_minimised():
    script = _startup_script(
        r"C:\Users\arasu\Jarvis", r"C:\Users\arasu\Jarvis\.venv\Scripts\jarvis.exe"
    )
    assert 'cd /d "C:\\Users\\arasu\\Jarvis"' in script
    # restarts itself minimized, then runs Jarvis in that window
    assert 'if not "%~1"=="run"' in script and 'start "JARVIS" /min "%~f0" run' in script
    assert (
        '"C:\\Users\\arasu\\Jarvis\\.venv\\Scripts\\jarvis.exe" assistant --startup'
        in script
    )
    # an error keeps the window open instead of vanishing
    assert "if errorlevel 1" in script and "pause" in script and "startup.log" in script
    assert script.count("\r\n") >= 10
