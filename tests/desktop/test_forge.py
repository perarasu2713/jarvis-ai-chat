# ruff: noqa: E501
"""Jarvis Forge: workspace safety, spec, repair edits, jobs and the pipeline."""

import json
import time

import pytest

from openjarvis.desktop.forge import Forge, JobManager, repair
from openjarvis.desktop.forge import spec as spec_mod
from openjarvis.desktop.forge.stacks import scaffold
from openjarvis.desktop.forge.workspace import (
    UnsafePath,
    Workspace,
    mask,
    split_requirements,
)

# ── workspace ────────────────────────────────────────────────────────


def test_workspace_never_reuses_a_folder_and_blocks_escapes(tmp_path):
    a = Workspace.create(tmp_path, "Neon Shop!")
    b = Workspace.create(tmp_path, "Neon Shop")
    assert a.folder.name == "Neon Shop" and b.folder.name == "Neon Shop 2"
    a.write("static/js/app.js", "x")
    for bad in [
        "../evil.js",
        "C:/Windows/x.js",
        "run.bat",
        ".venv/lib/x.py",
        ".jarvis/spec.json",
        "a/../../b.py",
    ]:
        with pytest.raises(UnsafePath):
            a.path(bad)


def test_env_secret_is_random_ignored_and_masked(tmp_path):
    ws = Workspace.create(tmp_path, "App")
    ws.ensure_env()
    env = (ws.folder / ".env").read_text()
    assert "SECRET_KEY=" in env and "change-me" not in env
    assert ".env" in (ws.folder / ".gitignore").read_text().split()
    assert "change-me" in (ws.folder / ".env.example").read_text()
    assert "SECRET_KEY=***" in mask(env)


def test_only_allow_listed_packages_install_without_asking():
    safe, ask = split_requirements(
        ["fastapi", "uvicorn>=0.30", "left-pad-evil", "git+https://x/y", "# comment"]
    )
    assert safe == ["fastapi", "uvicorn>=0.30"] and ask == [
        "left-pad-evil",
        "git+https://x/y",
    ]


def test_checkpoints_make_changes_undoable(tmp_path):
    ws = Workspace.create(tmp_path, "App")
    ws.write("index.html", "v1")
    assert ws.checkpoint("first") in {"git", "backup"}
    ws.write("index.html", "v2")
    assert ws.checkpoint("second") in {"git", "backup"}


# ── spec ─────────────────────────────────────────────────────────────


def test_stack_choice():
    assert (
        spec_mod.choose_stack(
            "build me a futuristic full-stack e-commerce website with login"
        )
        == "fullstack"
    )
    assert spec_mod.choose_stack("build me a neon portfolio website") == "static"
    assert (
        spec_mod.choose_stack("make a python command-line tool for expenses")
        == "python"
    )


def test_spec_is_normalised_and_protected_files_are_jarvis_owned():
    raw = {
        "name": "Shop",
        "files": [
            {"path": "index.html", "agent": "frontend"},
            {"path": "app/security.py"},
            {"path": "app/routers/cart.py", "agent": "api"},
        ],
    }
    spec = spec_mod.normalise(raw, "fullstack")
    paths = [f["path"] for f in spec["files"]]
    assert "app/security.py" not in paths and "static/index.html" in paths
    assert (
        paths.index("app/models.py")
        < paths.index("app/routers/cart.py")
        < paths.index("app/main.py")
        < paths.index("static/js/api.js")
    )
    assert "tests/e2e_test.py" in paths and spec["entry"] == "run.py"
    assert set(scaffold("fullstack", project="Shop")) >= {
        "app/security.py",
        "app/database.py",
        "tests/conftest.py",
        ".github/workflows/ci.yml",
    }


# ── repair edits ─────────────────────────────────────────────────────


