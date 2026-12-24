# ruff: noqa: E501  (fixed PowerShell command strings)
"""Thin layer over Windows APIs.

Everything that touches the operating system goes through ``OSBridge`` so the
action logic can be tested with a fake bridge on any machine, and so there is
exactly one place to audit what Jarvis can do to the computer.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

IS_WINDOWS = sys.platform == "win32"

# Windows "known folder" IDs. Using them (instead of ~/Desktop) follows
# OneDrive redirection, e.g. C:\Users\<you>\OneDrive\Desktop.
_KNOWN_FOLDER_IDS = {
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
    "screenshots": "{B7BEDE81-DF94-4682-A7D8-57A52620B86F}",
}
_FALLBACK_NAMES = {
    "desktop": "Desktop",
    "documents": "Documents",
    "downloads": "Downloads",
    "pictures": "Pictures",
    "music": "Music",
    "videos": "Videos",
    "screenshots": "Pictures/Screenshots",
}

# Virtual-key codes for media/volume keys.
VK = {
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "volume_mute": 0xAD,
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
}


def _windows_known_folder(key: str) -> Optional[Path]:
    if not IS_WINDOWS or key not in _KNOWN_FOLDER_IDS:
        return None
    import ctypes
    import uuid
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    u = uuid.UUID(_KNOWN_FOLDER_IDS[key])
    guid = GUID(
        u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:])
    )
    out = ctypes.c_wchar_p()
    try:
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(guid), 0, None, ctypes.byref(out)
        )
        if hr != 0 or not out.value:
            return None
        return Path(out.value)
    finally:
        if out:
            ctypes.windll.ole32.CoTaskMemFree(out)


class OSBridge:
    """Real operating-system operations (Windows first, best effort elsewhere)."""

    def home(self) -> Path:
        return Path.home()

    def known_folder(self, key: str) -> Path:
        if key == "home":
            return self.home()
        found = _windows_known_folder(key)
        if found is not None:
            return found
        home = self.home()
        name = _FALLBACK_NAMES.get(key, key)
        onedrive = home / "OneDrive" / name
        if onedrive.exists():
            return onedrive
        return home / name

    # -- launching ---------------------------------------------------------
    def startfile(self, target: str) -> None:
        """Open a file, folder, app name (App Paths) or URI like Explorer would."""
        if IS_WINDOWS:
            os.startfile(target)  # type: ignore[attr-defined]  # noqa: S606
        else:  # pragma: no cover - development on Linux/macOS
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, target])  # noqa: S603

    def launch(self, exe: str, args: Sequence[str] = ()) -> None:
        subprocess.Popen([exe, *args], close_fds=True)  # noqa: S603

    def open_url(self, url: str, browser_exe: Optional[str] = None) -> None:
        if browser_exe:
            self.launch(browser_exe, [url])
        else:
            webbrowser.open(url, new=2)

    def which(self, name: str) -> Optional[str]:
        return shutil.which(name)

    def start_apps(self) -> List[Tuple[str, str]]:
        """Every app in the Start menu as (name, AppID), Store apps included.

        Uses PowerShell's built-in ``Get-StartApps`` -- a fixed, read-only
        command, never anything the AI wrote.
        """
        if not IS_WINDOWS:
            return []
        import json

        out = subprocess.run(  # noqa: S603
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data = json.loads(out.stdout or "[]")
        if isinstance(data, dict):
            data = [data]
        return [
            (str(d.get("Name", "")), str(d.get("AppID", "")))
            for d in data
            if d.get("Name") and d.get("AppID")
        ]

    def launch_start_app(self, app_id: str) -> None:
        self.startfile(f"shell:AppsFolder\\{app_id}")

    def fetch_text(self, url: str, timeout: float = 6.0) -> str:
        """Download a public web page (used to find a YouTube video to play)."""
        from urllib.request import Request, urlopen

        req = Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - https only, fixed host
            return resp.read(2_000_000).decode("utf-8", "replace")

    # -- processes ---------------------------------------------------------
    def processes(self) -> List[Tuple[int, str]]:
        import psutil

        out = []
        for proc in psutil.process_iter(["pid", "name"]):
            name = proc.info.get("name") or ""
            if name:
                out.append((proc.info["pid"], name))
        return out

    def _top_windows(self) -> List[Tuple[int, int, str]]:
        """Visible top-level windows as (hwnd, pid, title)."""
        if not IS_WINDOWS:
            return []
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found: List[Tuple[int, int, str]] = []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.append((int(hwnd), int(pid.value), buf.value))
            return True

        user32.EnumWindows(proto(callback), 0)
        return found

    def terminate(self, pid: int) -> None:
        """Close an app politely (like clicking X), so it can ask to save.

        Sends WM_CLOSE to the app's windows instead of killing the process.
        Raises if the process has no window to close.
        """
        import ctypes

        windows = [h for h, p, _ in self._top_windows() if p == pid]
        if not windows:
            raise RuntimeError("no window")
        for hwnd in windows:
            ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE

    def _focus(self, hwnd: int) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        user32.keybd_event(0x12, 0, 0, 0)  # tap Alt: lets us take focus
        user32.keybd_event(0x12, 0, 2, 0)
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.25)

    def close_tab(self, word: str) -> int:
        """Close the browser tab showing ``word`` (e.g. YouTube) with Ctrl+W.

        A browser window's title is its active tab, so this finds windows of
        Chrome/Edge/Firefox/Brave whose title mentions the site.
        """
        import ctypes

        import psutil

        browsers = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"}
        closed = 0
        wanted = [
            w
            for w in re.findall(r"[a-z0-9+#]+", word.lower())
            if w not in {"the", "a", "my", "tab", "page", "website", "site", "window"}
        ]
        for hwnd, pid, title in self._top_windows():
            low = title.lower()
            # Word order doesn't matter: "online java compiler" matches
            # "Java Online Compiler - Programiz - Google Chrome".
            if not wanted or not all(w in low for w in wanted):
                continue
            try:
                name = psutil.Process(pid).name().lower()
            except Exception:
                continue
            if name not in browsers:
                continue
            self._focus(hwnd)
            user32 = ctypes.windll.user32
            user32.keybd_event(0x11, 0, 0, 0)  # Ctrl
            user32.keybd_event(0x57, 0, 0, 0)  # W
            user32.keybd_event(0x57, 0, 2, 0)
            user32.keybd_event(0x11, 0, 2, 0)
            closed += 1
            time.sleep(0.2)
        return closed

    def set_clipboard(self, text: str) -> None:
        subprocess.run(  # noqa: S603, S607 - fixed Windows tool
            ["clip.exe"],
            input=text.encode("utf-16-le"),
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    # -- files -------------------------------------------------------------
    def recycle(self, path: Path) -> None:
        """Move to the Recycle Bin (never a permanent delete)."""
        if not IS_WINDOWS:  # pragma: no cover
            raise RuntimeError("Recycle Bin is only supported on Windows")
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR),
                ("fFlags", ctypes.c_uint16),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wintypes.LPCWSTR),
            ]

        fo_delete = 3
        flags = 0x40 | 0x10 | 0x04 | 0x400  # ALLOWUNDO|NOCONFIRM|SILENT|NOERRORUI
        op = SHFILEOPSTRUCTW(
            None, fo_delete, str(path) + "\0\0", None, flags, False, None, None
        )
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if rc != 0 or op.fAnyOperationsAborted:
            raise RuntimeError(f"Windows could not recycle it (code {rc})")

    # -- keys / power --------------------------------------------------------
    def press_key(self, key: str, times: int = 1) -> None:
        if not IS_WINDOWS:  # pragma: no cover
            raise RuntimeError("Media keys are only supported on Windows")
        import ctypes

        vk = VK[key]
        for _ in range(max(1, times)):
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
            time.sleep(0.02)

    def hotkey(self, keys: Sequence[int]) -> None:
        """Press a fixed key combination (e.g. Win+D), then release it."""
        if not IS_WINDOWS:  # pragma: no cover
            raise RuntimeError("Shortcuts are only supported on Windows")
        import ctypes

        user32 = ctypes.windll.user32
        for vk in keys:
            user32.keybd_event(vk, 0, 0, 0)
        for vk in reversed(keys):
            user32.keybd_event(vk, 0, 2, 0)

    def get_brightness(self) -> Optional[int]:
        out = subprocess.run(  # noqa: S603, S607 - fixed read-only command
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            return int((out.stdout or "").strip().splitlines()[0])
        except (ValueError, IndexError):
            return None

    def set_brightness(self, level: int) -> None:
        level = max(0, min(100, int(level)))
        subprocess.run(  # noqa: S603, S607 - fixed command, integer argument
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{level})",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def set_radio(self, kind: str, on: bool) -> str:
        """Switch Bluetooth or Wi-Fi on/off through Windows' own radio API.

        Returns the radio's state afterwards ("On"/"Off"), or "NONE" when the
        PC has no such radio. The script is fixed; only two whitelisted words
        are filled in.
        """
        kind = {"bluetooth": "Bluetooth", "wifi": "WiFi"}[kind]
        state = "On" if on else "Off"
        out = subprocess.run(  # noqa: S603, S607 - fixed script, whitelisted words
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                _RADIO_PS.replace("{KIND}", kind).replace("{STATE}", state),
            ],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        lines = [x.strip() for x in (out.stdout or "").splitlines() if x.strip()]
        if not lines:
            raise RuntimeError((out.stderr or "no answer").strip()[:200])
        return lines[-1]

    def usage(self) -> Tuple[float, float]:
        """(CPU %, RAM %)."""
        import psutil

        return float(psutil.cpu_percent(interval=0.3)), float(
            psutil.virtual_memory().percent
        )

    def lock(self) -> None:
        import ctypes

        if not ctypes.windll.user32.LockWorkStation():
            raise RuntimeError("Windows refused to lock the workstation")

    def sleep(self) -> None:
        import ctypes

        ctypes.windll.powrprof.SetSuspendState(False, True, False)

    def shutdown(self, restart: bool = False, delay: int = 30) -> None:
        flag = "/r" if restart else "/s"
        subprocess.run(  # noqa: S603, S607
            ["shutdown", flag, "/t", str(int(delay))], check=True
        )

    def cancel_shutdown(self) -> None:
        subprocess.run(["shutdown", "/a"], check=True)  # noqa: S603, S607

    # -- info ----------------------------------------------------------------
    def battery(self) -> Optional[Tuple[float, bool]]:
        import psutil

        info = psutil.sensors_battery()
        if info is None:
            return None
        return float(info.percent), bool(info.power_plugged)

    def disk(self, path: Path) -> Tuple[int, int]:
        usage = shutil.disk_usage(path)
        return usage.free, usage.total

    def screenshot(self, path: Path) -> Path:
        try:
            from PIL import ImageGrab

            image = ImageGrab.grab(all_screens=True)
            path.parent.mkdir(parents=True, exist_ok=True)
            image.save(path)
            return path
        except ImportError:
            if not IS_WINDOWS:  # pragma: no cover
                raise
            # Win + PrintScreen: Windows saves to Pictures\Screenshots itself.
            import ctypes

            user32 = ctypes.windll.user32
            user32.keybd_event(0x5B, 0, 0, 0)  # LWIN down
            user32.keybd_event(0x2C, 0, 0, 0)  # PRINT SCREEN
            user32.keybd_event(0x2C, 0, 2, 0)
            user32.keybd_event(0x5B, 0, 2, 0)
            return self.known_folder("screenshots")


# Windows.Devices.Radios from PowerShell 5.1 (WinRT async calls need AsTask).
_RADIO_PS = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
Function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioState,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$r = $radios | Where-Object { $_.Kind -eq '{KIND}' } | Select-Object -First 1
if (-not $r) { 'NONE'; exit }
Await ($r.SetStateAsync('{STATE}')) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
Start-Sleep -Milliseconds 400
[string]$r.State
"""
