"""What Jarvis is allowed to touch.

* Files: anywhere in your user folder (Desktop, Documents, Downloads, OneDrive,
  ...) plus folders you add in ``[desktop] extra_folders``, but never hidden
  system/credential folders such as AppData, .ssh or Jarvis's own config.
* Names coming from speech or from the AI must be plain names: no "..", no
  slashes, no drive letters, no Windows-reserved names.
* Risk: taken from the action catalog, optionally raised by
  ``[desktop] always_confirm``. It can never be lowered.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, List, Optional

from openjarvis.desktop.catalog import ACTION_SPECS, LOCATIONS
from openjarvis.desktop.models import Action, ActionError, Risk

_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_PROTECTED_HOME_PARTS = {
    "appdata",
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".docker",
    ".openjarvis",
    ".git-credentials",
    "ntuser.dat",
}


def _split_csv(value: str) -> List[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


class DesktopPolicy:
    def __init__(self, cfg: Any, bridge: Any) -> None:
        self.cfg = cfg
        self.bridge = bridge
        self._always_confirm = set(_split_csv(getattr(cfg, "always_confirm", "")))

    # ── risk ──────────────────────────────────────────────────────────────
    def risk_for(self, action: Action) -> Risk:
        spec = ACTION_SPECS[action.name]
        if spec.risk == Risk.SAFE and action.name in self._always_confirm:
            return Risk.CONFIRM
        return spec.risk

    # ── validation ────────────────────────────────────────────────────────
    def validate(self, action: Action) -> Action:
        spec = ACTION_SPECS.get(action.name)
        if spec is None:
            raise ActionError(f"I can't do '{action.name}'.")
        allowed = set(spec.required) | set(spec.optional)
        clean = {}
        for key, value in (action.params or {}).items():
            if key not in allowed or value is None:
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                clean[key] = value
            else:
                text = str(value).strip()
                if len(text) > 4000:
                    raise ActionError("That text is too long.")
                if text:
                    clean[key] = text
        missing = [k for k in spec.required if k not in clean]
        if missing:
            raise ActionError(f"I need the {missing[0].replace('_', ' ')}.")
        return Action(action.name, clean, action.source)

    # ── folders ───────────────────────────────────────────────────────────
    def allowed_roots(self) -> List[Path]:
        roots = [self.bridge.home()]
        for key in ("desktop", "documents", "downloads"):
            try:
                roots.append(self.bridge.known_folder(key))
            except Exception:
                pass
        for extra in _split_csv(getattr(self.cfg, "extra_folders", "")):
            roots.append(Path(extra).expanduser())
        project = self.project_path()
        if project is not None:
            roots.append(project)
        out: List[Path] = []
        for root in roots:
            try:
                resolved = root.resolve()
            except OSError:
                continue
            if resolved not in out:
                out.append(resolved)
        return out

    def project_path(self) -> Optional[Path]:
        raw = (getattr(self.cfg, "project_path", "") or "").strip()
        return Path(raw).expanduser() if raw else None

    def is_protected(self, path: Path) -> bool:
        home = self.bridge.home().resolve()
        try:
            rel = path.resolve().relative_to(home)
        except ValueError:
            return False
        return any(part.lower() in _PROTECTED_HOME_PARTS for part in rel.parts)

    def check_path(self, path: Path) -> Path:
        resolved = path.resolve()
        inside = any(
            resolved == root or root in resolved.parents
            for root in self.allowed_roots()
        )
        if not inside:
            raise ActionError("That location is outside the folders I may use.")
        if self.is_protected(resolved):
            raise ActionError("That is a protected system folder, so I won't touch it.")
        return resolved

    def location(self, spoken: Optional[str]) -> Path:
        """Turn "desktop", "my downloads folder", "project" into a folder path."""
        text = (spoken or "desktop").lower().strip()
        text = re.sub(r"\b(my|the|folder|directory|dir)\b", " ", text)
        text = re.sub(r"\s+", " ", text).strip() or "desktop"
        if text in {"project", "openjarvis project", "open jarvis project"}:
            project = self.project_path()
            if project is None:
                raise ActionError(
                    "Set your project folder first: [desktop] project_path in config."
                )
            return self.check_path(project)
        key = LOCATIONS.get(text)
        if key is not None:
            return self.check_path(self.bridge.known_folder(key))
        # A folder name inside Desktop/Documents/Downloads, e.g. "java practice".
        for base_key in ("desktop", "documents", "downloads"):
            base = self.bridge.known_folder(base_key)
            for child in _iter_dirs(base):
                if child.name.lower() == text:
                    return self.check_path(child)
        raw = Path(spoken or "").expanduser()
        if raw.is_absolute():
            return self.check_path(raw)
        raise ActionError(f"I don't know the folder '{spoken}'.")

    @staticmethod
    def clean_name(name: str, *, kind: str = "file") -> str:
        text = (name or "").strip().strip(".").strip()
        text = re.sub(r"\s+", " ", text)
        if not text:
            raise ActionError(f"The {kind} needs a name.")
        if ".." in text or _INVALID_CHARS.search(text):
            raise ActionError(f"'{name}' is not a valid {kind} name.")
        if text.split(".")[0].lower() in _RESERVED:
            raise ActionError(f"'{name}' is reserved by Windows.")
        if len(text) > 120:
            raise ActionError("That name is too long.")
        return text

    def child(self, base: Path, name: str, *, kind: str = "file") -> Path:
        return self.check_path(base / self.clean_name(name, kind=kind))


def _iter_dirs(base: Path):
    try:
        for child in base.iterdir():
            if child.is_dir():
                yield child
    except OSError:
        return