def test_repair_reply_parses_and_applies_targeted_edits():
    reply = """ROOT CAUSE: sorting by a column that doesn't exist
FILE: app/routers/products.py
<<<<<<< SEARCH
    stmt = select(Product).order_by(Product.title)
=======
    stmt = select(Product).order_by(Product.name)
>>>>>>> REPLACE
FILE: static/js/new.js
<<<<<<< FULL
export const x = 1;
>>>>>>> END
PACKAGES: email-validator"""
    plan = repair.parse(reply)
    assert plan.root_cause.startswith("sorting") and plan.packages == [
        "email-validator"
    ]
    assert [e.kind for e in plan.edits] == ["search", "full"]
    src = "def f():\n    stmt = select(Product).order_by(Product.title)\n    return stmt\n"
    new, ok = repair.apply_edit(src, plan.edits[0])
    assert ok and "Product.name" in new and "Product.title" not in new
    # indentation differences still apply; a wrong search doesn't
    loose = repair.Edit(
        "x",
        "search",
        search="stmt = select(Product).order_by(Product.title)",
        replace="stmt = 1",
    )
    assert repair.apply_edit(src, loose)[1]
    assert not repair.apply_edit(
        src, repair.Edit("x", "search", search="nope", replace="y")
    )[1]


# ── jobs ─────────────────────────────────────────────────────────────


class _SlowForge:
    def build(self, job):
        job.folder = None
        ok = job.approve("Run it?", timeout=5)
        job.message = f"approved={ok}"
        for _ in range(50):
            job.check()
            time.sleep(0.02)


def test_job_approval_and_cancel(tmp_path):
    events = []
    mgr = JobManager(
        _SlowForge(), tmp_path / "h.json", notify=lambda k, j: events.append(k)
    )
    job = mgr.start("build", "x")
    for _ in range(100):
        if mgr.waiting:
            break
        time.sleep(0.02)
    for _ in range(100):
        if "ask" in events:
            break
        time.sleep(0.02)
    assert mgr.waiting is job and "ask" in events
    assert mgr.answer(True)
    time.sleep(0.1)
    assert mgr.stop()
    mgr._thread.join(3)
    assert job.status == "cancelled" and "approved=True" in job.message
    assert "finished" in events


# ── the pipeline (static stack, scripted model) ──────────────────────


class ScriptedBrain:
    """Plays the free cloud models: a spec, three files with a bug, then a repair."""

    last_finish = ""

    def __init__(self):
        self.calls = []

    def think_json(self, system, user, **kw):
        self.calls.append("spec")
        return json.dumps(
            {
                "name": "Neon Folio",
                "objective": "portfolio",
                "features": ["projects", "contact"],
                "design": {"style": "neon glass"},
                "files": [
                    {"path": "index.html", "agent": "frontend"},
                    {"path": "css/style.css", "agent": "frontend"},
                    {"path": "js/app.js", "agent": "frontend"},
                ],
            }
        )

    def write(self, prompt, **kw):
        if "debugging agent" in prompt:
            self.calls.append("repair")
            assert "missing file: css/styles.css" in prompt
            return 'ROOT CAUSE: wrong stylesheet name\nFILE: index.html\n<<<<<<< SEARCH\n<link rel="stylesheet" href="css/styles.css">\n=======\n<link rel="stylesheet" href="css/style.css">\n>>>>>>> REPLACE'
        path = prompt.split("Write the COMPLETE content of: ")[1].split("\n")[0]
        self.calls.append(path)
        return {
            "index.html": '```html\n<!doctype html><html><head><link rel="stylesheet" href="css/styles.css"></head><body><h1>Hi</h1><script src="js/app.js"></script></body></html>\n```',
            "css/style.css": "body{background:#000;color:#0ff}",
            "js/app.js": "document.querySelector('h1').textContent = 'Neon';",
        }.get(path, "# README\n")


