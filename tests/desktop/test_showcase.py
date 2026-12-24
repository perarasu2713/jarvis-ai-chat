"""The on-screen build view (VS Code, live log window, dashboard)."""

from pathlib import Path

from openjarvis.desktop.forge.showcase import Showcase, tail_args


def make(tmp_path, code="C:/VS/Code.exe", **kw):
    calls, urls = [], []
    show = Showcase(
        lambda exe, args: calls.append((exe, list(args))),
        lambda name: code if name == "vs code" else None,
        open_url=urls.append,
        dashboard_url=lambda: "http://127.0.0.1:5000/",
        find_code_cli=lambda: None,
        **kw,
    )
    return show, calls, urls


def test_vs_code_opens_project_once_then_reuses_the_window(tmp_path):
    show, calls, _ = make(tmp_path)
    f = tmp_path / "Shop"
    show.editor(f, f / "index.html", again=True)
    show.editor(f, f / "app.js", again=True)
    show.edited(f, ["app.js"])
    assert calls[0] == ("C:/VS/Code.exe", ["-n", str(f), str(f / "index.html")])
    assert calls[1] == ("C:/VS/Code.exe", ["-r", str(f / "app.js")])
    assert len(calls) == 3


def test_no_vs_code_means_no_launch(tmp_path):
    show, calls, _ = make(tmp_path, code=None)
    assert show.editor(tmp_path, tmp_path / "a.py") is False and calls == []


def test_log_window_follows_the_real_log_and_opens_once(tmp_path):
    show, calls, _ = make(tmp_path)
    log = show.log(
        tmp_path,
        "Neon's Shop",
        ["12:00:01  Writing index.html", "12:00:05  tests: 3 passed"],
    )
    show.log(tmp_path, "Neon's Shop", ["12:00:09  Edited app.js (search)."])
    assert log.read_text().splitlines()[-1].endswith("Edited app.js (search).")
    shells = [c for c in calls if c[0] == "powershell.exe"]
    assert len(shells) == 1
    script = shells[0][1][-1]
    assert (
        "Get-Content -LiteralPath" in script
        and "-Wait" in script
        and "Neon''s Shop" in script
    )


def test_tail_command_quotes_paths_safely():
    args = tail_args(Path("C:/x/it's; rm -rf/forge.log"), "a'b")
    assert args[:3] == ["-NoProfile", "-NoExit", "-Command"]
    assert "'C:/x/it''s; rm -rf/forge.log'" in args[3].replace("\\", "/")


def test_dashboard_opens_once_per_job_and_can_be_turned_off(tmp_path):
    show, _, urls = make(tmp_path)
    job = object()
    show.dashboard(job)
    show.dashboard(job)
    assert urls == ["http://127.0.0.1:5000/builder"]
    off, calls, urls2 = make(tmp_path, enabled=False)
    off.dashboard(job)
    off.log(tmp_path / "p", "p", ["line"])
    assert urls2 == [] and calls == []


def test_log_window_uses_its_own_console(tmp_path):
    consoles, calls = [], []
    show = Showcase(
        lambda exe, args: calls.append(exe),
        lambda name: None,
        new_console=lambda exe, args: consoles.append(exe),
        find_code_cli=lambda: None,
    )
    show.log(tmp_path, "p", ["line"])
    assert consoles == ["powershell.exe"] and calls == []


def test_prefers_the_code_command_when_installed(tmp_path):
    calls = []
    show = Showcase(
        lambda exe, args: calls.append((exe, args)),
        lambda n: "C:/VS/Code.exe",
        find_code_cli=lambda: "C:/VS/bin/code.cmd",
    )
    show.editor(tmp_path, tmp_path / "a.html", again=True)
    assert calls[0][0] == "C:/VS/bin/code.cmd" and calls[0][1][0] == "-n"
