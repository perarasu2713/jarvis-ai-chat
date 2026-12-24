# ruff: noqa: E501
"""The Forge orchestrator: runs the whole pipeline and reports every step.

    build   : spec -> design -> scaffold -> code -> install -> test -> repair -> CI/git -> launch
    fix     : test -> repair -> launch            ("Jarvis, fix all errors in the project")
    improve : targeted change -> test -> repair -> launch   ("improve the UI", "add a wishlist")
    test    : all test levels, report, launch if green      ("run all tests")
    run     : start the app and open it                      ("show me the working application")

Nothing is declared working without a passing re-run of the tests.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from openjarvis.desktop.forge import codegen, repair, testing
from openjarvis.desktop.forge import spec as spec_mod
from openjarvis.desktop.forge.jobs import Job
from openjarvis.desktop.forge.stacks import PROTECTED, requirements, scaffold
from openjarvis.desktop.forge.workspace import (
    Servers,
    UnsafePath,
    Workspace,
    free_port,
    http_get,
    pip_install,
    run_cmd,
    split_requirements,
    venv_python,
)

_CHANGE_PROMPT = """You are the senior engineer of JARVIS Forge, improving an existing project.
User's change request: {request}
Project spec: {spec}
Make the change completely and well (for UI work: real design quality, responsive, accessible), touching only what is needed.
Read-only files (never edit): {protected}
PROJECT FILES:
{files}