def test_pipeline_builds_tests_repairs_and_launches(tmp_path):
    opened, edited = [], []
    forge = Forge(
        ScriptedBrain(),
        root=tmp_path,
        open_browser=opened.append,
        open_editor=lambda f, e: edited.append(f),
        browser_tests=False,
    )
    mgr = JobManager(forge, tmp_path / "h.json")
    job = mgr.start("build", "build me a neon portfolio website")
    mgr._thread.join(60)
    st = job.state()
    assert st["status"] == "done", st["message"] + "\n" + "\n".join(st["log"][-15:])
    folder = tmp_path / "Neon Folio"
    assert 'href="css/style.css"' in (folder / "index.html").read_text()
    assert (
        st["repairs"][0]["files"] == ["index.html"]
        and st["repairs"][0]["result"] == "all tests pass"
    )
    assert edited and set(edited) == {folder} and opened and opened[0].startswith("http://127.0.0.1:")  # VS Code shows every file
    assert {s["key"]: s["status"] for s in st["stages"]}["static"] == "done"
    assert mgr.history()[-1]["name"] == "Neon Folio"
    # "fix all errors" on the same project: nothing left to fix
    job2 = mgr.start("fix", "fix all errors", folder=folder)
    mgr._thread.join(60)
    assert job2.status == "done" and job2.repairs == []
    forge.servers.stop_all()


def test_voice_commands_route_to_the_builder():
    from openjarvis.desktop.router import parse_rules

    acceptance = (
        "Hey Jarvis, build me a futuristic full-stack e-commerce website with a premium neon-glassmorphism UI, user authentication, "
        "product catalog, search, filters, shopping cart, wishlist, order management, admin dashboard, and PostgreSQL database. "
        "Connect everything properly, test every feature, fix all errors automatically, and open the finished website in Chrome."
    )
    assert parse_rules(acceptance).action.name == "build_project"
    cases = {
        "Jarvis, create a complete AI-powered healthcare management system.": (
            "build_project",
            None,
        ),
        "Jarvis, develop a real-time chat application.": ("build_project", None),
        "Jarvis, improve the UI of the current project.": ("project_op", "improve"),
        "Jarvis, fix all errors in the project.": ("project_op", "fix"),
        "Jarvis, run all tests and show me the working application.": (
            "project_op",
            "test",
        ),
        "stop building": ("project_op", "cancel"),
        "create a folder called projects": ("create_folder", None),
    }
    for heard, (name, op) in cases.items():
        a = parse_rules(heard).action
        assert (a.name, a.params.get("op")) == (name, op), heard


class _StepForge:
    """A build with 30 safe points; improve() records the change request."""

    def __init__(self):
        self.improved = []

    def build(self, job):
        job.spec = {"name": "Demo", "files": []}
        job.folder = "/tmp"
        for i in range(30):
            job.set_stage("code", "running", f"{i}/30")
            time.sleep(0.02)

    def improve(self, job):
        self.improved.append(job.request)


def test_pause_resume_and_queued_change(tmp_path):
    forge = _StepForge()
    mgr = JobManager(forge, tmp_path / "h.json")
    job = mgr.start("build", "build a demo")
    time.sleep(0.1)
    job.paused.set()
    time.sleep(0.4)
    detail_paused = job.details["code"]
    time.sleep(0.4)
    assert (
        job.details["code"] == detail_paused and job.status == "paused"
    )  # really stopped at a safe point
    assert "paused on" in job.summary()
    mgr.queue_change("make the background darker")
    mgr.queue_change("use a serif font")
    job.paused.clear()
    mgr._thread.join(10)
    assert job.status == "done"
    assert forge.improved == ["make the background darker; use a serif font"]
    assert mgr.current.kind == "improve" and mgr.pending_changes == []


# ── M1-D: the Stage 16 failure, reproduced ───────────────────────────


class NumberCopyingBrain(ScriptedBrain):
    """Copies the '   1| ' line numbers it was shown into SEARCH (what free models did)."""

    def write(self, prompt, **kw):
        if "debugging agent" in prompt:
            self.calls.append("repair")
            return (
                "ROOT CAUSE: wrong stylesheet name\nFILE: index.html\n<<<<<<< SEARCH\n"
                '   1| <!doctype html><html><head><link rel="stylesheet" href="css/styles.css"></head><body><h1>Hi</h1><script src="js/app.js"></script></body></html>\n'
                '=======\n   1| <!doctype html><html><head><link rel="stylesheet" href="css/style.css"></head><body><h1>Hi</h1><script src="js/app.js"></script></body></html>\n>>>>>>> REPLACE'
            )
        return super().write(prompt, **kw)


