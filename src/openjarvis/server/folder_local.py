# ruff: noqa: E501
"""Read a folder straight from this computer's disk.

The browser can't open some files (OneDrive "online-only" files, very long
Windows paths, files that change while uploading). Jarvis's server runs on the
same computer, so it can read the folder itself: the person picks it in the
normal Windows "choose a folder" window (or types its path), and the server
walks it with the same rules as the page (build output, caches, binaries and
pictures are left out but listed in the tree).

Only for requests from this computer, and only for a signed-in user.
"""

from __future__ import annotations

import os
import platform
import subprocess
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional, Tuple

SKIP_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "bower_components", ".dart_tool", "build", "dist", "out",
    ".next", ".nuxt", ".svelte-kit", ".angular", ".gradle", ".idea", ".vscode", ".vs", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", "venv", ".venv", "env", ".env", "site-packages",
    "Pods", "DerivedData", ".cxx", ".externalNativeBuild", "target", "bin", "obj", ".cache", "coverage",
    ".terraform", ".serverless", "vendor", ".expo", ".pub-cache", ".fvm", "ephemeral", ".plugin_symlinks",
}
SKIP_EXT = {
    "apk", "aab", "ipa", "exe", "dll", "so", "dylib", "a", "lib", "o", "obj", "class", "jar", "war", "pyc",
    "pyo", "bin", "dat", "db", "sqlite", "sqlite3", "iso", "img", "dmg", "msi", "flat", "dex", "keystore",
    "jks", "p12", "pem", "key", "lock", "tar", "gz", "tgz", "bz2", "xz", "7z", "rar", "mp3", "mp4", "mov",
    "avi", "mkv", "wav", "flac", "ogg", "m4a", "webm", "ttf", "otf", "woff", "woff2", "eot", "ico", "icns",
    "psd", "ai", "sketch", "fig", "map", "pdb", "idb", "ds_store", "log", "tmp", "swp",
}
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "pubspec.lock", "podfile.lock", ".ds_store", "thumbs.db"}
IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "heic"}
DOC_EXT = {"pdf", "docx", "pptx", "xlsx", "doc", "ppt", "xls", "odt", "ods", "odp", "epub"}
MAX_FILE = 10 * 1024 * 1024
MAX_DOC = 40 * 1024 * 1024
MAX_TOTAL = 500 * 1024 * 1024
MAX_FILES = 20000


def _human(n: int) -> str:
    return f"{n} B" if n < 1024 else f"{n / 1024:.0f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"


def skip_reason(rel: str, size: int) -> str:
    base = rel.rsplit("/", 1)[-1].lower()
    if base in SKIP_NAMES:
        return "generated"
    ext = "min.js" if base.endswith(".min.js") else (base.rsplit(".", 1)[-1] if "." in base[1:] else "")
    if ext in SKIP_EXT or ext == "min.js":
        return "binary"
    if ext in IMAGE_EXT:
        return "image"
    if size > (MAX_DOC if ext in DOC_EXT else MAX_FILE):
        return "too large"
    return ""


# ── choosing a folder ───────────────────────────────────────────────────

_PS_PICKER = (
    "Add-Type -AssemblyName System.Windows.Forms;"
    "$f = New-Object System.Windows.Forms.Form -Property @{TopMost=$true; ShowInTaskbar=$false};"
    "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
    "$d.Description = 'Choose a folder for Jarvis to read';"
    "$d.UseDescriptionForTitle = $true;"
    "$d.ShowNewFolderButton = $false;"
    "if ($d.ShowDialog($f) -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.Write($d.SelectedPath) }"
)


def picker_available() -> bool:
    if os.environ.get("JARVIS_FOLDER_PICKER", "auto") == "off":
        return False
    if platform.system() == "Windows":
        return True
    try:
        import tkinter  # noqa: F401

        return bool(os.environ.get("DISPLAY"))
    except Exception:
        return False


def pick_folder() -> Optional[str]:
    """Open the system's folder chooser on this computer. None = cancelled."""
    if platform.system() == "Windows":
        r = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command", _PS_PICKER],
            capture_output=True,
            text=True,
            timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        path = (r.stdout or "").strip()
        return path or None
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        path = filedialog.askdirectory(title="Choose a folder for Jarvis to read")
    finally:
        root.destroy()
    return path or None


# ── reading it ──────────────────────────────────────────────────────────


def read_folder(path: str, extractor) -> Tuple[str, List[Tuple[str, list]], List[str], str, int]:  # noqa: ANN001
    """(folder name, [(path, chunks)], unread paths, tree text, number skipped)."""
    root = os.path.abspath(path)
    if not os.path.isdir(root):
        raise ValueError("That folder doesn't exist on this computer.")
    name = os.path.basename(root.rstrip("\\/")) or root
    tree: List[str] = []
    todo: List[Tuple[str, str, int]] = []
    skipped = 0
    budget = MAX_TOTAL
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
        prefix = name if rel_dir == "." else f"{name}/{rel_dir}"
        for d in sorted(dirnames):
            if d in SKIP_DIRS:
                tree.append(f"{prefix}/{d}/  [skipped: build/cache folder]")
                skipped += 1
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            count += 1
            if count > MAX_FILES:
                break
            full = os.path.join(dirpath, fn)
            rel = f"{prefix}/{fn}"
            try:
                size = os.path.getsize(full)
            except OSError:
                size = 0
            why = skip_reason(rel, size)
            if not why and size > budget:
                why = "folder too large"
            if why:
                tree.append(f"{rel}  ({_human(size)}) [skipped: {why}]")
                skipped += 1
                continue
            budget -= size
            tree.append(f"{rel}  ({_human(size)})")
            todo.append((rel, full, size))

    def one(item: Tuple[str, str, int]):
        rel, full, _size = item
        try:
            with open(full, "rb") as fh:
                data = fh.read()
        except OSError:
            return rel, None
        try:
            _kind, chunks, _w = extractor.extract(rel, data, 1)
        except Exception:
            chunks = []
        return rel, chunks

    files: List[Tuple[str, list]] = []
    unread: List[str] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for rel, chunks in pool.map(one, todo):
            if chunks:
                files.append((rel, chunks))
            else:
                unread.append(rel)
    if count > MAX_FILES:
        tree.append(f"(only the first {MAX_FILES} files were looked at)")
    return name, files, unread, "\n".join(tree), skipped
