# ruff: noqa: E501  (long regexes and user-facing messages)
"""Carries out validated actions. Reports success only when the OS call worked."""

from __future__ import annotations

import difflib
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote, quote_plus

from openjarvis.desktop.catalog import (
    AI_SERVICES,
    APP_ALIASES,
    APPS,
    BLOCKED_START_APPS,
    COMPILERS,
    SEARCH_ENGINES,
    SETTINGS_PAGES,
    WEBSITES,
    WINDOW_SHORTCUTS,
    display_name,
)
from openjarvis.desktop.models import Action, ActionError, ActionResult
from openjarvis.desktop.policy import DesktopPolicy

# Never created or opened by voice: double-clicking these runs code.
_EXECUTABLE_EXT = {
    ".exe", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".vbe", ".js", ".jse",
    ".wsf", ".msi", ".msix", ".scr", ".pif", ".lnk", ".reg", ".hta", ".cpl",
}  # fmt: skip
# Creating source files is fine (they are not run when created).
_CREATE_BLOCKED_EXT = _EXECUTABLE_EXT - {".js"}
_ANY_MUSIC = {
    "any song", "any songs", "any music", "some song", "some songs", "some music", "a song",
    "a music", "music", "songs", "song", "something", "anything", "a good song", "something nice",
}  # fmt: skip
_SKIP_DIRS = {
    "node_modules", ".git", ".venv", "venv", "__pycache__", "appdata",
    "$recycle.bin", "site-packages", ".cache", "target", "dist", "build",
}  # fmt: skip
_DOMAIN = re.compile(r"^(?:https?://)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)(/\S*)?$", re.I)
_FILE_TYPES = {
    "pdf": (".pdf",),
    "word": (".docx", ".doc"),
    "document": (".docx", ".doc", ".pdf", ".txt"),
    "excel": (".xlsx", ".xls", ".csv"),
    "spreadsheet": (".xlsx", ".xls", ".csv"),
    "powerpoint": (".pptx", ".ppt"),
    "presentation": (".pptx", ".ppt"),
    "image": (".png", ".jpg", ".jpeg", ".gif", ".webp"),
    "photo": (".png", ".jpg", ".jpeg", ".heic"),
    "picture": (".png", ".jpg", ".jpeg"),
    "video": (".mp4", ".mkv", ".mov", ".avi"),
    "text": (".txt", ".md"),
    "python": (".py",),
    "java": (".java",),
}
_FIND_STOPWORDS = {"my", "the", "a", "an", "file", "files", "called", "named", "of"}


def _norm(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"\b(the|my|app|application|program)\b", " ", text)
    return re.sub(r"\s+", " ", text).strip(" .")