class MismatchBrain(ScriptedBrain):
    """Edits never match; only the full-file fallback can fix it."""

    def write(self, prompt, **kw):
        if "debugging agent" in prompt:
            self.calls.append("repair")
            return 'ROOT CAUSE: css link\nFILE: index.html\n<<<<<<< SEARCH\n<link href="something-else">\n=======\n<link href="x">\n>>>>>>> REPLACE'
        if "could not be applied" in prompt:
            self.calls.append("full")
            assert "--- index.html ---" in prompt
            return 'FILE: index.html\n<<<<<<< FULL\n<!doctype html><html><head><link rel="stylesheet" href="css/style.css"></head><body><h1>Hi</h1><script src="js/app.js"></script></body></html>\n>>>>>>> END'
        return super().write(prompt, **kw)


@pytest.mark.parametrize("brain_cls", [NumberCopyingBrain, MismatchBrain])
def test_repairs_apply_even_when_the_model_formats_them_badly(tmp_path, brain_cls):
    brain = brain_cls()
    forge = Forge(brain, root=tmp_path, browser_tests=False)
    mgr = JobManager(forge, tmp_path / "h.json")
    job = mgr.start("build", "build me a neon portfolio website")
    mgr._thread.join(60)
    assert job.status == "done", (
        job.message + "\n" + "\n".join(job.state()["log"][-12:])
    )
    assert (
        job.repairs[0]["files"] == ["index.html"]
        and job.repairs[0]["result"] == "all tests pass"
    )
    saved = list((tmp_path / "Neon Folio" / ".jarvis" / "repairs").glob("round1-*.md"))
    assert saved  # the raw model replies are kept for diagnosis
    forge.servers.stop_all()


class HopelessBrain(ScriptedBrain):
    def write(self, prompt, **kw):
        if "debugging agent" in prompt or "could not be applied" in prompt:
            self.calls.append("repair")
            return "ROOT CAUSE: unsure"
        return super().write(prompt, **kw)


def test_honest_report_when_it_cannot_fix_it(tmp_path):
    brain = HopelessBrain()
    forge = Forge(brain, root=tmp_path, browser_tests=False, max_repairs=2)
    mgr = JobManager(forge, tmp_path / "h.json")
    job = mgr.start("build", "build me a neon portfolio website")
    mgr._thread.join(60)
    assert job.status == "failed"
    assert "2 repair round(s)" in job.message and "What I tried" in job.message
    assert "missing file: css/styles.css" in job.message
    assert (
        job.repairs[1]["signature"] == job.repairs[0]["signature"]
    )  # second round knew it repeated
    forge.servers.stop_all()


def test_interrupted_build_is_offered_and_resumed(tmp_path):
    """Jarvis closed mid-build: next start finds it; 'continue' writes the missing files, tests, repairs."""
    brain = ScriptedBrain()
    forge = Forge(brain, root=tmp_path, browser_tests=False)
    mgr = JobManager(forge, tmp_path / "h.json")
    job = mgr.start("build", "build me a neon portfolio website")
    for _ in range(200):  # stop it while it is writing code (like closing Jarvis)
        if job.stage == "code" and len(brain.calls) >= 2:
            break
        time.sleep(0.01)
    # Really stop the first build (Jarvis closed). Without this it kept running in
    # the background and could write the "missing" file itself on a slower PC.
    saved = dict(job.__dict__)
    mgr.stop()
    mgr._thread.join(30)
    job.status, job.stage = "running", saved["stage"]
    mgr._save_active(job)  # what the running assistant last saved
    folder = tmp_path / "Neon Folio"
    (folder / "js" / "app.js").unlink(missing_ok=True)  # a file it never got to

    # a new Jarvis starts
    mgr2 = JobManager(
        Forge(ScriptedBrain(), root=tmp_path, browser_tests=False), tmp_path / "h.json"
    )
    info = mgr2.interrupted()
    assert info and info["folder"] == str(folder) and info["name"] == "Neon Folio"
    assert (
        mgr2.history()[-1]["status"] == "interrupted" and mgr2.last_folder() == folder
    )
    assert mgr2.interrupted() is None  # offered once
    resumed = mgr2.start("fix", "continue building", folder=folder)
    mgr2._thread.join(60)
    assert resumed.status == "done", (
        resumed.message + "\n" + "\n".join(resumed.state()["log"][-10:])
    )
    assert (folder / "js" / "app.js").exists()
    assert any("(resumed)" in line for line in resumed.state()["log"])
    mgr._thread.join(60)
    forge.servers.stop_all()


