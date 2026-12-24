"""The fixed list of things Jarvis may do, plus known apps and websites."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

from openjarvis.desktop.models import Action, Risk


@dataclass(frozen=True)
class ActionSpec:
    risk: Risk
    required: Tuple[str, ...] = ()
    optional: Tuple[str, ...] = ()
    template: str = ""


ACTION_SPECS: Dict[str, ActionSpec] = {
    # apps
    "open_app": ActionSpec(Risk.SAFE, ("app",), (), "open {app}"),
    # Closing is polite (like clicking X): apps still ask to save, so it's safe.
    "close_app": ActionSpec(Risk.SAFE, ("app",), (), "close {app}"),
    "close_tab": ActionSpec(Risk.SAFE, ("site",), (), "close the {site} tab"),
    "list_apps": ActionSpec(Risk.SAFE, (), (), "list running apps"),
    "open_project": ActionSpec(Risk.SAFE, (), ("name",), "open your project"),
    "open_in_app": ActionSpec(
        Risk.SAFE, ("target",), ("app",), "open {target} in {app}"
    ),
    # web
    "write_code_online": ActionSpec(
        Risk.SAFE,
        ("topic",),
        ("language", "content"),
        "write {topic} in an online compiler",
    ),
    "open_github": ActionSpec(
        Risk.SAFE, (), ("repo", "page", "visibility"), "open GitHub"
    ),
    "create_code_project": ActionSpec(
        Risk.SAFE,
        ("topic",),
        ("language", "name", "location", "content"),
        "create a {language} project for {topic}",
    ),
    "play_youtube": ActionSpec(Risk.SAFE, ("query",), (), "play {query} on YouTube"),
    "ask_ai": ActionSpec(
        Risk.SAFE, ("question",), ("service",), "ask {service}: {question}"
    ),
    "play_spotify": ActionSpec(Risk.SAFE, (), ("query",), "play {query} on Spotify"),
    "open_website": ActionSpec(Risk.SAFE, ("site",), ("browser",), "open {site}"),
    # Multi-step jobs on a website (order food, shop, book). The web agent asks
    # before anything that spends money; this step itself only starts the task.
    "web_task": ActionSpec(
        Risk.SAFE, ("goal",), ("site",), "do this on {site}: {goal}"
    ),
    "search_web": ActionSpec(
        Risk.SAFE, ("query",), ("engine", "browser"), "search {engine} for {query}"
    ),
    # files and folders
    "open_location": ActionSpec(Risk.SAFE, ("location",), (), "open {location}"),
    "create_folder": ActionSpec(
        Risk.SAFE, ("name",), ("location",), "create folder {name} in {location}"
    ),
    "create_file": ActionSpec(
        Risk.SAFE,
        ("name",),
        ("location", "content", "topic", "open_with"),
        "create file {name} in {location}",
    ),
    "write_note": ActionSpec(
        Risk.SAFE, (), ("content", "topic"), "write a note in Notepad"
    ),
    "find_files": ActionSpec(Risk.SAFE, ("query",), ("location",), "find {query}"),
    "open_file": ActionSpec(Risk.SAFE, ("query",), ("location",), "open {query}"),
    "copy_path": ActionSpec(
        Risk.SAFE,
        ("name", "destination"),
        ("location",),
        "copy {name} to {destination}",
    ),
    "move_path": ActionSpec(
        Risk.CONFIRM,
        ("name", "destination"),
        ("location",),
        "move {name} to {destination}",
    ),
    "rename_path": ActionSpec(
        Risk.CONFIRM,
        ("name", "new_name"),
        ("location",),
        "rename {name} to {new_name}",
    ),
    "delete_path": ActionSpec(
        Risk.CONFIRM,
        ("name",),
        ("location",),
        "move {name} from {location} to the Recycle Bin",
    ),
    # system
    "volume": ActionSpec(
        Risk.SAFE, ("direction",), ("steps", "level"), "volume {direction}"
    ),
    "media": ActionSpec(Risk.SAFE, ("command",), (), "media {command}"),
    "system_info": ActionSpec(Risk.SAFE, ("topic",), (), "check {topic}"),
    "screenshot": ActionSpec(Risk.SAFE, (), (), "take a screenshot"),
    "window": ActionSpec(Risk.SAFE, ("command",), (), "{command} the window"),
    "brightness": ActionSpec(
        Risk.SAFE, ("direction",), ("level",), "brightness {direction}"
    ),
    "open_settings": ActionSpec(Risk.SAFE, ("page",), (), "open {page} settings"),
    "todo": ActionSpec(Risk.SAFE, ("op",), ("text",), "{op} your list"),
    "build_project": ActionSpec(Risk.SAFE, ("goal",), (), "build {goal}"),
    "project_op": ActionSpec(Risk.SAFE, ("op",), ("request",), "{op} the project"),
    "briefing": ActionSpec(Risk.SAFE, (), (), "give your daily briefing"),
    "security": ActionSpec(
        Risk.SAFE,
        ("op",),
        ("text", "query", "ip", "name", "field", "value", "days"),
        "security: {op}",
    ),
    "vision": ActionSpec(Risk.SAFE, ("op",), ("question",), "look through the camera"),
    "radio": ActionSpec(Risk.SAFE, ("kind", "state"), (), "turn {kind} {state}"),
    "lock_pc": ActionSpec(Risk.CONFIRM, (), (), "lock your computer"),
    "sleep_pc": ActionSpec(Risk.CRITICAL, (), (), "put your computer to sleep"),
    "shutdown_pc": ActionSpec(Risk.CRITICAL, (), (), "shut down your computer"),
    "restart_pc": ActionSpec(Risk.CRITICAL, (), (), "restart your computer"),
    "cancel_shutdown": ActionSpec(Risk.SAFE, (), (), "cancel the shutdown"),
}


def describe_action(action: Action) -> str:
    spec = ACTION_SPECS.get(action.name)
    if spec is None:
        return action.name
    values = {k: action.params.get(k, "") for k in spec.required + spec.optional}
    if "location" in values and not values["location"]:
        values["location"] = "Desktop"
    if "engine" in values and not values["engine"]:
        values["engine"] = "Google"
    try:
        return spec.template.format(**values).strip()
    except (KeyError, IndexError):
        return action.name


# ── Apps ─────────────────────────────────────────────────────────────────
# Each app: launch targets tried in order, and process names for closing.
# Targets: "%ENV%\\path.exe" (expanded), "name.exe" (Windows App Paths), or a
# URI like "ms-settings:". Users add more under [desktop.apps] in config.toml.

APPS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "notepad": {"launch": ("notepad.exe",), "process": ("notepad.exe",)},
    "calculator": {
        "launch": ("calc.exe",),
        "process": ("CalculatorApp.exe", "calc.exe"),
    },
    "paint": {"launch": ("mspaint.exe",), "process": ("mspaint.exe",)},
    "file explorer": {"launch": ("explorer.exe",), "process": ()},
    "task manager": {"launch": ("taskmgr.exe",), "process": ("Taskmgr.exe",)},
    "settings": {"launch": ("ms-settings:",), "process": ("SystemSettings.exe",)},
    "vs code": {
        "launch": (
            "%LOCALAPPDATA%\\Programs\\Microsoft VS Code\\Code.exe",
            "%PROGRAMFILES%\\Microsoft VS Code\\Code.exe",
            "code.exe",
        ),
        "process": ("Code.exe",),
    },
    "chrome": {
        "launch": (
            "%PROGRAMFILES%\\Google\\Chrome\\Application\\chrome.exe",
            "%PROGRAMFILES(X86)%\\Google\\Chrome\\Application\\chrome.exe",
            "%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe",
            "chrome.exe",
        ),
        "process": ("chrome.exe",),
    },
    "edge": {"launch": ("msedge.exe", "microsoft-edge:"), "process": ("msedge.exe",)},
    "word": {"launch": ("winword.exe",), "process": ("WINWORD.EXE",)},
    "excel": {"launch": ("excel.exe",), "process": ("EXCEL.EXE",)},
    "powerpoint": {"launch": ("powerpnt.exe",), "process": ("POWERPNT.EXE",)},
    "spotify": {"launch": ("spotify:",), "process": ("Spotify.exe",)},
    "whatsapp": {"launch": ("whatsapp:",), "process": ("WhatsApp.exe",)},
    "camera": {
        "launch": ("microsoft.windows.camera:",),
        "process": ("WindowsCamera.exe",),
    },
    "microsoft store": {"launch": ("ms-windows-store:",), "process": ()},
    "terminal": {
        "launch": ("wt.exe", "powershell.exe"),
        "process": ("WindowsTerminal.exe",),
    },
}

APP_ALIASES: Dict[str, str] = {
    "visual studio code": "vs code",
    "vscode": "vs code",
    "code": "vs code",
    "google chrome": "chrome",
    "browser": "chrome",
    "microsoft edge": "edge",
    "explorer": "file explorer",
    "files": "file explorer",
    "file manager": "file explorer",
    "calc": "calculator",
    "ms word": "word",
    "microsoft word": "word",
    "ms excel": "excel",
    "microsoft excel": "excel",
    "control panel": "settings",
    "windows settings": "settings",
    "powershell": "terminal",
    "command prompt": "terminal",
    "cmd": "terminal",
    "store": "microsoft store",
}

# ── Websites ─────────────────────────────────────────────────────────────

WEBSITES: Dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "instagram": "https://www.instagram.com",
    "facebook": "https://www.facebook.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "linkedin": "https://www.linkedin.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
    "google drive": "https://drive.google.com",
    "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "gemini": "https://gemini.google.com",
    "whatsapp web": "https://web.whatsapp.com",
    "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "stack overflow": "https://stackoverflow.com",
    "stackoverflow": "https://stackoverflow.com",
    "leetcode": "https://leetcode.com",
    "geeksforgeeks": "https://www.geeksforgeeks.org",
    "w3schools": "https://www.w3schools.com",
    "wikipedia": "https://www.wikipedia.org",
    "reddit": "https://www.reddit.com",
    "spotify web": "https://open.spotify.com",
    "outlook": "https://outlook.live.com",
    "canva": "https://www.canva.com",
    "swiggy": "https://www.swiggy.com",
    "zomato": "https://www.zomato.com",
    "blinkit": "https://blinkit.com",
    "zepto": "https://www.zeptonow.com",
    "bigbasket": "https://www.bigbasket.com",
    "myntra": "https://www.myntra.com",
    "bookmyshow": "https://in.bookmyshow.com",
    "irctc": "https://www.irctc.co.in",
    "redbus": "https://www.redbus.in",
    "makemytrip": "https://www.makemytrip.com",
}

SEARCH_ENGINES: Dict[str, str] = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "github": "https://github.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "amazon": "https://www.amazon.in/s?k={q}",
    "stack overflow": "https://stackoverflow.com/search?q={q}",
}

# Spoken folder names -> known folder keys (see platform.known_folder).
LOCATIONS: Dict[str, str] = {
    "desktop": "desktop",
    "documents": "documents",
    "document": "documents",
    "downloads": "downloads",
    "download": "downloads",
    "pictures": "pictures",
    "photos": "pictures",
    "music": "music",
    "videos": "videos",
    "home": "home",
    "screenshots": "screenshots",
}


# Never launched by name from the Start menu, even if installed.
BLOCKED_START_APPS = (
    "uninstall", "regedit", "registry", "command prompt", "powershell ise",
    "disk management", "diskpart", "format", "recovery", "reset this pc",
    "bitlocker", "windows tools", "administrative", "group policy",
    "local security", "services", "system configuration", "event viewer",
    "computer management", "windows defender firewall", "odbc",
)  # fmt: skip

# How names are said back to you.
DISPLAY_NAMES = {
    "youtube": "YouTube",
    "linkedin": "LinkedIn",
    "github": "GitHub",
    "chatgpt": "ChatGPT",
    "whatsapp": "WhatsApp",
    "whatsapp web": "WhatsApp Web",
    "vs code": "VS Code",
    "leetcode": "LeetCode",
    "geeksforgeeks": "GeeksforGeeks",
    "w3schools": "W3Schools",
    "x": "X",
    "gmail": "Gmail",
    "stack overflow": "Stack Overflow",
    "stackoverflow": "Stack Overflow",
    "powerpoint": "PowerPoint",
}


def display_name(key: str) -> str:
    key = (key or "").strip()
    if key.lower() in DISPLAY_NAMES:
        return DISPLAY_NAMES[key.lower()]
    if "." in key:
        return key
    return " ".join(w if w.isupper() else w.capitalize() for w in key.split())


# Online compilers: Jarvis writes the code, copies it, and opens the page.
COMPILERS = {
    "java": "https://www.programiz.com/java-programming/online-compiler/",
    "python": "https://www.programiz.com/python-programming/online-compiler/",
    "c": "https://www.programiz.com/c-programming/online-compiler/",
    "c++": "https://www.programiz.com/cpp-programming/online-compiler/",
    "cpp": "https://www.programiz.com/cpp-programming/online-compiler/",
    "javascript": "https://www.programiz.com/javascript/online-compiler/",
}
WEBSITES.setdefault("online compiler", COMPILERS["java"])
WEBSITES.setdefault("compiler", COMPILERS["java"])
WEBSITES.setdefault("java compiler", COMPILERS["java"])
WEBSITES.setdefault("python compiler", COMPILERS["python"])


# Windows Settings pages Jarvis can open ("open wifi settings").
SETTINGS_PAGES = {
    "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi",
    "network": "ms-settings:network-status",
    "internet": "ms-settings:network-status",
    "bluetooth": "ms-settings:bluetooth",
    "display": "ms-settings:display",
    "screen": "ms-settings:display",
    "sound": "ms-settings:sound",
    "audio": "ms-settings:sound",
    "battery": "ms-settings:batterysaver",
    "power": "ms-settings:powersleep",
    "update": "ms-settings:windowsupdate",
    "windows update": "ms-settings:windowsupdate",
    "apps": "ms-settings:appsfeatures",
    "default apps": "ms-settings:defaultapps",
    "notifications": "ms-settings:notifications",
    "privacy": "ms-settings:privacy",
    "wallpaper": "ms-settings:personalization-background",
    "background": "ms-settings:personalization-background",
    "personalization": "ms-settings:personalization",
    "theme": "ms-settings:themes",
    "storage": "ms-settings:storagesense",
    "mouse": "ms-settings:mousetouchpad",
    "keyboard": "ms-settings:typing",
    "date and time": "ms-settings:dateandtime",
    "time": "ms-settings:dateandtime",
    "language": "ms-settings:regionlanguage",
    "accounts": "ms-settings:yourinfo",
    "camera": "ms-settings:privacy-webcam",
    "microphone": "ms-settings:privacy-microphone",
    "about": "ms-settings:about",
    "system": "ms-settings:about",
    "settings": "ms-settings:",
}

# Fixed keyboard shortcuts for window control (virtual-key codes).
WINDOW_SHORTCUTS = {
    "show_desktop": (0x5B, 0x44),  # Win + D
    "switch": (0x12, 0x09),  # Alt + Tab
    "task_view": (0x5B, 0x09),  # Win + Tab
    "maximize": (0x5B, 0x26),  # Win + Up
    "minimize": (0x5B, 0x28),  # Win + Down
    "snap_left": (0x5B, 0x25),  # Win + Left
    "snap_right": (0x5B, 0x27),  # Win + Right
}


# "Ask ChatGPT ..." opens the service with the question already filled in.
AI_SERVICES = {
    "chatgpt": "https://chatgpt.com/?q={q}",
    "claude": "https://claude.ai/new?q={q}",
    "perplexity": "https://www.perplexity.ai/search?q={q}",
    "gemini": "https://gemini.google.com/app",  # no prefill: question is copied
}
WEBSITES.setdefault("perplexity", "https://www.perplexity.ai")