class DesktopController:
    def __init__(self, policy: DesktopPolicy, bridge: Any, cfg: Any) -> None:
        self.policy = policy
        self.bridge = bridge
        self.cfg = cfg
        self.last_opened_app: Optional[str] = None
        self.last_found: List[Path] = []
        self._start_apps: Optional[List[tuple]] = None
        # What "it" refers to: ("site", "youtube") or ("app", "notepad").
        self.last_target: Optional[tuple] = None
        self._repo_names: Optional[List[str]] = None
        self._todo: Any = None
        # Set by the assistant: builds the spoken welcome with weather etc.
        self.briefing_provider: Optional[Callable[[], str]] = None
        # Set by the assistant: the camera ("what is this?").
        self.vision: Any = None
        self._handlers: Dict[str, Callable[..., ActionResult]] = {
            name[len("_do_") :]: getattr(self, name)
            for name in dir(self)
            if name.startswith("_do_")
        }

    def execute(self, action: Action) -> ActionResult:
        handler = self._handlers.get(action.name)
        if handler is None:
            return ActionResult(False, f"I can't do {action.name} yet.")
        try:
            return handler(**action.params)
        except ActionError as exc:
            return ActionResult(False, str(exc))
        except FileNotFoundError:
            return ActionResult(False, "Windows could not find that.")
        except PermissionError:
            return ActionResult(False, "Windows denied permission for that.")
        except Exception as exc:  # report, never crash the assistant loop
            return ActionResult(False, f"That failed: {exc}")

    # ── apps ──────────────────────────────────────────────────────────────
    def _user_apps(self) -> Dict[str, str]:
        return {
            _norm(k): str(v) for k, v in (getattr(self.cfg, "apps", {}) or {}).items()
        }

    def _app_key(self, app: str) -> str:
        name = _norm(app)
        return APP_ALIASES.get(name, name)

    def resolve_exe(self, key: str) -> Optional[str]:
        """Full path of an app's .exe, for launching it with arguments."""
        user = self._user_apps().get(key)
        if user and user.lower().endswith(".exe"):
            path = Path(os.path.expandvars(user))
            if path.exists():
                return str(path)
        for target in APPS.get(key, {}).get("launch", ()):
            if "%" in target:
                path = Path(os.path.expandvars(target))
                if path.exists():
                    return str(path)
            elif target.lower().endswith(".exe"):
                found = self.bridge.which(target)
                if found:
                    return found
        return None

    def _launch_target(self, target: str) -> bool:
        if "%" in target:
            path = Path(os.path.expandvars(target))
            if not path.exists():
                return False
            self.bridge.launch(str(path))
            return True
        if target.lower().startswith(("http://", "https://")):
            self.bridge.open_url(target)
            return True
        try:
            self.bridge.startfile(target)  # App Paths names and URIs (spotify:)
            return True
        except OSError:
            return False

    def start_menu_apps(self) -> List[tuple]:
        """Installed apps from the Start menu, loaded once (cached)."""
        if self._start_apps is None:
            try:
                apps = self.bridge.start_apps()
            except Exception:
                apps = []
            self._start_apps = [
                (name, app_id)
                for name, app_id in apps
                if not any(b in name.lower() for b in BLOCKED_START_APPS)
            ]
        return self._start_apps

    def _match_start_app(self, key: str) -> Optional[tuple]:
        apps = self.start_menu_apps()
        if not apps:
            return None
        wanted = key.replace(" ", "")
        by_name = {name.lower(): (name, app_id) for name, app_id in apps}
        if key in by_name:
            return by_name[key]
        for lower, item in by_name.items():
            if lower.replace(" ", "") == wanted:
                return item
        # "spotify" -> "Spotify Music"; prefer the shortest such name.
        starts = [i for lower, i in by_name.items() if lower.startswith(key + " ")]
        if starts:
            return min(starts, key=lambda i: len(i[0]))
        close = difflib.get_close_matches(key, list(by_name), n=1, cutoff=0.8)
        return by_name[close[0]] if close else None

    def _do_open_app(self, app: str) -> ActionResult:
        key = self._app_key(app)
        targets: List[str] = []
        user = self._user_apps().get(key)
        if user:
            targets.append(user)
        targets.extend(APPS.get(key, {}).get("launch", ()))
        for target in targets:
            if self._launch_target(target):
                self.last_opened_app = key
                self.last_target = ("app", key)
                return ActionResult(True, f"Opening {display_name(key)}.", {"app": key})
        if key in self._websites():
            return self._do_open_website(key)
        # Anything else installed on this PC (Start menu, Store apps too).
        found = self._match_start_app(key)
        if found is not None:
            name, app_id = found
            self.bridge.launch_start_app(app_id)
            self.last_opened_app = name.lower()
            return ActionResult(True, f"Opening {name}.", {"app": name})
        if targets:
            raise ActionError(f"I couldn't find {display_name(key)} on this computer.")
        # Not an app, but maybe a folder of yours ("open dbms" -> Documents\dbms).
        if len(app.split()) <= 4:
            folder = self.find_folder(app)
            if folder is not None:
                return self._do_open_location(str(folder))
        raise ActionError(
            f"I couldn't find an app called {app}. Could you say it again?"
        )

    def _process_names(self, key: str) -> List[str]:
        names = list(APPS.get(key, {}).get("process", ()))
        if not names:
            # Start-menu apps: "spotify" -> Spotify.exe, "discord" -> Discord.exe
            first = key.split()[0] if key.split() else key
            names = [f"{key.replace(' ', '')}.exe", f"{first}.exe"]
        user = self._user_apps().get(key)
        if user and user.lower().endswith(".exe"):
            names.append(Path(user).name)
        return [n.lower() for n in names]

    def _do_close_app(self, app: str) -> ActionResult:
        name = _norm(app)
        if name in {
            "it",
            "that",
            "this",
            "last",
            "i just opened",
            "you just opened",
        } or ("just opened" in name):
            if self.last_target is None and not self.last_opened_app:
                raise ActionError("I haven't opened anything yet.")
            kind, name = self.last_target or ("app", self.last_opened_app)
            if kind == "site":
                return self._do_close_tab(name)
        key = APP_ALIASES.get(name, name)
        if key not in APPS and key not in self._user_apps():
            site = key.replace(" tab", "").strip()
            if site in self._websites() or site in SEARCH_ENGINES:
                return self._do_close_tab(site)
        if key not in APPS and key not in self._user_apps():
            # "close the online java compiler": a page in the browser, not an app.
            if re.search(r"\b(compiler|tab|page|website|site|\.com|\.in)\b", key):
                return self._do_close_tab(key)
        procs = set(self._process_names(key))
        closed = 0
        for pid, pname in self.bridge.processes():
            if pname.lower() in procs:
                try:
                    self.bridge.terminate(pid)
                    closed += 1
                except Exception:
                    pass
        if not closed and key not in APPS and key not in self._user_apps():
            # Maybe it's a browser tab with that name.
            if self.bridge.close_tab(key):
                return ActionResult(True, f"Closed the {display_name(key)} tab.")
        if not closed:
            return ActionResult(False, f"{display_name(key)} is not open.")
        if key == self.last_opened_app:
            self.last_opened_app = None
        return ActionResult(
            True, f"Closing {display_name(key)}.", {"processes": closed}
        )

    def _do_close_tab(self, site: str) -> ActionResult:
        key = _norm(site).replace(" tab", "")
        word = display_name(key)
        closed = self.bridge.close_tab(word)
        if not closed:
            return ActionResult(
                False,
                f"I couldn't see a {word} tab. It has to be the tab showing in the browser window.",
            )
        if self.last_target == ("site", key):
            self.last_target = None
        return ActionResult(True, f"Closed the {word} tab.")

    def _do_list_apps(self) -> ActionResult:
        running = {p.lower() for _, p in self.bridge.processes()}
        names = sorted(
            key
            for key, info in APPS.items()
            if any(p.lower() in running for p in info.get("process", ()))
        )
        if not names:
            return ActionResult(True, "None of the apps I know are open.")
        return ActionResult(
            True, "Open apps: " + ", ".join(names) + ".", {"apps": names}
        )

    def _do_open_project(self, name: str = "") -> ActionResult:
        project = self.policy.project_path()
        if project is None:
            raise ActionError(
                "Tell me where your project is: set [desktop] project_path in config.toml."
            )
        project = self.policy.check_path(project)
        app_key = self._app_key(getattr(self.cfg, "project_app", "") or "vs code")
        exe = self.resolve_exe(app_key)
        if exe:
            self.bridge.launch(exe, [str(project)])
        else:
            self.bridge.startfile(str(project))
        self.last_opened_app = app_key if exe else None
        return ActionResult(True, f"Opening your project {project.name}.")

    # ── web ───────────────────────────────────────────────────────────────
    def _websites(self) -> Dict[str, str]:
        sites = dict(WEBSITES)
        for k, v in (getattr(self.cfg, "websites", {}) or {}).items():
            sites[_norm(k)] = str(v)
        return sites

    def _browser_exe(self, browser: Optional[str]) -> Optional[str]:
        name = (browser or getattr(self.cfg, "browser", "") or "").strip()
        if not name:
            return None
        return self.resolve_exe(self._app_key(name))

    def _open_url(self, url: str, browser: Optional[str]) -> None:
        if not url.lower().startswith(("https://", "http://")):
            raise ActionError("I only open web addresses.")
        self.bridge.open_url(url, self._browser_exe(browser))

    def _do_open_website(self, site: str, browser: str = "") -> ActionResult:
        key = _norm(site).replace(" website", "").replace(" site", "")
        url = self._websites().get(key) or self._websites().get(key.replace(" ", ""))
        if url is None:
            match = _DOMAIN.match(site.strip().lower().rstrip("."))
            if not match:
                raise ActionError(
                    f"I don't know the website '{site}'. Say its address, like example.com."
                )
            url = f"https://{match.group(1)}{match.group(2) or ''}"
        self._open_url(url, browser)
        self.last_target = ("site", key)
        return ActionResult(True, f"Opening {display_name(key)}.", {"url": url})

    def _do_search_web(
        self, query: str, engine: str = "google", browser: str = ""
    ) -> ActionResult:
        key = _norm(engine or "google")
        template = SEARCH_ENGINES.get(key, SEARCH_ENGINES["google"])
        url = template.format(q=quote_plus(query))
        self._open_url(url, browser)
        where = key if key in SEARCH_ENGINES else "google"
        return ActionResult(
            True, f"Searching {display_name(where)} for {query}.", {"url": url}
        )

    def _do_play_youtube(self, query: str) -> ActionResult:
        generic = query.lower().strip() in _ANY_MUSIC
        if (
            generic
        ):  # "play any song": pick something popular instead of searching "any song"
            query = "trending songs"
        results = SEARCH_ENGINES["youtube"].format(q=quote_plus(query))
        video_id = None
        try:
            html = self.bridge.fetch_text(results)
            match = re.search(r'"videoId":"([\w-]{11})"', html)
            video_id = match.group(1) if match else None
        except Exception:
            video_id = None
        self.last_target = ("site", "youtube")
        if video_id:
            self._open_url(f"https://www.youtube.com/watch?v={video_id}", None)
            said = (
                "Playing a trending song on YouTube."
                if generic
                else f"Playing {query} on YouTube."
            )
            return ActionResult(True, said, {"video": video_id})
        self._open_url(results, None)
        return ActionResult(
            True, f"I opened the YouTube results for {query}. Pick the one you want."
        )

    def _github_repos(self, user: str) -> List[str]:
        """Your public repository names (cached). Private ones aren't listed."""
        if self._repo_names is None:
            names: List[str] = []
            try:
                import json as _json

                raw = self.bridge.fetch_text(
                    f"https://api.github.com/users/{quote(user)}/repos?per_page=100&sort=updated"
                )
                names = [
                    str(r.get("name", ""))
                    for r in _json.loads(raw)
                    if isinstance(r, dict)
                ]
            except Exception:
                names = []
            self._repo_names = [n for n in names if n]
        return self._repo_names

    def _match_repo(self, user: str, spoken: str) -> Optional[str]:
        def squash(x: str) -> str:
            return re.sub(r"[^a-z0-9]", "", x.lower())

        wanted = squash(spoken)
        if not wanted:
            return None
        best, best_score = None, 0.0
        for name in self._github_repos(user):
            have = squash(name)
            if have == wanted:
                return name
            score = (
                0.9
                if (wanted in have or have in wanted)
                else difflib.SequenceMatcher(None, wanted, have).ratio()
            )
            if score > best_score:
                best, best_score = name, score
        # "new road drive ai" vs "neurodriveai" scores about 0.8
        return best if best_score >= 0.7 else None

    def _do_open_github(
        self, repo: str = "", page: str = "", visibility: str = ""
    ) -> ActionResult:
        user = (getattr(self.cfg, "github_user", "") or "").strip()
        page = (page or "").lower()
        repo = re.sub(
            r"\b(my|the|repo|repository|repositories|on github)\b", " ", repo or ""
        )
        repo = re.sub(r"\s+", " ", repo).strip()
        if page in {"new", "new repository", "create"}:
            if repo:
                # GitHub fills the form from the address; you press Create.
                name = re.sub(r"[^A-Za-z0-9._-]+", "-", repo).strip("-")
                query = f"name={quote_plus(name)}"
                if visibility in {"private", "public"}:
                    query += f"&visibility={visibility}"
                url = f"https://github.com/new?{query}"
                msg = (
                    f"I've opened GitHub's new repository page with the name {name} filled in. "
                    "Check it and press Create repository."
                )
            else:
                url, msg = (
                    "https://github.com/new",
                    "Opening the page to create a new GitHub repository.",
                )
        elif repo and user:
            exact = self._match_repo(user, repo)
            if exact:
                url, msg = (
                    f"https://github.com/{user}/{exact}",
                    f"Opening your {exact} repository.",
                )
            else:
                # Private or not found: GitHub's own filter over your repos.
                url = f"https://github.com/{user}?tab=repositories&q={quote_plus(repo)}"
                msg = f"Opening your GitHub repositories matching {repo}."
        elif repo:
            url = f"https://github.com/search?q={quote_plus(repo)}&type=repositories"
            msg = f"Searching GitHub for {repo}. Set github_user in config to open your own repos."
        elif page in {"repositories", "repos"} and user:
            url, msg = (
                f"https://github.com/{user}?tab=repositories",
                "Opening your repositories.",
            )
        else:
            url = f"https://github.com/{user}" if user else "https://github.com"
            msg = "Opening your GitHub." if user else "Opening GitHub."
        self._open_url(url, None)
        self.last_target = ("site", "github")
        return ActionResult(True, msg, {"url": url})

    def _do_create_code_project(
        self,
        topic: str,
        language: str = "java",
        name: str = "",
        location: str = "desktop",
        content: str = "",
    ) -> ActionResult:
        lang = (language or "java").lower().replace("c plus plus", "c++")
        files = {
            "java": "Main.java",
            "python": "main.py",
            "c": "main.c",
            "c++": "main.cpp",
            "cpp": "main.cpp",
            "javascript": "main.js",
            "html": "index.html",
        }
        filename = files.get(lang, "Main.java")
        if not content.strip():
            raise ActionError("I couldn't write that code. Try again.")
        if not name:
            words = re.findall(r"[a-z0-9]+", topic.lower())
            skip = {
                "a",
                "an",
                "the",
                "to",
                "of",
                "program",
                "code",
                "simple",
                "small",
                "small",
                "in",
                "for",
                "java",
                "python",
                "write",
                "that",
                "which",
            }
            name = (
                " ".join(w.capitalize() for w in words if w not in skip)[:40]
                or "Code Project"
            )
        base = self.policy.location(location or "desktop")
        folder = self._unique(self.policy.child(base, name, kind="folder"))
        folder.mkdir()
        source = folder / filename
        source.write_text(content, encoding="utf-8")
        exe = self.resolve_exe("vs code")
        if exe:
            self.bridge.launch(exe, [str(folder), str(source)])
            where = "and opened it in VS Code"
        else:
            self.bridge.startfile(str(folder))
            where = "and opened the folder"
        self.last_opened_app = "vs code" if exe else None
        self.last_target = ("app", "vs code") if exe else None
        return ActionResult(
            True,
            f"I created {folder.name} on your {base.name} with {filename} {where}.",
            {"path": str(source)},
        )

    def _do_ask_ai(self, question: str, service: str = "chatgpt") -> ActionResult:
        key = _norm(service or "chatgpt").replace(" ", "")
        template = AI_SERVICES.get(key, AI_SERVICES["chatgpt"])
        if key not in AI_SERVICES:
            key = "chatgpt"
        name = display_name(key)
        if "{q}" in template:
            self._open_url(template.format(q=quote_plus(question)), None)
            msg = f"Asking {name}: {question}."
        else:
            self.bridge.set_clipboard(question)
            self._open_url(template, None)
            msg = f"Opening {name}. Your question is copied: press Control V and Enter."
        self.last_target = ("site", key)
        return ActionResult(True, msg)

    def _do_write_code_online(
        self, topic: str, language: str = "java", content: str = ""
    ) -> ActionResult:
        if not content.strip():
            raise ActionError("I couldn't write that code. Try again.")
        lang = (language or "java").lower()
        url = COMPILERS.get(lang, COMPILERS["java"])
        self.bridge.set_clipboard(content)
        self._open_url(url, None)
        self.last_target = ("site", "online compiler")
        return ActionResult(
            True,
            f"I wrote the {display_name(lang)} code and copied it. In the compiler, "
            "click the code area, press Control A, then Control V, and press Run.",
        )

    def _do_play_spotify(self, query: str = "") -> ActionResult:
        if query:
            self.bridge.startfile(f"spotify:search:{quote(query)}")
            self.last_opened_app = "spotify"
            return ActionResult(
                True, f"Searching Spotify for {query}. Press play on the one you want."
            )

        # No song named: open Spotify, wait until it is running, then press play.
        def running() -> bool:
            return any(n.lower() == "spotify.exe" for _, n in self.bridge.processes())

        already = running()
        result = self._do_open_app("spotify")
        if not result.ok:
            return result
        # A cold start of Spotify can take 10-20 s on a laptop.
        deadline = time.monotonic() + 25.0
        while not already and time.monotonic() < deadline and not running():
            time.sleep(0.5)
        if not already and not running():
            return ActionResult(
                True, "Spotify is still starting. Say 'play Spotify' once it's open."
            )
        time.sleep(1.0 if already else 5.0)  # let the player finish loading
        self.bridge.press_key("play_pause", 1)
        return ActionResult(True, "Opening Spotify and pressing play.")

    # ── files ─────────────────────────────────────────────────────────────
    def find_folder(self, name: str) -> Optional[Path]:
        """Find a folder by spoken name in Desktop, Documents, Downloads, home."""
        try:
            return self.policy.location(name)
        except ActionError:
            pass
        low = name.lower().replace("\\", "/")
        root_hint = None
        m = re.match(
            r"^\s*(?:(?:in|inside|from|on) )?(?:my |the )?(desktop|downloads|documents)(?:\s*/\s*|\s+(?:folder\s+)?)(.+)$",
            low,
        )
        if m:  # "desktop/flutter projects", "desktop flutter projects"
            root_hint, low = m.group(1), m.group(2)
        wanted = re.sub(r"\b(my|the|folders?|project|directory)\b", " ", low)
        wanted = re.sub(r"[\s_\-]+", "", wanted)
        if not wanted:
            return None
        roots = self._search_roots(root_hint)
        project = self.policy.project_path()
        if project is not None:
            roots.insert(0, project.parent)
        best: Optional[Path] = None
        best_score = 0.0
        deadline = time.monotonic() + 4.0
        for root in roots:
            for dirpath, dirnames, _ in os.walk(root):
                if time.monotonic() > deadline:
                    break
                depth = len(Path(dirpath).relative_to(root).parts)
                dirnames[:] = [
                    d
                    for d in dirnames
                    if not d.startswith(".")
                    and d.lower() not in _SKIP_DIRS
                    and depth < 3
                ]
                for d in dirnames:
                    squashed = re.sub(r"[\s_\-]+", "", d.lower())
                    if squashed == wanted:
                        score = 1.0
                    elif wanted in squashed:
                        score = 0.85
                    else:
                        score = difflib.SequenceMatcher(None, wanted, squashed).ratio()
                    if score > best_score:
                        candidate = Path(dirpath) / d
                        if not self.policy.is_protected(candidate):
                            best, best_score = candidate, score
                if best_score == 1.0:
                    break
            if best_score == 1.0:
                break
        return best if best_score >= 0.8 else None

    def _do_open_location(self, location: str) -> ActionResult:
        path = self.find_folder(location)
        if path is None:
            raise ActionError(f"I couldn't find a folder called {location}.")
        self.policy.check_path(path)
        self.bridge.startfile(str(path))
        return ActionResult(True, f"Opening {path.name}.", {"path": str(path)})

    def _do_open_in_app(self, target: str, app: str = "vs code") -> ActionResult:
        app_key = self._app_key(app or "vs code")
        if re.match(r"^(my |the )?(openjarvis |open jarvis )?project$", target.lower()):
            folder = self.policy.project_path()
        else:
            folder = self.find_folder(target)
        if folder is None:
            raise ActionError(f"I couldn't find a folder called {target}.")
        folder = self.policy.check_path(folder)
        exe = self.resolve_exe(app_key)
        if exe is None:
            raise ActionError(
                f"I couldn't find {display_name(app_key)} on this computer."
            )
        self.bridge.launch(exe, [str(folder)])
        self.last_opened_app = app_key
        return ActionResult(
            True,
            f"Opening {folder.name} in {display_name(app_key)}.",
            {"path": str(folder)},
        )

    def _folder(self, location: str) -> Path:
        """A known place ("downloads") or any folder found by its name ("java")."""
        try:
            return self.policy.location(location)
        except ActionError:
            found = self.find_folder(location or "")
            if found is None:
                raise
            return self.policy.check_path(found)

    def _do_create_folder(self, name: str, location: str = "desktop") -> ActionResult:
        base = self._folder(location)
        path = self.policy.child(base, name, kind="folder")
        if path.exists():
            return ActionResult(True, f"{path.name} already exists in {base.name}.")
        path.mkdir(parents=False)
        if not path.is_dir():
            return ActionResult(False, "Windows did not create the folder.")
        return ActionResult(
            True, f"Created folder {path.name} in {base.name}.", {"path": str(path)}
        )

    def _unique(self, path: Path) -> Path:
        if not path.exists():
            return path
        for i in range(2, 100):
            candidate = path.with_name(f"{path.stem} ({i}){path.suffix}")
            if not candidate.exists():
                return candidate
        raise ActionError("Too many files with that name already.")

    def _do_create_file(
        self,
        name: str,
        location: str = "desktop",
        content: str = "",
        topic: str = "",
        open_with: str = "",
    ) -> ActionResult:
        clean = self.policy.clean_name(name)
        if not Path(clean).suffix:
            clean += ".txt"
        if Path(clean).suffix.lower() in _CREATE_BLOCKED_EXT:
            raise ActionError(
                "I don't create program or script files that run on double-click."
            )
        base = self._folder(location)
        path = self._unique(self.policy.child(base, clean))
        path.write_text(content or "", encoding="utf-8")
        if not path.is_file():
            return ActionResult(False, "Windows did not create the file.")
        if open_with:
            exe = self.resolve_exe(self._app_key(open_with))
            if exe:
                self.bridge.launch(exe, [str(path)])
                self.last_opened_app = self._app_key(open_with)
                return ActionResult(
                    True,
                    f"Created {path.name} on your {base.name} and opened it in {display_name(self._app_key(open_with))}.",
                    {"path": str(path)},
                )
        if content:
            self.bridge.startfile(str(path))
        return ActionResult(
            True, f"Created {path.name} in {base.name}.", {"path": str(path)}
        )

    def _do_write_note(self, content: str = "", topic: str = "") -> ActionResult:
        if not content.strip():
            raise ActionError("What should I write?")
        folder = (
            self.policy.check_path(self.bridge.known_folder("documents"))
            / "Jarvis Notes"
        )
        folder.mkdir(exist_ok=True)
        path = self._unique(folder / f"note-{datetime.now():%Y%m%d-%H%M}.txt")
        path.write_text(content, encoding="utf-8")
        # Opening a saved file in Notepad instead of typing keystrokes means
        # nothing can ever be typed into the wrong window.
        try:
            self.bridge.launch("notepad.exe", [str(path)])
        except OSError:
            self.bridge.startfile(str(path))
        self.last_opened_app = "notepad"
        return ActionResult(
            True,
            "I wrote it in Notepad and saved it in Documents, Jarvis Notes.",
            {"path": str(path)},
        )

    def _other_drives(self) -> List[Path]:
        """Other disks (D:, E:...) for a second search pass."""
        try:
            import psutil

            home_drive = Path(self.bridge.home()).anchor.lower()
            out = []
            for part in psutil.disk_partitions(all=False):
                root = Path(part.mountpoint)
                if (
                    os.name == "nt"
                    and root.anchor.lower() != home_drive
                    and "cdrom" not in (part.opts or "").lower()
                ):
                    out.append(root)
            return out[:4]
        except Exception:
            return []

    def _search_roots(self, location: Optional[str]) -> List[Path]:
        if location:
            return [self.policy.location(location)]
        roots = []
        for key in ("desktop", "downloads", "documents"):
            try:
                roots.append(self.policy.check_path(self.bridge.known_folder(key)))
            except Exception:
                pass
        roots.append(self.bridge.home())
        return roots

    def find(
        self,
        query: str,
        location: Optional[str] = None,
        limit: int = 10,
        _retry: bool = False,
        strict: bool = False,
    ) -> List[Path]:
        words = [
            w for w in re.findall(r"[\w\-]+", query.lower()) if w not in _FIND_STOPWORDS
        ]
        exts: tuple = ()
        # Only the last type word is the type: "java day 2 pdf" is a PDF whose
        # name has "java" in it, not a .java file.
        types = [w for w in words if w in _FILE_TYPES]
        if types:
            exts = _FILE_TYPES[types[-1]]
            words.remove(types[-1])
        if not words and not exts:
            raise ActionError("What should I look for?")
        deadline = time.monotonic() + 5.0
        seen = set()
        hits: List[Path] = []
        near: List[tuple] = []  # (words matched, path) for "did you mean"

        def has(word: str, name: str) -> bool:
            if word in name:
                return True
            # "networks" ~ "network", "notes" ~ "note"
            return len(word) >= 5 and word.endswith("s") and word[:-1] in name

        roots = [(r, 6) for r in self._search_roots(location)]
        if not location:
            roots += [(r, 4) for r in self._other_drives()]
        for root, max_depth in roots:
            if max_depth == 4 and (hits or near):
                break  # found it at home: don't scan other disks
            if max_depth == 4:
                deadline = max(deadline, time.monotonic() + 4.0)
            for dirpath, dirnames, filenames in os.walk(root):
                if time.monotonic() > deadline:
                    break
                depth = len(Path(dirpath).relative_to(root).parts)
                dirnames[:] = [
                    d
                    for d in dirnames
                    if not d.startswith(".")
                    and not d.startswith("$")
                    and d.lower() not in _SKIP_DIRS
                    and depth < max_depth
                ]
                for fname in filenames:
                    lower = fname.lower()
                    if exts and not lower.endswith(exts):
                        continue
                    matched = sum(1 for w in words if has(w, lower))
                    if words and not matched:
                        continue
                    full = Path(dirpath) / fname
                    if full in seen or self.policy.is_protected(full):
                        continue
                    seen.add(full)
                    if matched == len(words):
                        hits.append(full)
                    elif len(words) > 1:
                        near.append((matched, full))
        # Documents before images, archives and programs; newest first.
        hits.sort(key=lambda p: (_doc_rank(p), -_mtime(p)))
        if not hits and near:
            # Only a part of the name matched. More than half the words means
            # Whisper probably added a wrong word; otherwise it is just "close"
            # ("computer networks" must not open "computer vision").
            near.sort(key=lambda m: (-m[0], _doc_rank(m[1]), -_mtime(m[1])))
            best = near[0][0]
            # Searching ("search for access resume") may show half matches;
            # opening needs more than half, so a wrong file is never opened.
            # Opening: every word must match (one may be missing in a long name).
            if strict:
                good = best >= len(words) - (1 if len(words) >= 4 else 0)
            else:
                good = best * 2 >= len(words)
            if good:
                return [p for n, p in near if n == best][:limit]
            self.last_near = [p for _, p in near[:3]]
        return hits[:limit]

    def _not_found(self, query: str) -> ActionResult:
        near = getattr(self, "last_near", None) or []
        self.last_near = []
        if not near:
            return ActionResult(False, f"I couldn't find {query}.")
        self.last_found = near
        names = ", ".join(p.stem for p in near)
        return ActionResult(
            False,
            f"I couldn't find {query}. The closest I have are: {names}. "
            "Say 'open it' if the first one is right.",
            {"paths": [str(p) for p in near]},
        )

    def _do_find_files(self, query: str, location: str = "") -> ActionResult:
        self.last_near = []
        hits = self.find(query, location or None)
        if not hits:
            return self._not_found(query)
        self.last_found = hits
        top = ", ".join(f"{p.name} in {p.parent.name}" for p in hits[:3])
        more = f" and {len(hits) - 3} more" if len(hits) > 3 else ""
        return ActionResult(
            True,
            f"I found {len(hits)}: {top}{more}. Say 'open it' to open the first one.",
            {"paths": [str(p) for p in hits]},
        )

    def _do_open_file(self, query: str, location: str = "") -> ActionResult:
        if _norm(query) in {"it", "that", "first one", "the first one", "this"}:
            if not self.last_found:
                raise ActionError("Ask me to find a file first.")
            target = self.last_found[0]
        else:
            self.last_near = []
            hits = self.find(query, location or None, strict=True)
            if not hits:
                return self._not_found(query)
            target = hits[0]
        if target.suffix.lower() in _EXECUTABLE_EXT:
            raise ActionError("I don't open programs or scripts by voice.")
        self.policy.check_path(target)
        self.bridge.startfile(str(target))
        return ActionResult(True, f"Opening {target.name}.", {"path": str(target)})

    def _existing_child(self, name: str, location: str) -> Path:
        base = self.policy.location(location)
        wanted = self.policy.clean_name(name).lower()
        for child in base.iterdir():
            if child.name.lower() == wanted or child.stem.lower() == wanted:
                return self.policy.check_path(child)
        raise ActionError(f"There is no {name} in {base.name}.")

    def _do_copy_path(
        self, name: str, destination: str, location: str = "desktop"
    ) -> ActionResult:
        src = self._existing_child(name, location)
        dest_dir = self.policy.location(destination)
        dest = self._unique(self.policy.check_path(dest_dir / src.name))
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)
        return ActionResult(True, f"Copied {src.name} to {dest_dir.name}.")

    def _do_move_path(
        self, name: str, destination: str, location: str = "desktop"
    ) -> ActionResult:
        src = self._existing_child(name, location)
        dest_dir = self.policy.location(destination)
        dest = self.policy.check_path(dest_dir / src.name)
        if dest.exists():
            raise ActionError(f"{src.name} already exists in {dest_dir.name}.")
        shutil.move(str(src), str(dest))
        return ActionResult(True, f"Moved {src.name} to {dest_dir.name}.")

    def _do_rename_path(
        self, name: str, new_name: str, location: str = "desktop"
    ) -> ActionResult:
        src = self._existing_child(name, location)
        clean = self.policy.clean_name(new_name)
        if src.is_file() and not Path(clean).suffix:
            clean += src.suffix
        dest = self.policy.check_path(src.parent / clean)
        if dest.exists():
            raise ActionError(f"{clean} already exists.")
        src.rename(dest)
        return ActionResult(True, f"Renamed {src.name} to {dest.name}.")

    def _do_delete_path(self, name: str, location: str = "desktop") -> ActionResult:
        target = self._existing_child(name, location)
        if target in self.policy.allowed_roots():
            raise ActionError("I won't delete a whole main folder.")
        self.bridge.recycle(target)
        if target.exists():
            return ActionResult(False, f"{target.name} is still there.")
        return ActionResult(True, f"Moved {target.name} to the Recycle Bin.")

    # ── system ────────────────────────────────────────────────────────────
    def _do_volume(
        self, direction: str, steps: Any = 5, level: Any = None
    ) -> ActionResult:
        direction = direction.lower()
        try:
            n = max(1, min(50, int(steps)))
        except (TypeError, ValueError):
            n = 5
        if direction == "set" or level is not None:
            try:
                target = max(0, min(100, int(level)))
            except (TypeError, ValueError):
                raise ActionError("Tell me a volume level between 0 and 100.") from None
            # Each volume key is 2%: go to zero, then up to the level.
            self.bridge.press_key("volume_down", 50)
            if target:
                self.bridge.press_key("volume_up", round(target / 2))
            return ActionResult(True, f"Volume set to {target} percent.")
        if direction in {"up", "increase", "louder"}:
            self.bridge.press_key("volume_up", n)
            return ActionResult(True, "Volume up.")
        if direction in {"down", "decrease", "lower", "quieter"}:
            self.bridge.press_key("volume_down", n)
            return ActionResult(True, "Volume down.")
        if direction in {"mute", "unmute", "toggle"}:
            self.bridge.press_key("volume_mute", 1)
            return ActionResult(True, "Toggled mute.")
        raise ActionError("Say volume up, volume down, or mute.")

    def _do_media(self, command: str) -> ActionResult:
        key = {
            "play": "play_pause",
            "pause": "play_pause",
            "resume": "play_pause",
            "next": "next",
            "skip": "next",
            "previous": "previous",
            "back": "previous",
            "stop": "stop",
        }.get(command.lower())
        if key is None:
            raise ActionError("Say play, pause, next or previous.")
        self.bridge.press_key(key, 1)
        return ActionResult(
            True,
            {
                "play_pause": "Okay.",
                "next": "Next track.",
                "previous": "Previous track.",
                "stop": "Stopped the media.",
            }[key],
        )

    def _do_system_info(self, topic: str) -> ActionResult:
        topics = [
            t.strip() for t in re.split(r"[,;&]| and ", topic.lower()) if t.strip()
        ]
        if len(topics) > 1:  # "cpu and battery": answer every part
            parts = [self._do_system_info(t).message for t in dict.fromkeys(topics)]
            return ActionResult(True, " ".join(parts))
        topic = topic.lower().strip()
        if topic == "battery":
            info = self.bridge.battery()
            if info is None:
                return ActionResult(True, "This computer has no battery.")
            percent, plugged = info
            state = "charging" if plugged else "on battery"
            return ActionResult(True, f"Battery is at {percent:.0f} percent, {state}.")
        if topic in {"disk", "storage", "space"}:
            free, total = self.bridge.disk(self.bridge.home())
            return ActionResult(
                True, f"{free / 1e9:.0f} gigabytes free out of {total / 1e9:.0f}."
            )
        if topic in {"cpu", "ram", "memory", "status", "performance"}:
            cpu, ram = self.bridge.usage()
            return ActionResult(
                True, f"CPU is at {cpu:.0f} percent and memory at {ram:.0f} percent."
            )
        if topic in {"top", "heavy", "optimize", "optimise"}:
            return self._top_processes()
        if topic == "time":
            return ActionResult(
                True, f"It's {datetime.now():%I:%M %p}.".replace(" 0", " ")
            )
        if topic == "date":
            return ActionResult(True, f"Today is {datetime.now():%A, %d %B %Y}.")
        raise ActionError("I can tell you the battery, disk space, time or date.")

    def _top_processes(self) -> ActionResult:
        """What is using the CPU and memory, so you can close the heavy ones."""
        cpu, ram = self.bridge.usage()
        try:
            import psutil

            procs = list(psutil.process_iter(["name", "memory_info"]))
            for p in procs:
                try:
                    p.cpu_percent(None)
                except Exception:
                    pass
            time.sleep(0.5)
            usage: dict = {}
            for p in procs:
                try:
                    name = (p.info.get("name") or "").removesuffix(".exe")
                    if not name or name.lower() in {
                        "system idle process",
                        "system",
                        "idle",
                    }:
                        continue
                    mem = (
                        p.info.get("memory_info").rss
                        if p.info.get("memory_info")
                        else 0
                    )
                    c, m = usage.get(name, (0.0, 0))
                    usage[name] = (c + p.cpu_percent(None), m + mem)
                except Exception:
                    continue
        except Exception:
            usage = {}
        if not usage:
            return ActionResult(
                True, f"CPU is at {cpu:.0f} percent and memory at {ram:.0f} percent."
            )
        by_mem = sorted(usage.items(), key=lambda kv: -kv[1][1])[:3]
        by_cpu = sorted(usage.items(), key=lambda kv: -kv[1][0])[:2]
        mem_text = ", ".join(f"{n} {m / 2**30:.1f} gigabytes" for n, (_, m) in by_mem)
        cpu_text = ", ".join(f"{n} {c:.0f} percent" for n, (c, _) in by_cpu if c >= 1)
        msg = f"CPU is at {cpu:.0f} percent and memory at {ram:.0f} percent. Using the most memory: {mem_text}."
        if cpu_text:
            msg += f" Busiest on the CPU: {cpu_text}."
        msg += " Tell me which one to close, for example 'close Chrome'."
        return ActionResult(True, msg, {"memory": [n for n, _ in by_mem]})

    # ── security pack ──────────────────────────────────────────────────
    @property
    def security(self) -> Any:
        if getattr(self, "_security", None) is None:
            from openjarvis.core.config import get_config_dir
            from openjarvis.desktop.security import SecurityPack

            self._security = SecurityPack(get_config_dir())
        return self._security

    @security.setter
    def security(self, value: Any) -> None:
        self._security = value

    def _do_security(self, op: str, **params: Any) -> ActionResult:
        result = self.security.handle(op, **params)
        return ActionResult(result.ok, result.message, result.data)

    # ── today's list and briefing ───────────────────────────────────────
    @property
    def todo(self) -> Any:
        if self._todo is None:
            from openjarvis.core.config import get_config_dir
            from openjarvis.desktop.today import TodoList

            self._todo = TodoList(get_config_dir() / "today.json")
        return self._todo

    @todo.setter
    def todo(self, value: Any) -> None:
        self._todo = value

    def _do_todo(self, op: str, text: str = "") -> ActionResult:
        op = op.lower()
        if op == "add":
            try:
                item = self.todo.add(text)
            except ValueError:
                raise ActionError("What should I add to your list?") from None
            count = len(self.todo.pending())
            return ActionResult(
                True,
                f"Added {item} to today's list. You have {count} "
                + ("thing" if count == 1 else "things")
                + " on it.",
            )
        if op == "list":
            from openjarvis.desktop.today import _spoken_list

            items = self.todo.pending()
            finished = self.todo.done_today()
            done_text = (
                " Done today: " + _spoken_list(finished) + "." if finished else ""
            )
            if not items:
                return ActionResult(
                    True, "Nothing is pending on your list." + done_text
                )
            return ActionResult(
                True,
                f"Still pending, {len(items)}: "
                + _spoken_list(items)
                + "."
                + done_text,
                {"items": items},
            )
        if op == "done":
            item = self.todo.done(text)
            if item is None:
                return ActionResult(False, f"I couldn't find {text} on your list.")
            left = len(self.todo.pending())
            return ActionResult(
                True,
                f"Nice work. Marked {item} as done."
                + (f" {left} left." if left else " Your list is clear."),
            )
        if op == "clear":
            n = self.todo.clear()
            return ActionResult(True, f"Cleared your list ({n} pending items).")
        raise ActionError("I can add, read, finish or clear your list.")

    def _do_vision(self, op: str, question: str = "") -> ActionResult:
        if self.vision is None:
            raise ActionError(
                "My camera isn't set up. Install it with: uv pip install opencv-python ultralytics"
            )
        op = op.lower()
        if op == "close":
            self.vision.camera.close()
            return ActionResult(True, "Camera off.")
        try:
            if op == "ask":
                answer = self.vision.ask(question)
            else:
                answer = self.vision.identify(question)
        except ImportError:
            raise ActionError(
                "My camera needs OpenCV. Install it with: uv pip install opencv-python ultralytics"
            ) from None
        except RuntimeError as exc:
            raise ActionError(str(exc)) from None
        return ActionResult(True, answer)

    def _do_briefing(self) -> ActionResult:
        if self.briefing_provider is not None:
            try:
                return ActionResult(True, self.briefing_provider())
            except Exception:
                pass
        from openjarvis.desktop.today import briefing

        system: Dict[str, Any] = {}
        try:
            system["cpu"], system["ram"] = self.bridge.usage()
            info = self.bridge.battery()
            if info is not None:
                system["battery"], system["plugged"] = info
        except Exception:
            pass
        return ActionResult(
            True,
            briefing(
                honorific=getattr(self.cfg, "honorific", "boss") or "boss",
                system=system,
                tasks=self.todo.pending(),
            ),
        )

    def _do_window(self, command: str) -> ActionResult:
        command = command.lower().replace(" ", "_")
        keys = WINDOW_SHORTCUTS.get(command)
        if keys is None:
            raise ActionError(
                "I can show the desktop, switch, maximize, minimize or snap windows."
            )
        self.bridge.hotkey(keys)
        said = {
            "show_desktop": "Showing the desktop.",
            "switch": "Switching windows.",
            "task_view": "Here are all your windows.",
            "maximize": "Maximized.",
            "minimize": "Minimized.",
            "snap_left": "Snapped to the left.",
            "snap_right": "Snapped to the right.",
        }
        return ActionResult(True, said.get(command, "Done."))

    def _do_brightness(self, direction: str, level: Any = None) -> ActionResult:
        direction = direction.lower()
        if level is not None or direction == "set":
            try:
                target = int(level)
            except (TypeError, ValueError):
                raise ActionError("Tell me a brightness between 0 and 100.") from None
        else:
            current = self.bridge.get_brightness()
            if current is None:
                raise ActionError(
                    "I can't change the brightness of this screen. It works on laptop displays."
                )
            step = 20
            target = (
                current + step
                if direction in {"up", "increase", "brighter"}
                else current - step
            )
        target = max(0, min(100, target))
        try:
            self.bridge.set_brightness(target)
        except Exception:
            raise ActionError(
                "I can't change the brightness of this screen. It works on laptop displays."
            ) from None
        return ActionResult(True, f"Brightness set to {target} percent.")

    def _do_radio(self, kind: str, state: str) -> ActionResult:
        kind = _norm(kind).replace("-", "").replace(" ", "")
        kind = {"wlan": "wifi", "wireless": "wifi", "bt": "bluetooth"}.get(kind, kind)
        if kind not in {"bluetooth", "wifi"}:
            raise ActionError("I can switch Bluetooth or Wi-Fi.")
        on = _norm(state) in {"on", "enable", "true", "start"}
        name = "Bluetooth" if kind == "bluetooth" else "Wi-Fi"
        page = SETTINGS_PAGES.get(kind) or SETTINGS_PAGES.get("bluetooth")
        try:
            after = self.bridge.set_radio(kind, on)
        except Exception:
            after = ""
        if after == "NONE":
            raise ActionError(f"This PC has no {name} radio I can switch.")
        wanted = "On" if on else "Off"
        if after.lower() == wanted.lower():  # Windows confirmed the new state
            return ActionResult(True, f"{name} is {wanted.lower()}.")
        # Windows refused (airplane mode, policy, missing permission): show the switch.
        if page:
            self.bridge.startfile(page)
        return ActionResult(
            False,
            f"Windows didn't let me switch {name} {wanted.lower()}. "
            "I've opened the settings so you can flip it.",
        )

    def _do_open_settings(self, page: str) -> ActionResult:
        key = (
            _norm(page).replace(" settings", "").replace("settings ", "").strip()
            or "settings"
        )
        uri = SETTINGS_PAGES.get(key)
        if uri is None:
            close = difflib.get_close_matches(
                key, list(SETTINGS_PAGES), n=1, cutoff=0.75
            )
            uri = SETTINGS_PAGES[close[0]] if close else None
            key = close[0] if close else key
        if uri is None:
            raise ActionError(f"I don't know the {page} settings page.")
        self.bridge.startfile(uri)
        return ActionResult(
            True,
            "Opening Settings." if key == "settings" else f"Opening {key} settings.",
        )

    def _do_screenshot(self) -> ActionResult:
        folder = self.bridge.known_folder("screenshots")
        path = folder / f"jarvis-{datetime.now():%Y%m%d-%H%M%S}.png"
        saved = self.bridge.screenshot(path)
        return ActionResult(
            True,
            f"Screenshot saved in {saved.parent.name if saved.suffix else saved.name}.",
            {"path": str(saved)},
        )

    def _do_lock_pc(self) -> ActionResult:
        self.bridge.lock()
        return ActionResult(True, "Locking your computer.")

    def _do_sleep_pc(self) -> ActionResult:
        self.bridge.sleep()
        return ActionResult(True, "Going to sleep.")

    def _do_shutdown_pc(self) -> ActionResult:
        self.bridge.shutdown(restart=False, delay=30)
        return ActionResult(
            True, "Shutting down in 30 seconds. Say 'cancel shutdown' to stop it."
        )

    def _do_restart_pc(self) -> ActionResult:
        self.bridge.shutdown(restart=True, delay=30)
        return ActionResult(
            True, "Restarting in 30 seconds. Say 'cancel shutdown' to stop it."
        )

    def _do_cancel_shutdown(self) -> ActionResult:
        self.bridge.cancel_shutdown()
        return ActionResult(True, "Shutdown cancelled.")


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _doc_rank(path: Path) -> int:
    ext = path.suffix.lower()
    if ext in {".pdf", ".docx", ".doc"}:
        return 0
    if ext in {".txt", ".md", ".pptx", ".ppt", ".xlsx", ".xls", ".csv", ".odt", ".rtf"}:
        return 1
    if ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".mp3"}:
        return 2
    if ext in {".zip", ".rar", ".7z", ".tar", ".gz", ".exe", ".msi", ".iso"}:
        return 4
    return 3