# ── M1.1: a model answered "OK" instead of code (Stage M1 live test) ─


class GatewayOkBrain(ScriptedBrain):
    """Like the real Brain: validate=... rejects an answer; here every model says "OK"
    for js/app.js during the first build pass (quota/gateway trouble), then recovers."""

    def __init__(self):
        super().__init__()
        self.broken = True

    def write(self, prompt, *, validate=None, local=True, **kw):
        if "debugging agent" in prompt:
            raise AssertionError("placeholders must be rewritten, not patched")
        if "Write the COMPLETE content of: js/app.js" in prompt and self.broken:
            self.broken = False  # the next attempt (repair stage) gets a real model
            out = "OK"
        else:
            out = super().write(prompt, **kw).replace("css/styles.css", "css/style.css")
        if validate is not None and not validate(out):
            raise RuntimeError(f"no online model gave a usable answer ({out!r})")
        return out


def test_ok_answers_never_become_project_files(tmp_path):
    from openjarvis.desktop.forge.codegen import looks_like_file

    assert not looks_like_file("app/main.py", "OK")
    assert not looks_like_file("static/index.html", "I'm sorry, I can't help with that.")
    assert looks_like_file("app/main.py", "from fastapi import FastAPI\napp = FastAPI()\n")

    forge = Forge(GatewayOkBrain(), root=tmp_path, browser_tests=False)
    mgr = JobManager(forge, tmp_path / "h.json")
    job = mgr.start("build", "build me a neon portfolio website")
    mgr._thread.join(60)
    log = job.state()["log"]
    assert job.status == "done", job.message + "\n" + "\n".join(log[-12:])
    app_js = (tmp_path / "Neon Folio" / "js" / "app.js").read_text()
    assert "textContent" in app_js  # real code, not "OK"
    assert any("retry it in the repair stage" in line for line in log)
    assert job.repairs[0]["root_cause"] == "1 file(s) had no real code" and job.repairs[0]["files"] == ["js/app.js"]
    forge.servers.stop_all()


def test_missing_test_browser_skips_instead_of_burning_repair_rounds():
    from openjarvis.desktop.forge.testing import _NO_BROWSER

    assert _NO_BROWSER.search("E   ModuleNotFoundError: No module named 'playwright'")
    assert _NO_BROWSER.search("BrowserType.launch: Executable doesn't exist at /x/chrome")
    assert not _NO_BROWSER.search("AssertionError: expected 'Hi, Demo User'")


class WorseThenBetterBrain(ScriptedBrain):
    """Round 1 'fixes' the link but breaks two more (like ShopSphere's round 1);
    round 2 makes a correct fix. Round 1 must be rolled back."""

    def __init__(self):
        super().__init__()
        self.rounds = 0

    def write(self, prompt, **kw):
        if "debugging agent" in prompt:
            self.rounds += 1
            self.calls.append("repair")
            if self.rounds == 1:
                return (
                    "ROOT CAUSE: bad guess\nFILE: index.html\n<<<<<<< SEARCH\n"
                    '<link rel="stylesheet" href="css/styles.css">\n=======\n'
                    '<link rel="stylesheet" href="css/a.css"><link rel="stylesheet" href="css/b.css">'
                    '<script src="js/c.js"></script>\n>>>>>>> REPLACE'
                )
            assert "css/a.css" not in prompt.split("FILES")[-1]  # it sees the restored file
            return super().write(prompt, **kw)
        return super().write(prompt, **kw)


