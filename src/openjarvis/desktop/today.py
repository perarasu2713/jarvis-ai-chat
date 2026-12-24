"""Today's list and the welcome briefing.

``TodoList`` keeps things you tell Jarvis to remember for the day ("add
finish the DBMS record to my tasks") in ``~/.openjarvis/today.json``. Undone
items stay until you mark them done, so yesterday's leftovers show up in the
next morning's briefing.

``briefing`` builds the spoken welcome: a classy greeting, the time, weather,
a short system status and what's on your list.
"""

from __future__ import annotations

import json
import random
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


class TodoList:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> List[Dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [i for i in data if isinstance(i, dict) and i.get("text")]
        except Exception:
            return []

    def _save(self, items: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items, indent=1), encoding="utf-8")

    def pending(self) -> List[str]:
        return [i["text"] for i in self._load() if not i.get("done")]

    def done_today(self) -> List[str]:
        today = datetime.now().date().isoformat()
        return [
            i["text"]
            for i in self._load()
            if isinstance(i.get("done"), str) and i["done"].startswith(today)
        ]

    def add(self, text: str) -> str:
        text = re.sub(r"\s+", " ", text).strip(" .")
        if not text:
            raise ValueError("empty")
        with self._lock:
            items = self._load()
            if any(
                i["text"].lower() == text.lower() and not i.get("done") for i in items
            ):
                return text
            items.append(
                {"text": text, "added": datetime.now().isoformat(timespec="minutes")}
            )
            self._save(items)
        return text

    def done(self, words: str) -> Optional[str]:
        """Mark the item that best matches ``words`` as done; returns its text."""
        wanted = set(re.findall(r"\w+", words.lower())) - {
            "the",
            "my",
            "a",
            "task",
            "item",
        }
        with self._lock:
            items = self._load()
            best, score = None, 0.0
            for item in items:
                if item.get("done"):
                    continue
                have = set(re.findall(r"\w+", item["text"].lower()))
                s = len(wanted & have) / max(1, len(wanted))
                if s > score:
                    best, score = item, s
            if best is None or score < 0.5:
                return None
            best["done"] = datetime.now().isoformat(timespec="minutes")
            self._save(items)
            return best["text"]

    def clear(self) -> int:
        with self._lock:
            items = self._load()
            left = [i for i in items if not i.get("done")]
            self._save([])
            return len(left)


def _part_of_day(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    return "evening"


def _spoken_list(items: List[str]) -> str:
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def briefing(
    *,
    honorific: str = "boss",
    now: Optional[datetime] = None,
    weather: Optional[Dict[str, Any]] = None,
    system: Optional[Dict[str, Any]] = None,
    tasks: Optional[List[str]] = None,
    returning: bool = False,
    rng: Optional[random.Random] = None,
) -> str:
    """The spoken welcome, e.g. "Hello boss. Good evening, and welcome back..."."""
    rng = rng or random.Random()
    now = now or datetime.now()
    who = (honorific or "boss").strip()
    part = _part_of_day(now.hour)
    if now.hour < 5:
        opener = f"Hello {who}. Burning the midnight oil, I see."
    elif returning:
        opener = rng.choice(
            [
                f"Welcome back, {who}. Good {part}.",
                f"Hello {who}, good to have you back. Good {part}.",
            ]
        )
    else:
        opener = rng.choice(
            [
                f"Hello {who}. Good {part}, and welcome back.",
                f"Hello {who}. Good {part}. It's a pleasure to see you again.",
                f"Good {part}, {who}. Hello, and welcome.",
            ]
        )
    lines = [opener]
    lines.append(
        rng.choice(
            [
                "All systems are online and running smoothly.",
                "Every system is online and standing by.",
                "Systems are up, and I'm at your service.",
            ]
        )
    )
    day = now.strftime("%A, the ") + _ordinal(now.day) + now.strftime(" of %B")
    lines.append(f"It's {now:%I:%M %p}".replace(" 0", " ").lstrip("0") + f" on {day}.")

    w = weather or {}
    if w.get("temp") is not None:
        sky = (w.get("sky") or "").lower()
        text = f"{w.get('city', 'Outside')} is {w['temp']} degrees" + (
            f" and {sky}" if sky else ""
        )
        rain = w.get("rain_chance")
        if rain is not None:
            text += (
                f", with a {rain} percent chance of rain"
                if rain >= 30
                else ", with no rain expected"
            )
        lines.append(text + ".")

    s = system or {}
    status = []
    if s.get("battery") is not None:
        status.append(
            f"battery is at {s['battery']:.0f} percent"
            + (" and charging" if s.get("plugged") else "")
        )
    if s.get("cpu") is not None:
        status.append(f"the processor is at {s['cpu']:.0f} percent")
    if s.get("ram") is not None:
        status.append(f"memory at {s['ram']:.0f} percent")
    if status:
        text = _spoken_list(status)
        lines.append(text[0].upper() + text[1:] + ".")
        if s.get("battery") is not None and s["battery"] < 20 and not s.get("plugged"):
            lines.append("You may want to plug in the charger.")

    tasks = [t for t in (tasks or []) if t]
    if tasks:
        shown = tasks[:4]
        more = f", plus {len(tasks) - 4} more" if len(tasks) > 4 else ""
        lines.append(
            ("On today's agenda: " if len(tasks) > 1 else "On your list today: ")
            + _spoken_list(shown)
            + more
            + "."
        )
        lines.append("Where would you like to begin?")
    else:
        lines.append(
            rng.choice(
                [
                    "Your agenda is clear. What shall we work on today?",
                    "Nothing is on your list yet. What would you like to do today?",
                ]
            )
        )
    return " ".join(lines)


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"