Answer with edit blocks only:
ROOT CAUSE: <one sentence: what you will change>
FILE: <relative path>
<<<<<<< SEARCH
<exact current lines>
=======
<new lines>
>>>>>>> REPLACE
New files or full rewrites of short files:
FILE: <path>
<<<<<<< FULL
<entire file>
>>>>>>> END"""


VISUAL_PROMPT = """You are a strict senior web designer reviewing a screenshot of a website a junior just built.
{brief}
Score how finished and professional it looks, 0-10:
0-2 broken (blank, unstyled HTML, missing main content), 3-4 clearly unfinished (raw lists, default grey buttons,
no layout, big empty areas), 5-6 works but plain or messy, 7-8 good, 9-10 excellent.
List concrete visible defects only (what you SEE: empty areas, unstyled elements, overlap, cut-off text, poor
contrast, missing planned features). Do not invent problems.
Reply with JSON only: {{"score": <0-10>, "defects": ["<short defect>", ...]}}"""


def parse_visual_review(raw: str) -> "tuple[int, List[str]]":
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        raise ValueError("no JSON in the visual review")
    data = json.loads(m.group(0))
    score = max(0, min(10, int(round(float(data.get("score", -1))))))
    defects = [str(d)[:200] for d in (data.get("defects") or []) if str(d).strip()]
    return score, defects


def _only_ux(levels: List[Any]) -> bool:
    """True when every remaining problem is a UI/UX polish item (all features work)."""
    problems = testing.all_problems(levels, 99)
    return bool(problems) and all(p.message.startswith("UX") for p in problems)


class Forge:
    def __init__(
        self,
        brain: Any,
        *,
        root: Path,
        servers: Optional[Servers] = None,
        open_editor: Optional[Callable[[Path, Path], None]] = None,
        open_browser: Optional[Callable[[str], None]] = None,
        auto_run: bool = False,
        max_repairs: int = 4,
        database_url: str = "",
        browser_tests: bool = True,
    ) -> None:
        self.brain = brain
        self.root = Path(root)
        self.servers = servers or Servers()
        self.open_editor = open_editor or (lambda folder, entry: None)
        self.open_browser = open_browser or (lambda url: None)
        self._unmatched: List[str] = []
        self.auto_run = auto_run
        self.max_repairs = max_repairs
        self.database_url = database_url
        self.browser_tests = browser_tests
        self._static: Dict[str, Any] = {}

    # ── public jobs ──────────────────────────────────────────────────
    def build(self, job: Job) -> None:
        request = job.request
        stack = spec_mod.choose_stack(request)
        job.set_stage("spec")
        job.note(f"Requirement analysis: stack = {stack}.")
        def usable(out: str) -> bool:
            try:
                data = spec_mod.parse_json(out)
            except Exception:
                return False
            return isinstance(data, dict) and bool(data.get("name") or data.get("files"))

        try:
            raw = self.brain.think_json(
                spec_mod.prompt_for(request, stack),
                f"User request: {request}",
                local=False,
                strong=True,
                max_tokens=4000,
                validate=usable,
            )
        except TypeError:  # simple brains in tests
            raw = self.brain.think_json(
                spec_mod.prompt_for(request, stack),
                f"User request: {request}",
                local=False,
                strong=True,
                max_tokens=4000,
            )
        spec = spec_mod.normalise(spec_mod.parse_json(raw), stack)
        if spec_mod.wants_postgres(request) and not self.database_url:
            spec["database_note"] = (
                "PostgreSQL requested: the code uses SQLAlchemy, so it runs on SQLite now and on PostgreSQL by setting DATABASE_URL in .env."
            )
        job.spec = spec
        job.set_stage(
            "spec",
            "done",
            f"{len(spec['features'])} features, {len(spec['api'])} API endpoints",
        )
        job.set_stage("design")
        pal = spec["design"].get("palette", {})
        job.note(
            f"Design system: {spec['design'].get('style', '')}; colours {', '.join(str(v) for v in list(pal.values())[:4])}; fonts {spec['design'].get('fonts')}."
        )
        job.set_stage("design", "done", str(spec["design"].get("style", ""))[:80])

        job.set_stage("scaffold")
        ws = Workspace.create(self.root, spec["name"])
        job.folder = ws.folder
        ws.save_meta("spec.json", spec)
        ws.save_meta("request.txt", request)
        job.say(spec_mod.summary(spec) + f" Folder: Jarvis Projects, {ws.folder.name}.")
        fixed = scaffold(stack, project=spec["name"], database_url=self.database_url)
        for rel, content in fixed.items():
            ws.write(rel, content)
            job.files.append({"path": rel, "agent": "jarvis", "status": "written"})
        if stack in {"fullstack", "python"}:
            extra = list(spec.get("packages", []))
            if self.database_url.startswith("postgres"):
                extra.append("psycopg2-binary")
            ws.write("requirements.txt", requirements(stack, extra))
        if stack == "fullstack":
            ws.ensure_env(
                {"DATABASE_URL": self.database_url} if self.database_url else None
            )
        ws.checkpoint("Jarvis Forge: scaffold")
        job.set_stage("scaffold", "done", str(ws.folder))

        job.set_stage("code")
        written: Dict[str, str] = {}
        for i, f in enumerate(spec["files"], 1):
            job.check()
            entry = {"path": f["path"], "agent": f["agent"], "status": "writing"}
            job.files.append(entry)
            job.set_stage("code", "running", f"{i}/{len(spec['files'])} {f['path']}")
            job.note(f"{f['agent'].title()} agent writing {f['path']}…")
            try:
                ws.path(f["path"])
            except UnsafePath as exc:
                entry["status"] = f"skipped ({exc})"
                continue
            try:
                text = codegen.write_file(self.brain, spec, fixed, written, f)
            except Exception as exc:
                # No model gave usable code right now: leave it empty; the repair
                # stage sees the placeholder and writes it again.
                job.note(f"Couldn't write {f['path']} yet ({str(exc)[:100]}); I'll retry it in the repair stage.")
                text = ""
            ws.write(f["path"], text)
            written[f["path"]] = text
            entry["status"] = f"{len(text.splitlines())} lines" if text else "retry later"
            # Show the work: each file opens in VS Code as soon as it is written.
            self.open_editor(ws.folder, ws.folder / f["path"])
        ws.checkpoint("Jarvis Forge: first version")
        job.set_stage("code", "done", f"{len(written)} files")
        self._pipeline(job, ws, spec, request)

    def fix(self, job: Job) -> None:
        """Continue a project: write files an interrupted build never wrote, then test and repair."""
        ws, spec = self._load(job)
        for key in ("spec", "design", "scaffold"):
            job.stages[key] = "skipped"
        missing = [
            f
            for f in spec.get("files", [])
            if f.get("path") and not (ws.folder / f["path"]).exists()
        ]
        if missing and spec.get("stack") in {"static", "fullstack", "python"}:
            job.say(
                f"Continuing {spec['name']}: {len(missing)} file(s) were never written, so I'll write them first, then test and fix everything."
            )
            fixed = scaffold(
                spec["stack"], project=spec["name"], database_url=self.database_url
            )
            written = {p: c for p, c in ws.snapshot().items()}
            job.set_stage("code", "running", f"resuming: {len(missing)} missing")
            for i, f in enumerate(missing, 1):
                job.check()
                try:
                    ws.path(f["path"])
                except UnsafePath:
                    continue
                job.note(
                    f"{str(f.get('agent', 'code')).title()} agent writing {f['path']} (resumed)…"
                )
                try:
                    text = codegen.write_file(self.brain, spec, fixed, written, f)
                except Exception as exc:
                    job.note(f"Couldn't write {f['path']} yet ({str(exc)[:100]}).")
                    text = ""
                ws.write(f["path"], text)
                written[f["path"]] = text
                self.open_editor(ws.folder, ws.folder / f["path"])
                job.files.append(
                    {
                        "path": f["path"],
                        "agent": f.get("agent", ""),
                        "status": f"{len(text.splitlines())} lines",
                    }
                )
            ws.checkpoint("Jarvis Forge: resumed build")
            job.set_stage("code", "done", f"{len(missing)} file(s) written on resume")
        else:
            job.stages["code"] = "skipped"
            job.say(f"Checking {spec['name']} and fixing what's broken.")
        self._pipeline(
            job,
            ws,
            spec,
            job.request or ws.load_meta("request.txt", "") or spec.get("objective", ""),
        )

    def test(self, job: Job) -> None:
        ws, spec = self._load(job)
        for key in ("spec", "design", "scaffold", "code", "repair", "cicd"):
            job.stages[key] = "skipped"
        self._environment(job, ws, spec)
        levels = self._test_all(job, ws, spec)
        ok = all(lv.ok or lv.skipped for lv in levels)
        job.message = (
            f"All tests passed for {spec['name']}: {testing.report(levels)}."
            if ok
            else f"{len(testing.all_problems(levels, 99))} problems in {spec['name']}: {testing.report(levels)}. Say 'fix all errors' and I'll repair them."
        )
        if ok:
            self._launch(job, ws, spec)
        job.status = "done" if ok else "failed"

    def run(self, job: Job) -> None:
        ws, spec = self._load(job)
        for key, _ in list(job.stages.items()):
            job.stages[key] = "skipped"
        self._environment(job, ws, spec)
        self._launch(job, ws, spec)
        job.message = (
            f"{spec['name']} is running at {job.url}"
            if job.url
            else f"{spec['name']} opened."
        )

    def improve(self, job: Job) -> None:
        ws, spec = self._load(job)
        for key in ("spec", "design", "scaffold"):
            job.stages[key] = "skipped"
        job.set_stage("code", "running", "applying your change")
        job.say(f"Working on it: {job.request}")
        files = ws.snapshot()
        import json as _json

        prompt = _CHANGE_PROMPT.format(
            request=job.request,
            spec=_json.dumps(
                {
                    k: spec.get(k)
                    for k in ("name", "objective", "features", "design", "api")
                }
            )[:5000],
            protected=", ".join(sorted(PROTECTED)),
            files=repair.files_for_prompt(files, focus=[], budget=45000),
        )
        plan = repair.parse(self.brain.write(prompt, max_tokens=8000, strong=True))
        changed = self._apply(job, ws, plan)
        job.note(f"Changed {', '.join(changed) or 'nothing'}. {plan.root_cause}")
        ws.checkpoint(f"Jarvis Forge: {job.request[:60]}")
        job.set_stage("code", "done", f"{len(changed)} files changed")
        self._pipeline(job, ws, spec, job.request)

    # ── pipeline ─────────────────────────────────────────────────────
    def _pipeline(
        self, job: Job, ws: Workspace, spec: Dict[str, Any], request: str
    ) -> None:
        if not self._environment(job, ws, spec):
            job.status = "done"
            job.message = (
                f"{spec['name']} is written and open in VS Code. I asked to run and test it but heard no answer, "
                "so I haven't run it. Say 'fix all errors' or 'continue building' when you're ready."
                if getattr(job, "unanswered", False)
                else f"{spec['name']} is written and open in VS Code. I didn't run or test it, as you asked."
            )
            self._finish_ci(job, ws, spec)
            return
        levels = self._test_all(job, ws, spec)
        rounds = 0
        ux_rounds = 0
        while (
            not all(lv.ok or lv.skipped for lv in levels) and rounds < self.max_repairs
            # UI/UX polish alone gets at most 2 rounds; broken features get them all.
            and not (_only_ux(levels) and ux_rounds >= 2)
        ):
            rounds += 1
            if _only_ux(levels):
                ux_rounds += 1
            job.set_stage("repair", "running", f"round {rounds} of {self.max_repairs}")
            problems = testing.all_problems(levels)
            job.errors = [p.text() for p in problems]
            job.error_history.append(
                {
                    "round": rounds,
                    "time": time.strftime("%H:%M:%S"),
                    "problems": job.errors[:12],
                }
            )
            job.note(
                f"Repair round {rounds}: {len(problems)} problem(s). First: {problems[0].text()[:160]}"
            )
            # Files with no real code ("OK", a refusal): write them again from the
            # spec instead of asking for edits to something that isn't code.
            empty = [p.file for p in problems if p.message.startswith("PLACEHOLDER") and p.file]
            if empty:
                rewritten = self._rewrite(job, ws, spec, empty)
                ws.checkpoint(f"Jarvis Forge: rewrote {len(rewritten)} placeholder file(s)")
                job.repairs.append({"round": rounds, "root_cause": f"{len(empty)} file(s) had no real code", "files": rewritten,
                                    "problems": len(problems), "signature": "placeholder"})
                levels = self._test_all(job, ws, spec)
                remaining = len(testing.all_problems(levels, 99))
                job.repairs[-1]["result"] = "all tests pass" if remaining == 0 else f"{remaining} problem(s) left"
                job.note(f"After round {rounds}: {job.repairs[-1]['result']}.")
                continue
            focus = list(dict.fromkeys(p.file for p in problems if p.file))
            if not focus:
                focus = self._guess_focus(spec, problems)
            files = ws.snapshot()
            # Same first problem as last round = the last idea didn't work: say so.
            signature = problems[0].message[:160]
            repeated = (
                bool(job.repairs) and job.repairs[-1].get("signature") == signature
            )
            extra = ""
            if spec["stack"] == "fullstack":
                extra = "Server log tail:\n" + (
                    self._server_log(ws)[-1500:] or "(none)"
                )
            if repeated:
                extra += (
                    "\nIMPORTANT: the previous round's fix did NOT solve the first problem. Reconsider the root cause "
                    "from scratch: read the exact error line, check names/imports across ALL files (e.g. a function "
                    "imported from a module that doesn't define it), and choose a different fix."
                )
            plan = repair.ask(
                self.brain,
                request=request,
                stack=spec["stack"],
                problems=[p.text() for p in problems],
                history=job.repairs,
                files=files,
                focus=focus,
                extra=extra,
            )
            self._save_reply(ws, rounds, "edits", plan.raw)
            before_count = len(testing.all_problems(levels, 99))
            before_levels = levels
            changed = self._apply(job, ws, plan)
            # Edits that didn't match (or no edit at all): ask for whole corrected
            # files, for exactly the files whose edits failed.
            want = [p for p in self._unmatched if p not in changed]
            if not changed:
                want += [p for p in focus[:3] if p not in want]
            if want:
                small = {
                    p: files[p]
                    for p in want[:4]
                    if p in files
                    and p not in repair.READ_ONLY
                    and len(files[p]) < 40000
                }
                if small:
                    job.note(
                        f"The edits didn't match the files; asking for complete corrected versions of {', '.join(small)}."
                    )
                    full = repair.ask_full(
                        self.brain,
                        problems=[p.text() for p in problems],
                        cause=plan.root_cause,
                        files=small,
                    )
                    self._save_reply(ws, rounds, "full", full.raw)
                    changed = list(dict.fromkeys(changed + self._apply(job, ws, full)))
                    plan.root_cause = plan.root_cause or full.root_cause
            if plan.packages:
                self._install(job, ws, plan.packages)
            ws.checkpoint(f"Jarvis Forge: repair round {rounds}")
            record = {
                "round": rounds,
                "root_cause": plan.root_cause,
                "files": changed,
                "problems": len(problems),
                "signature": signature,
            }
            job.repairs.append(record)
            if not changed and not plan.packages:
                record["result"] = "no applicable edit"
                job.note(
                    "No change could be applied this round (the model's reply is saved in .jarvis/repairs)."
                )
            levels = self._test_all(
                job, ws, spec
            )  # never claim a fix without re-running
            remaining = len(testing.all_problems(levels, 99))
            if changed and remaining > before_count:
                # This round made things worse: undo it (checkpoint rollback).
                for rel in changed:
                    if rel in files:
                        ws.write(rel, files[rel])
                    else:
                        try:
                            ws.path(rel).unlink()
                        except (OSError, UnsafePath):
                            pass
                ws.checkpoint(f"Jarvis Forge: rolled back repair round {rounds}")
                job.note(
                    f"Round {rounds} made it worse ({before_count} -> {remaining} problems); "
                    "I undid it and will try a different fix."
                )
                record["result"] = f"rolled back ({before_count} -> {remaining} problems)"
                record["root_cause"] = (record["root_cause"] or "") + " [rolled back: made it worse]"
                levels = before_levels
                continue
            record["result"] = (
                "all tests pass" if remaining == 0 else f"{remaining} problem(s) left"
            )
            job.note(f"After round {rounds}: {record['result']}.")
        polish = _only_ux(levels)  # everything works; only UI/UX polish items left
        ok = all(lv.ok or lv.skipped for lv in levels) or polish
        job.set_stage(
            "repair",
            "done" if ok else "failed",
            f"{rounds} round(s)" if rounds else "nothing to fix",
        )
        job.errors = [p.text() for p in testing.all_problems(levels)]
        self._finish_ci(job, ws, spec)
        self._launch(job, ws, spec)
        evidence = self._evidence(levels)
        if ok:
            job.status = "done"
            job.message = f"Done. {spec['name']} works: {evidence}." + (
                f" It's open at {job.url}." if job.url else ""
            )
            if polish:
                job.message += (
                    f" {len(job.errors)} UI polish item(s) are left, e.g. "
                    f"{job.errors[0].split('UX', 1)[-1].lstrip(': on/')[:140]}. Say 'improve the UI' to polish them."
                )
        else:
            job.status = "failed"
            first = (job.errors[0].splitlines() or [""])[0][:200] if job.errors else ""
            where = (
                f"It's open at {job.url}, but" if job.url else "It is NOT running yet:"
            )
            tried = "; ".join(
                f"round {r['round']}: {r.get('root_cause') or 'no fix applied'}"
                for r in job.repairs[-3:]
            )
            job.message = (
                f"{spec['name']} is built. {where} {len(job.errors)} problem(s) are left after {rounds} repair round(s). "
                f"First: {first}. What I tried: {tried or 'nothing yet'}. "
                "Say 'fix all errors' to keep going; the Project Builder page has the full error and logs."
            )
        ws.save_meta(
            "history.json",
            {"errors": job.error_history, "repairs": job.repairs, "tests": job.tests},
        )

    def _environment(self, job: Job, ws: Workspace, spec: Dict[str, Any]) -> bool:
        """Install packages into the project's own venv. Asks once before running code."""
        if spec["stack"] == "static":
            job.set_stage("install", "skipped", "no installs needed")
            return True
        allowed = self.auto_run or ws.load_meta("run_ok.json", False)
        if not allowed:
            allowed = job.approve(
                f"{spec['name']} is written. Shall I install its packages and run it on this laptop to test and fix it?",
                why="I can only prove it works by running its tests and opening it.",
                risk="it runs code a model wrote, inside the project folder and its own environment only.",
                undo="delete the project folder; nothing outside it is changed.",
            )
            if allowed:
                ws.save_meta("run_ok.json", True)
        if not allowed:
            for k in (
                "install",
                "static",
                "backend",
                "unit",
                "browser",
                "e2e",
                "repair",
                "launch",
            ):
                job.stages[k] = "skipped"
            return False
        job.set_stage("install")
        pkgs = (
            [
                ln.strip()
                for ln in (ws.folder / "requirements.txt")
                .read_text(encoding="utf-8")
                .splitlines()
            ]
            if (ws.folder / "requirements.txt").exists()
            else []
        )
        ok = self._install(job, ws, pkgs)
        job.set_stage(
            "install", "done" if ok else "failed", f"{len(pkgs)} packages in .venv"
        )
        return True

    def _install(self, job: Job, ws: Workspace, packages: List[str]) -> bool:
        safe, ask = split_requirements(packages)
        if ask and job.approve(
            f"The project also wants these packages: {', '.join(ask)}. Install them?",
            why="they aren't on my list of well-known safe packages.",
            risk="a package runs its own code when installed, only inside this project's environment.",
            undo="delete the project's .venv folder.",
        ):
            safe += ask
        ok, out = pip_install(ws.folder, safe, job.note)
        if not ok:
            job.note("Package install failed:\n" + out[-800:])
        return ok

    def _test_all(
        self, job: Job, ws: Workspace, spec: Dict[str, Any]
    ) -> List[testing.Level]:
        levels: List[testing.Level] = []
        stack = spec["stack"]

        def run(key: str, fn) -> testing.Level:
            job.set_stage(key)
            lv = fn()
            levels.append(lv)
            status = "skipped" if lv.skipped else ("done" if lv.ok else "failed")
            job.tests[key] = {
                "status": status,
                "problems": [p.text()[:300] for p in lv.problems[:8]],
                "evidence": lv.evidence,
            }
            job.set_stage(
                key,
                status,
                f"{len(lv.problems)} problem(s)"
                if lv.problems
                else (
                    lv.evidence.get("note") or "passed" if not lv.skipped else "skipped"
                ),
            )
            if lv.evidence.get("screenshots"):
                job.screens = list(lv.evidence["screenshots"])
            return lv

        st = run("static", lambda: testing.static_checks(ws, stack))
        if stack == "python":
            run("unit", lambda: testing.unit_tests(ws))
            run("backend", lambda: self._run_python_main(ws))
            for k in ("browser", "e2e"):
                job.stages[k] = "skipped"
            return levels
        if (
            stack == "fullstack"
            and not st.ok
            and any("Importing the backend failed" in p.message for p in st.problems)
        ):
            for k in ("backend", "unit", "browser", "e2e"):
                job.stages[k] = "skipped"
            return levels  # can't start a server that doesn't import: fix that first
        url = self._serve(job, ws, spec)
        if stack == "fullstack":
            be = run(
                "backend",
                lambda: testing.backend_checks(ws, url, lambda: self._server_log(ws)),
            )
            run("unit", lambda: testing.unit_tests(ws))
            if not be.ok:
                for k in ("browser", "e2e"):
                    job.stages[k] = "skipped"
                return levels
        else:
            job.stages["backend"] = job.stages["unit"] = "skipped"
        if self.browser_tests:
            wants_form = bool(
                re.search(
                    r"\b(?:form|contact|log ?in|sign ?up|register|checkout|subscribe|booking)\b",
                    " ".join(spec.get("features") or []) + " " + " ".join(spec.get("pages") or []),
                    re.I,
                )
            )
            run(
                "browser",
                lambda: testing.browser_checks(
                    ws, url, reviewer=self._visual_reviewer(spec), expect_form=wants_form
                ),
            )
            if stack == "fullstack":
                run("e2e", lambda: testing.e2e_tests(ws, url))
            else:
                job.stages["e2e"] = "skipped"
        return levels

    def _visual_reviewer(self, spec: Dict[str, Any]) -> Optional[Callable[[bytes], Any]]:
        """A vision model looks at the screenshot like a strict design reviewer."""
        see = getattr(self.brain, "see", None)
        if see is None or not getattr(self.brain, "vision", None):
            return None
        brief = (
            f"Product: {spec.get('name')}. Planned features: {'; '.join((spec.get('features') or [])[:6])}. "
            f"Planned style: {(spec.get('design') or {}).get('style', '')}."
        )

        def review(jpeg: bytes) -> Any:
            raw = see(VISUAL_PROMPT.format(brief=brief), jpeg)
            return parse_visual_review(raw)

        return review

    def _run_python_main(self, ws: Workspace) -> testing.Level:
        lv = testing.Level("backend")
        py = venv_python(ws.folder)
        code, out = run_cmd(
            [str(py) if py.exists() else sys.executable, "main.py"],
            ws.folder,
            timeout=30,
        )
        lv.evidence["output"] = out[-600:]
        if code not in (0, 124):
            f, ln = testing._locate(ws, out)
            lv.fail("python main.py failed:\n" + out.strip()[-1500:], f, ln)
        return lv

    def _serve(self, job: Job, ws: Workspace, spec: Dict[str, Any]) -> str:
        if spec["stack"] == "static":
            srv = self._static.get(str(ws.folder))
            if srv is None:
                srv = testing.static_server(ws.folder)
                self._static[str(ws.folder)] = srv
            return srv.url
        port = free_port()
        server = self.servers.start(
            ws.folder,
            [str(venv_python(ws.folder)), "run.py"],
            port,
            health="/api/health",
        )
        job.note(
            f"Backend {'running' if server.alive else 'did not start'} on port {port}."
        )
        return server.url

    def _server_log(self, ws: Workspace) -> str:
        s = self.servers.get(ws.folder) or self.servers._by_folder.get(str(ws.folder))
        return s.tail(60) if s else ""

    def _launch(self, job: Job, ws: Workspace, spec: Dict[str, Any]) -> None:
        job.set_stage("launch")
        if spec["stack"] == "python":
            job.set_stage("launch", "skipped", "a Python program has no web page")
            return
        url = ""
        if spec["stack"] == "static":
            url = self._serve(job, ws, spec)
        else:
            server = self.servers.get(ws.folder)
            if server is None:
                url = self._serve(job, ws, spec)
            else:
                url = server.url
        code, _ = http_get(url)
        if code == 200:  # only open what really answers
            job.url = url
            self.open_browser(url)
            job.set_stage("launch", "done", url)
        else:
            job.set_stage("launch", "failed", f"{url} answered {code or 'nothing'}")

    def _finish_ci(self, job: Job, ws: Workspace, spec: Dict[str, Any]) -> None:
        job.set_stage("cicd")
        how = ws.checkpoint("Jarvis Forge: tested build")
        has_ci = (ws.folder / ".github" / "workflows" / "ci.yml").exists()
        job.set_stage(
            "cicd",
            "done",
            f"{'git commit' if how == 'git' else 'backup copy'}{' + GitHub Actions CI' if has_ci else ''}",
        )

    # ── helpers ──────────────────────────────────────────────────────
    def _apply(self, job: Job, ws: Workspace, plan: repair.RepairPlan) -> List[str]:
        changed: List[str] = []
        self._unmatched: List[str] = []
        for edit in plan.edits:
            rel = edit.path.replace("\\", "/").lstrip("./")
            if rel in repair.READ_ONLY:
                job.note(f"Ignored an edit to the read-only file {rel}.")
                continue
            try:
                target = ws.path(rel)
            except UnsafePath as exc:
                job.note(f"Refused edit: {exc}")
                continue
            current = target.read_text(encoding="utf-8") if target.exists() else ""
            if edit.kind == "search" and not target.exists():
                job.note(f"Edit for a missing file {rel} skipped.")
                continue
            new, ok = repair.apply_edit(current, edit)
            if not ok:
                job.note(f"An edit to {rel} didn't match the current file.")
                if rel not in self._unmatched:
                    self._unmatched.append(rel)
                continue
            ws.write(rel, new)
            if rel not in changed:
                changed.append(rel)
                job.note(f"Edited {rel} ({edit.kind}).")
                self.open_editor(ws.folder, target)  # show the edited file
        return changed

    def _rewrite(self, job: Job, ws: Workspace, spec: Dict[str, Any], paths: List[str]) -> List[str]:
        """Write files again from the spec (used for placeholder/empty files)."""
        fixed = scaffold(spec["stack"], project=spec["name"], database_url=self.database_url)
        by_path = {f["path"]: f for f in spec.get("files", [])}
        done = {p: c for p, c in ws.snapshot().items() if p not in paths}
        out: List[str] = []
        for rel in paths:
            job.check()
            f = by_path.get(rel) or {"path": rel, "agent": "backend" if rel.endswith(".py") else "frontend", "purpose": ""}
            job.note(f"{str(f.get('agent', 'code')).title()} agent rewriting {rel} (it had no real code)…")
            try:
                text = codegen.write_file(self.brain, spec, fixed, done, f)
            except Exception as exc:
                job.note(f"Couldn't rewrite {rel}: {str(exc)[:120]}")
                continue
            ws.write(rel, text)
            done[rel] = text
            out.append(rel)
            self.open_editor(ws.folder, ws.folder / rel)
        return out

    def _save_reply(self, ws: Workspace, rnd: int, kind: str, text: str) -> None:
        """Keep the model's raw repair reply, so failed repairs can be diagnosed."""
        try:
            folder = ws.meta / "repairs"
            folder.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%H%M%S")
            (folder / f"round{rnd}-{kind}-{stamp}.md").write_text(
                text or "(empty reply)", encoding="utf-8"
            )
        except OSError:
            pass

    def _guess_focus(
        self, spec: Dict[str, Any], problems: List[testing.Problem]
    ) -> List[str]:
        text = " ".join(p.message for p in problems).lower()
        files = [f["path"] for f in spec.get("files", [])]
        if any(
            w in text
            for w in ("javascript", "console", "page", "horizontal", "browser")
        ):
            return [f for f in files if f.endswith((".js", ".html", ".css"))][:5]
        return [f for f in files if f.endswith(".py")][:5]

    def _load(self, job: Job):
        if not job.folder:
            raise RuntimeError("no project to work on yet")
        ws = Workspace(Path(job.folder))
        spec = ws.load_meta("spec.json", None)
        if not isinstance(spec, dict):
            files = ws.files()
            stack = (
                "fullstack"
                if "run.py" in files
                else ("python" if "main.py" in files else "static")
            )
            spec = {
                "name": ws.folder.name,
                "stack": stack,
                "files": [{"path": f, "agent": "frontend"} for f in files],
                "design": {},
                "features": [],
                "api": [],
            }
        job.spec = spec
        return ws, spec

    def _evidence(self, levels: List[testing.Level]) -> str:
        bits = []
        for lv in levels:
            if lv.skipped:
                continue
            e = lv.evidence
            if lv.name == "static":
                bits.append(f"{e.get('files_checked', 0)} files checked")
            elif lv.name == "backend" and "get_endpoints_checked" in e:
                bits.append(f"{e['get_endpoints_checked']} API endpoints answered")
            elif lv.name == "unit":
                bits.append(f"{e.get('passed', 0)} unit tests passed")
            elif lv.name == "browser":
                bits.append(
                    f"{len(e.get('pages', []))} pages, {e.get('buttons_clicked', 0)} buttons and {e.get('forms_submitted', 0)} forms tested in a browser"
                )
                if "visual_score" in e:
                    bits.append(f"design review {e['visual_score']}/10")
            elif lv.name == "e2e":
                bits.append(f"{e.get('passed', 0)} workflow test(s) passed")
        return "; ".join(bits)


def is_project_url(url: str) -> bool:
    return bool(re.match(r"^http://127\.0\.0\.1:\d+/", url or ""))