def test_a_round_that_makes_it_worse_is_rolled_back(tmp_path):
    brain = WorseThenBetterBrain()
    forge = Forge(brain, root=tmp_path, browser_tests=False)
    mgr = JobManager(forge, tmp_path / "h.json")
    job = mgr.start("build", "build me a neon portfolio website")
    mgr._thread.join(60)
    log = job.state()["log"]
    assert job.status == "done", job.message + "\n" + "\n".join(log[-12:])
    assert job.repairs[0]["result"].startswith("rolled back (1 -> ")
    assert any("made it worse" in line and "undid it" in line for line in log)
    html = (tmp_path / "Neon Folio" / "index.html").read_text()
    assert "css/a.css" not in html and "css/style.css" in html
    forge.servers.stop_all()


class PartlyMatchingBrain(ScriptedBrain):
    """One edit applies (app.js), the index.html edit doesn't: the whole
    index.html must still be requested (ShopSphere rounds 2-4)."""

    def write(self, prompt, **kw):
        if "debugging agent" in prompt:
            self.calls.append("repair")
            return (
                "ROOT CAUSE: css link\nFILE: js/app.js\n<<<<<<< SEARCH\ntextContent\n=======\ntextContent\n>>>>>>> REPLACE\n"
                'FILE: index.html\n<<<<<<< SEARCH\n<link href="nope">\n=======\n<link href="x">\n>>>>>>> REPLACE'
            )
        if "could not be applied" in prompt:
            self.calls.append("full")
            assert "--- index.html ---" in prompt
            return 'FILE: index.html\n<<<<<<< FULL\n<!doctype html><html><head><link rel="stylesheet" href="css/style.css"></head><body><h1>Hi</h1><script src="js/app.js"></script></body></html>\n>>>>>>> END'
        return super().write(prompt, **kw)


def test_unmatched_file_gets_a_full_rewrite_even_when_another_edit_applied(tmp_path):
    brain = PartlyMatchingBrain()
    forge = Forge(brain, root=tmp_path, browser_tests=False)
    mgr = JobManager(forge, tmp_path / "h.json")
    job = mgr.start("build", "build me a neon portfolio website")
    mgr._thread.join(60)
    assert job.status == "done", job.message + "\n" + "\n".join(job.state()["log"][-12:])
    assert "full" in brain.calls and "index.html" in job.repairs[0]["files"]
    forge.servers.stop_all()


def test_static_check_finds_imports_and_fetches_of_missing_files(tmp_path):
    """Forge Portfolio live run: app.js loaded js/data/projects.js, which was never written."""
    from openjarvis.desktop.forge import testing
    from openjarvis.desktop.forge.workspace import Workspace

    ws = Workspace(tmp_path)
    (tmp_path / "js").mkdir()
    (tmp_path / "js" / "app.js").write_text(
        "import { projects } from './data/projects.js';\n"
        "import { ui } from './ui.js';\n"
        "fetch('data/skills.json').then(r => r.json());\n"
        "import('https://cdn.example.com/x.js');\n"
    )
    (tmp_path / "js" / "ui.js").write_text("export const ui = { show(el) { el.hidden = false; } };\n")
    (tmp_path / "index.html").write_text('<!doctype html><script type="module" src="js/app.js"></script>')
    lv = testing.static_checks(ws, "static")
    msgs = [p.message for p in lv.problems]
    assert any("imports a missing file: ./data/projects.js" in m for m in msgs), msgs
    assert any("fetches a missing file: data/skills.json" in m for m in msgs), msgs
    assert not any("ui.js" in m or "cdn.example.com" in m for m in msgs), msgs


def test_only_ui_polish_left_counts_as_working():
    from openjarvis.desktop.forge import testing
    from openjarvis.desktop.forge.orchestrator import _only_ux

    ux = testing.Level("browser")
    ux.fail("UX on /: 2 form field(s) have no label")
    broken = testing.Level("backend")
    broken.fail("GET /api/products -> 500")
    assert _only_ux([ux]) and not _only_ux([ux, broken]) and not _only_ux([testing.Level("static")])


# ── Neon Portfolio (M2 live test): "Done" for a page that rendered empty ──


def _site(tmp_path, files):
    from openjarvis.desktop.forge.workspace import Workspace

    for rel, body in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(body)
    return Workspace(tmp_path)


def test_css_and_js_that_dont_match_the_html_are_caught(tmp_path):
    from openjarvis.desktop.forge import testing

    ws = _site(tmp_path, {
        "index.html": '<!doctype html><html lang="en"><head><title>A</title><link rel="stylesheet" href="css/style.css"></head>'
        '<body><header class="header"><a class="brand">A</a><nav class="nav"><ul class="nav__list"><li>x</li></ul></nav>'
        '<button class="theme-btn" id="themeToggle">Theme</button></header><main class="page"><div id="app"></div></main>'
        '<footer class="footer">f</footer><script src="js/app.js"></script></body></html>',
        "css/style.css": "body{background:#000}.site-header{display:flex}.main-nav ul{list-style:none}.btn-theme{color:red}.gallery{display:grid}",
        "js/app.js": "document.addEventListener('DOMContentLoaded', () => { const g = document.getElementById('project-grid'); if (!g) return; g.textContent = 'x'; });\n",
    })
    msgs = [p.message for p in testing.static_checks(ws, "static").problems]
    assert any("The CSS doesn't match the HTML" in m and "nav__list" in m for m in msgs), msgs
    assert any("#project-grid" in m for m in msgs), msgs


def test_matching_css_and_js_pass(tmp_path):
    from openjarvis.desktop.forge import testing

    ws = _site(tmp_path, {
        "index.html": '<!doctype html><html lang="en"><head><title>A</title><link rel="stylesheet" href="css/style.css"></head>'
        '<body><header class="site-header"><nav class="main-nav"><a class="link">x</a></nav></header>'
        '<main><div id="grid" class="gallery"></div></main><button class="btn" id="go">Go</button><script src="js/app.js"></script></body></html>',
        "css/style.css": ".site-header{display:flex}.main-nav{gap:1rem}.link{color:#0ff}.gallery{display:grid}.btn{padding:1rem}.card{padding:1rem}",
        "js/app.js": "document.addEventListener('DOMContentLoaded', () => {\n  const g = document.getElementById('grid');\n"
        "  const el = document.createElement('div'); el.className = 'card'; el.id = 'first'; g.append(el);\n"
        "  document.querySelector('#first').classList.add('card');\n});\n",
    })
    assert testing.static_checks(ws, "static").ok


def test_visual_review_reply_is_parsed():
    from openjarvis.desktop.forge.orchestrator import parse_visual_review

    assert parse_visual_review('Sure! {"score": 3, "defects": ["main area is empty", "nav shows bullets"]}') == (
        3, ["main area is empty", "nav shows bullets"])
    assert parse_visual_review('{"score": 12.4, "defects": []}') == (10, [])
    with pytest.raises(ValueError):
        parse_visual_review("looks great")


def test_static_sites_are_planned_small_and_page_first():
    raw = {"name": "Neon", "files": [{"path": p, "agent": "frontend"} for p in (
        "js/router.js", "js/ui.js", "js/projects.js", "js/contact.js", "js/data.js", "css/style.css", "js/app.js", "index.html")]
        + [{"path": "README.md", "agent": "docs"}]}
    out = spec_mod.normalise(raw, "static")
    paths = [f["path"] for f in out["files"]]
    assert len(paths) <= 6 and paths[0] == "index.html" and paths[-1] == "README.md"
    assert {"index.html", "css/style.css", "js/app.js", "README.md"} <= set(paths)
