# ruff: noqa: E501
"""The QA agent: every test level, with evidence.

A project is never reported as working just because a server started.
Each level returns a ``Level`` with pass/fail, the problems found (file, line
and message where known) and evidence (counts, screenshots).

Levels:
1. static   Python compile, imports, JS syntax, missing local files in HTML
2. backend  start the server from the project venv, /api/health, every GET
            endpoint without parameters must not return 5xx
3. unit     pytest (tests/ except the browser test)
4. browser  Playwright: open every page, click links and buttons, fill and
            submit forms, console errors, failed requests, desktop + mobile
            screenshots, horizontal overflow on mobile
5. e2e      the project's own Playwright workflow test (tests/e2e_test.py)
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from openjarvis.desktop.forge.workspace import Workspace, http_get, run_cmd, venv_python


@dataclass
class Problem:
    level: str
    message: str
    file: str = ""
    line: int = 0

    def text(self) -> str:
        where = (
            f"{self.file}:{self.line} "
            if self.file and self.line
            else (f"{self.file} " if self.file else "")
        )
        return f"[{self.level}] {where}{self.message}"


@dataclass
class Level:
    name: str
    ok: bool = True
    skipped: bool = False
    problems: List[Problem] = field(default_factory=list)
    evidence: Dict[str, Any] = field(default_factory=dict)

    def fail(self, message: str, file: str = "", line: int = 0) -> None:
        self.ok = False
        self.problems.append(Problem(self.name, message[:1500], file, line))


_TB_FILE = re.compile(r'File "([^"]+)", line (\d+)')


def _locate(ws: Workspace, text: str) -> tuple:
    """(project file, line) of the last project frame in a traceback."""
    found = ("", 0)
    root = str(ws.folder.resolve()).replace("\\", "/").rstrip("/").lower() + "/"
    for m in _TB_FILE.finditer(text or ""):
        path = m.group(1).replace("\\", "/")
        low = path.lower()
        if "/.venv/" in low or "site-packages" in low or "/lib/python" in low:
            continue
        if low.startswith(root):
            found = (path[len(root) :], int(m.group(2)))
        elif not path.startswith("/") and ":" not in path and not path.startswith("<"):
            found = (path, int(m.group(2)))
    return found


# ── level 1 ──────────────────────────────────────────────────────────


def static_checks(ws: Workspace, stack: str) -> Level:
    lv = Level("static")
    files = ws.files()
    from openjarvis.desktop.forge.codegen import looks_like_file

    for rel in files:
        if rel.endswith((".py", ".html", ".css", ".js", ".mjs", ".json")) and not rel.endswith("__init__.py"):
            try:
                body = ws.read(rel)
            except Exception:
                continue
            if not looks_like_file(rel, body):
                lv.fail(f"PLACEHOLDER: {rel} has no real code (it contains {' '.join(body.split())[:40]!r}); it must be rewritten.", rel)
    py = [f for f in files if f.endswith(".py")]
    if py:
        code, out = run_cmd(
            [sys.executable, "-m", "py_compile", *py], ws.folder, timeout=60
        )
        if code != 0:
            for block in re.split(r"(?=  File \")|(?=Sorry:)", out):
                if block.strip():
                    f, ln = _locate(ws, block)
                    lv.fail(block.strip()[-600:], f, ln)
    for js in [f for f in files if f.endswith((".js", ".mjs"))]:
        err = js_syntax_error(ws.folder / js)
        if err:
            m = re.search(r":(\d+)", err)
            lv.fail(f"JavaScript syntax error: {err}", js, int(m.group(1)) if m else 0)
    # JS modules and data files the code loads must exist.
    for js in [f for f in files if f.endswith((".js", ".mjs"))]:
        src = ws.read(js)
        here = (ws.folder / js).parent
        web_root = ws.folder / "static" if stack == "fullstack" else ws.folder
        for ref in re.findall(
            r"""(?:\bimport\s[^'"]*?from\s*|\bimport\s*\(\s*|\bimport\s+)['"]([^'"]+)['"]""", src
        ):
            if not ref.startswith((".", "/")):
                continue  # a package or URL
            target = (web_root / ref.lstrip("/")) if ref.startswith("/") else (here / ref)
            if not target.exists():
                lv.fail(f"{js} imports a missing file: {ref}", js)
        for ref in re.findall(r"""\bfetch\(\s*['"]([^'"?#]+\.json)['"]""", src):
            if re.match(r"^(?:https?:|//)", ref):
                continue
            if not (web_root / ref.lstrip("./")).exists() and not (here / ref).exists():
                lv.fail(f"{js} fetches a missing file: {ref}", js)
    _consistency(ws, files, lv)
    for html in [f for f in files if f.endswith(".html")]:
        text = ws.read(html)
        base = (ws.folder / html).parent
        for ref in re.findall(r'(?:src|href)\s*=\s*["\']([^"\'#?]+)', text):
            if re.match(
                r"^(?:https?:|//|data:|mailto:|tel:|javascript:)", ref
            ) or ref in {"/", ""}:
                continue
            if stack == "fullstack" and ref.startswith("/api"):
                continue
            target = (
                (ws.folder / "static" / ref.lstrip("/"))
                if (stack == "fullstack" and ref.startswith("/"))
                else (base / ref)
            )
            if not target.exists():
                lv.fail(f"{html} links to a missing file: {ref}", html)
    if stack == "fullstack":
        py_exe = venv_python(ws.folder)
        if py_exe.exists():
            code, out = run_cmd(
                [str(py_exe), "-c", "import app.main"], ws.folder, timeout=90
            )
            if code != 0:
                f, ln = _locate(ws, out)
                lv.fail("Importing the backend failed:\n" + out.strip()[-1500:], f, ln)
    lv.evidence["files_checked"] = len(files)
    return lv


_CLASS_ATTR = re.compile(r"""\bclass(?:Name)?\s*=\s*["'`]([^"'`$]+)["'`]""")
_CLASS_JS = re.compile(r"""classList\.(?:add|toggle|contains|replace)\(\s*["']([\w-]+)["']""")
_CSS_CLASS = re.compile(r"\.(-?[_a-zA-Z][\w-]*)")
_ID_ATTR = re.compile(r"""\bid\s*=\s*["'`]([\w-]+)["'`]""")
_ID_JS = re.compile(r"""getElementById\(\s*["']([\w-]+)["']\)|querySelector(?:All)?\(\s*["']#([\w-]+)["']\)""")


def _consistency(ws: Workspace, files: List[str], lv: Level) -> None:
    """HTML, CSS and JS must agree on class names and ids.

    The Neon Portfolio styled classes the HTML never used, and its JS looked
    for containers that didn't exist, so the page rendered empty with no error.
    """
    html = {f: ws.read(f) for f in files if f.endswith(".html")}
    js = {f: ws.read(f) for f in files if f.endswith((".js", ".mjs")) and "/tests/" not in f and not f.startswith("tests/")}
    css = "\n".join(ws.read(f) for f in files if f.endswith(".css"))
    if not html:
        return
    used: Dict[str, str] = {}
    for f, text in list(html.items()) + list(js.items()):
        for group in _CLASS_ATTR.findall(text):
            for c in group.split():
                if re.match(r"^-?[_a-zA-Z][\w-]*$", c):
                    used.setdefault(c, f)
        for c in _CLASS_JS.findall(text):
            used.setdefault(c, f)
    defined = set(_CSS_CLASS.findall(re.sub(r"/\*.*?\*/|url\([^)]*\)", "", css, flags=re.S)))
    if css.strip() and len(used) >= 6:
        missing = [c for c in used if c not in defined]
        if len(missing) / len(used) >= 0.4:
            lv.fail(
                f"The CSS doesn't match the HTML: {len(missing)} of {len(used)} classes used in the pages "
                f"have no style rule (e.g. {', '.join(missing[:8])}). Style exactly the classes the HTML uses.",
                next(f for f in files if f.endswith(".css")),
            )
    ids = set()
    for text in list(html.values()) + list(js.values()):
        ids.update(_ID_ATTR.findall(text))
        ids.update(re.findall(r"""\.id\s*=\s*["'`]([\w-]+)["'`]""", text))
    for f, text in js.items():
        wanted = {a or b for a, b in _ID_JS.findall(text)}
        lost = sorted(w for w in wanted if w not in ids)
        if lost:
            lv.fail(
                f"{f} looks for element id(s) that no page has: {', '.join('#' + x for x in lost[:8])}. "
                "Use the ids that exist in the HTML (or add those elements).",
                f,
            )


def js_syntax_error(path: Path) -> str:
    """Parse a JS file with Node if available, else with the browser's parser."""
    node = shutil.which("node")
    if node:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / (path.stem + ".mjs")
            src = path.read_text(encoding="utf-8", errors="replace")
            copy.write_text(src, encoding="utf-8")
            code, out = run_cmd([node, "--check", str(copy)], Path(tmp), timeout=30)
            if code != 0 and "Cannot use import" not in out:
                lines = [ln for ln in out.splitlines() if ln.strip()]
                where = next((ln for ln in lines if copy.name in ln), "")
                msg = next(
                    (ln for ln in lines if "Error" in ln),
                    lines[-1] if lines else "syntax error",
                )
                m = re.search(r":(\d+)$", where.strip())
                return f"{msg.strip()}" + (f" (line {m.group(1)})" if m else "")
            if code != 0:
                return ""
            return ""
    return _browser_parse(path)


def _browser_parse(path: Path) -> str:
    out: List[str] = []

    def run() -> None:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                b = _launch(p)
                page = b.new_page()
                src = path.read_text(encoding="utf-8", errors="replace")
                msg = page.evaluate(
                    """code => { const body = code.replace(/^\\s*import\\s[^;]*;?\\s*$/gm, '').replace(/^\\s*export\\s+(default\\s+)?/gm, '');
                       try { new Function(body); return ''; } catch (e) { return String(e.message); } }""",
                    src,
                )
                out.append(msg)
                b.close()
        except Exception:
            out.append("")

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(40)
    return out[0] if out else ""


def _launch(p):
    try:
        return p.chromium.launch(headless=True)
    except Exception:
        return p.chromium.launch(channel="chrome", headless=True)


# ── level 2 ──────────────────────────────────────────────────────────


def backend_checks(
    ws: Workspace, base_url: str, server_log: Callable[[], str]
) -> Level:
    lv = Level("backend")
    code, body = http_get(base_url.rstrip("/") + "/api/health")
    lv.evidence["health"] = code
    if code != 200:
        lv.fail(
            f"GET /api/health returned {code or 'no answer'}. Server log:\n{server_log()[-1500:]}"
        )
        return lv
    code, body = http_get(base_url.rstrip("/") + "/openapi.json")
    tried = 0
    if code == 200:
        try:
            paths = json.loads(body).get("paths", {})
        except ValueError:
            paths = {}
        for path, ops in paths.items():
            if "get" not in ops or "{" in path or not path.startswith("/api"):
                continue
            tried += 1
            c, b = http_get(base_url.rstrip("/") + path)
            if c >= 500 or c == 0:
                log = server_log()
                f, ln = _locate(ws, log)
                lv.fail(
                    f"GET {path} -> {c or 'no answer'}. Server log:\n{log[-1200:]}",
                    f,
                    ln,
                )
    lv.evidence["get_endpoints_checked"] = tried
    code, _ = http_get(base_url)
    lv.evidence["homepage"] = code
    if code != 200:
        lv.fail(
            f"The homepage {base_url} returned {code}: the frontend isn't being served."
        )
    return lv


# ── level 3 ──────────────────────────────────────────────────────────


def unit_tests(ws: Workspace) -> Level:
    lv = Level("unit")
    tests = [
        f
        for f in ws.files()
        if f.startswith("tests/")
        and f.endswith(".py")
        and "e2e" not in f
        and f != "tests/conftest.py"
    ]
    if not tests:
        lv.skipped = True
        return lv
    py = venv_python(ws.folder)
    exe = str(py) if py.exists() else sys.executable
    code, out = run_cmd(
        [
            exe,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--tb=short",
            "--ignore=tests/e2e_test.py",
            "tests",
        ],
        ws.folder,
        timeout=240,
    )
    m = re.search(r"(\d+) passed", out)
    lv.evidence["passed"] = int(m.group(1)) if m else 0
    m = re.search(r"(\d+) failed", out)
    lv.evidence["failed"] = int(m.group(1)) if m else 0
    if code != 0:
        blocks = re.split(r"\n_{3,} (.+?) _{3,}\n", out)
        if len(blocks) > 1:
            for i in range(1, len(blocks) - 1, 2):
                f, ln = _locate(ws, blocks[i + 1])
                lv.fail(
                    f"Test {blocks[i]} failed:\n{blocks[i + 1].strip()[-1200:]}", f, ln
                )
        else:
            f, ln = _locate(ws, out)
            lv.fail("pytest failed:\n" + out.strip()[-1800:], f, ln)
    return lv


# ── UI/UX audit (run inside the page) ────────────────────────────────

UX_AUDIT_JS = r"""() => {
  const out = [];
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const name = (e) => (e.getAttribute('aria-label') || e.getAttribute('title') || e.innerText || e.value || '').trim();
  if (!document.title.trim()) out.push('The page has no <title>.');
  if (!document.documentElement.getAttribute('lang')) out.push('<html> has no lang attribute (screen readers need it).');
  if (!document.querySelector('meta[name=viewport]')) out.push('No <meta name="viewport">: the site will not scale on phones.');
  const imgs = [...document.querySelectorAll('img')].filter(i => vis(i) && !i.hasAttribute('alt'));
  if (imgs.length) out.push(`${imgs.length} image(s) have no alt text, e.g. ${imgs[0].getAttribute('src')}.`);
  const fields = [...document.querySelectorAll('input, select, textarea')].filter(f => {
    const t = (f.type || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'reset'].includes(t) || !vis(f)) return false;
    const lab = (f.id && document.querySelector(`label[for="${CSS.escape(f.id)}"]`)) || f.closest('label');
    return !lab && !f.getAttribute('aria-label') && !f.getAttribute('aria-labelledby');
  });
  if (fields.length) out.push(`${fields.length} form field(s) have no label, e.g. ${fields[0].outerHTML.slice(0, 90)}.`);
  const nameless = [...document.querySelectorAll('button, a[href], [role=button]')].filter(b => vis(b) && !name(b));
  if (nameless.length) out.push(`${nameless.length} button(s)/link(s) have no text or aria-label, e.g. ${nameless[0].outerHTML.slice(0, 90)}.`);
  const rgb = (c) => (c.match(/[\d.]+/g) || []).map(Number);
  const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const bgOf = (e) => { for (let n = e; n; n = n.parentElement) { const s = getComputedStyle(n);
      if (s.backgroundImage && s.backgroundImage !== 'none') return null;
      const c = rgb(s.backgroundColor); if (c.length >= 3 && (c.length < 4 || c[3] > 0.6)) return c; }
    return [255, 255, 255]; };
  let low = [], tiny = [];
  for (const e of [...document.querySelectorAll('p, li, a, button, label, h1, h2, h3, span, td')].slice(0, 400)) {
    if (!vis(e) || !e.innerText || !e.innerText.trim() || e.children.length > 3) continue;
    const s = getComputedStyle(e); const bg = bgOf(e); const fg = rgb(s.color);
    if (parseFloat(s.fontSize) < 11) tiny.push(e.innerText.trim().slice(0, 30));
    if (!bg || fg.length < 3 || (fg[3] !== undefined && fg[3] < 0.5)) continue;
    const [a, b] = [lum(fg), lum(bg)]; const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    if (ratio < 3) low.push(`"${e.innerText.trim().slice(0, 30)}" (${ratio.toFixed(1)}:1)`);
  }
  if (low.length >= 3) out.push(`Low text contrast on ${low.length} element(s), e.g. ${low.slice(0, 3).join(', ')}. Use at least 4.5:1.`);
  if (tiny.length >= 3) out.push(`Text smaller than 11px on ${tiny.length} element(s), e.g. "${tiny[0]}".`);
  return out;
}"""

# Does the page actually LOOK built? (Neon Portfolio passed every error check
# while its main area was empty and its nav/buttons had no styling at all.)
RENDER_AUDIT_JS = r"""() => {
  const out = [];
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const textOf = (root) => { let n = 0; const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) { const p = walk.currentNode.parentElement;
      if (p && vis(p) && !p.closest('header, footer, nav, script, style, noscript')) n += walk.currentNode.textContent.trim().length; }
    return n; };
  const main = document.querySelector('main') || document.body;
  const chars = textOf(main);
  if (chars < 120) out.push(`The main content area is empty or almost empty (${chars} characters of visible text outside the header and footer): the content that should be there is missing or the JavaScript that renders it found nothing to fill.`);
  const bullets = [...document.querySelectorAll('nav li, header li')].filter(li => vis(li) && getComputedStyle(li).display === 'list-item' && getComputedStyle(li).listStyleType !== 'none');
  if (bullets.length >= 2) out.push(`The navigation shows list bullets on ${bullets.length} items: the nav is not styled (the CSS selectors don't match the HTML classes).`);
  const plain = [...document.querySelectorAll('button, input[type=submit]')].filter(b => {
    if (!vis(b)) return false; const s = getComputedStyle(b);
    return /rgb\((2[34]\d), \1, \1\)/.test(s.backgroundColor) && (s.borderStyle === 'outset' || s.borderTopStyle === 'outset' || s.fontFamily.includes('Arial') || parseFloat(s.fontSize) <= 13.4);
  });
  if (plain.length) out.push(`${plain.length} button(s) have the browser's default grey look (e.g. "${(plain[0].innerText || plain[0].value || '').trim().slice(0, 25)}"): the CSS doesn't style them.`);
  const ff = getComputedStyle(document.body).fontFamily.toLowerCase();
  if (/^"?times( new roman)?"?(,|$)|^serif$/.test(ff)) out.push('The page uses the browser default font (Times): the stylesheet is not applied to body.');
  return out;
}"""

# A fingerprint of everything a click could visibly change.
_DOM_STATE_JS = (
    "() => [location.href, document.documentElement.className, document.body.className,"
    " (() => { const t = document.body.innerHTML; let h = 0; for (let i = 0; i < t.length; i++) h = (h * 31 + t.charCodeAt(i)) | 0; return h; })(),"
    " [...document.querySelectorAll('[aria-expanded],[aria-pressed],"
    "[aria-selected],[open],dialog,.open,.active,.show,.visible,.hidden')].map(e => e.className + e.getAttribute('aria-expanded')"
    " + e.getAttribute('aria-pressed') + e.hasAttribute('open')).join('|'), localStorage.length,"
    " document.documentElement.getAttribute('data-theme') || '', window.scrollY].join('#')"
)


# ── level 4 ──────────────────────────────────────────────────────────

_RISKY_BUTTON = re.compile(r"delete|remove|logout|log out|sign out|clear|reset", re.I)


def browser_checks(
    ws: Workspace,
    url: str,
    *,
    max_pages: int = 8,
    timeout: float = 150,
    reviewer: Optional[Callable[[bytes], "tuple[int, List[str]]"]] = None,
    expect_form: bool = False,
) -> Level:
    """reviewer(jpeg) -> (score 0-10, defects): a vision model looking at the page.
    expect_form: the plan has a form (contact, login...), so one must appear."""
    lv = Level("browser")
    shots = ws.meta / "screens"
    shots.mkdir(parents=True, exist_ok=True)
    result: Dict[str, Any] = {
        "problems": [],
        "requests": [],
        "form_tags": 0,
        "jpeg": b"",
        "pages": [],
        "shots": [],
        "clicked": 0,
        "forms": 0,
    }

    def run() -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            result["skip"] = "Playwright isn't installed in Jarvis's environment."
            return
        origin = urlparse(url).netloc
        try:
            with sync_playwright() as p:
                b = _launch(p)
                ctx = b.new_context(viewport={"width": 1440, "height": 900})
                page = ctx.new_page()

                def on_console(m):
                    # "Failed to load resource" duplicates the response check below
                    if (
                        m.type == "error"
                        and "favicon" not in m.text
                        and "Failed to load resource" not in m.text
                    ):
                        result["problems"].append(
                            f"Console error on {page.url}: {m.text}"
                        )

                page.on("console", on_console)
                page.on(
                    "pageerror",
                    lambda e: result["problems"].append(
                        f"JavaScript error on {page.url}: {e}"
                    ),
                )

                def on_response(r):
                    # 5xx is always a bug; a GET that 404s is a missing page/file. 4xx answers to
                    # the test's own form data (wrong password, duplicate email) are validation.
                    bad = r.status >= 500 or (
                        r.status == 404 and r.request.method == "GET"
                    )
                    if (
                        urlparse(r.url).netloc == origin
                        and bad
                        and "favicon" not in r.url
                    ):
                        result["problems"].append(
                            f"{r.request.method} {urlparse(r.url).path} -> {r.status}"
                        )

                page.on("response", on_response)
                page.on("request", lambda r: result["requests"].append(r.url))
                page.on(
                    "requestfailed",
                    lambda r: (
                        result["problems"].append(
                            f"Request failed: {r.url} ({r.failure})"
                        )
                        if origin in r.url or r.url.startswith("file:")
                        else None
                    ),
                )

                stamp = str(int(time.time()))[-6:]
                todo, seen = [url], set()
                while todo and len(result["pages"]) < max_pages:
                    target = todo.pop(0)
                    key = target.split("#")[0]
                    if key in seen:
                        continue
                    seen.add(key)
                    page.goto(target, wait_until="networkidle", timeout=20000)
                    page.wait_for_timeout(800)
                    result["pages"].append(page.url)
                    where = urlparse(page.url).path or "/"
                    try:
                        for issue in page.evaluate(RENDER_AUDIT_JS):
                            result["problems"].append(f"RENDER on {where}: {issue}")
                        for issue in page.evaluate(UX_AUDIT_JS):
                            result["problems"].append(f"UX on {where}: {issue}")
                        result["form_tags"] += page.evaluate("() => document.querySelectorAll('form').length")
                        if len(result["pages"]) == 1:
                            result["jpeg"] = page.screenshot(
                                type="jpeg", quality=70, full_page=True,
                                clip={"x": 0, "y": 0, "width": 1440, "height": 2400},
                            )
                    except Exception:
                        pass
                    n = len(result["pages"])
                    name = f"page{n}-desktop.png"
                    page.screenshot(path=str(shots / name), full_page=False)
                    result["shots"].append(name)
                    for href in page.eval_on_selector_all(
                        "a[href]", "els => els.map(e => e.href)"
                    ):
                        if (
                            urlparse(href).netloc == origin
                            and href.split("#")[0] not in seen
                            and not href.startswith("javascript")
                        ):
                            todo.append(href)
                    # forms: fill with test data and submit
                    for i, form in enumerate(page.query_selector_all("form")[:3]):
                        try:
                            for inp in form.query_selector_all(
                                "input, textarea, select"
                            ):
                                kind = (inp.get_attribute("type") or "text").lower()
                                if (
                                    kind
                                    in {
                                        "hidden",
                                        "submit",
                                        "button",
                                        "checkbox",
                                        "radio",
                                        "file",
                                    }
                                    or not inp.is_visible()
                                ):
                                    continue
                                tag = inp.evaluate("e => e.tagName")
                                if tag == "SELECT":
                                    continue
                                val = {
                                    "email": f"forge{i}-{stamp}@test.local",
                                    "password": "Test@12345",
                                    "number": "1",
                                    "tel": "9876543210",
                                    "url": "https://example.com",
                                    "date": "2027-01-15",
                                }.get(kind, "Test value")
                                inp.fill(val, timeout=1500)
                            btn = form.query_selector(
                                "button[type=submit], button:not([type]), input[type=submit]"
                            )
                            if btn and btn.is_visible():
                                btn.click(timeout=2000)
                                page.wait_for_timeout(900)
                                result["forms"] += 1
                        except Exception:
                            pass
                    # buttons
                    dead: List[str] = []
                    for btn in page.query_selector_all("button, [role=button]")[:12]:
                        try:
                            label = (btn.inner_text() or btn.get_attribute("aria-label") or "").strip()
                            if not btn.is_visible() or _RISKY_BUTTON.search(label):
                                continue
                            if (btn.get_attribute("type") or "").lower() == "submit" or btn.evaluate("b => !!b.closest('form')"):
                                continue  # tested with the forms
                            before = page.evaluate(_DOM_STATE_JS)
                            requests_before = len(result["requests"])
                            btn.click(timeout=1500)
                            page.wait_for_timeout(350)
                            result["clicked"] += 1
                            after = page.evaluate(_DOM_STATE_JS)
                            if after == before and len(result["requests"]) == requests_before:
                                dead.append(label[:30] or "(no label)")
                            page.keyboard.press("Escape")
                        except Exception:
                            pass
                    if dead:
                        result["problems"].append(
                            f"UX: {len(dead)} button(s) do nothing visible when clicked: "
                            + ", ".join(f"'{d}'" for d in dead[:5])
                            + ". Every control must give visible feedback (change the page, open something, or show a message)."
                        )
                # mobile layout
                mob = b.new_context(
                    viewport={"width": 390, "height": 844},
                    is_mobile=True,
                    has_touch=True,
                )
                mp = mob.new_page()
                mp.goto(url, wait_until="networkidle", timeout=20000)
                mp.wait_for_timeout(600)
                mp.screenshot(path=str(shots / "home-mobile.png"))
                result["shots"].append("home-mobile.png")
                over = mp.evaluate(
                    "() => document.documentElement.scrollWidth - window.innerWidth"
                )
                if over and over > 8:
                    result["problems"].append(
                        f"On a phone screen the page is {over}px wider than the screen (horizontal scrolling)."
                    )
                b.close()
        except Exception as exc:
            result["problems"].append(
                f"Browser test could not finish: {str(exc).splitlines()[0][:300]}"
            )

    t = threading.Thread(
        target=run, daemon=True
    )  # its own Playwright, separate from the web agent's
    t.start()
    t.join(timeout)
    if result.get("skip"):
        lv.skipped = True
        lv.evidence["note"] = result["skip"]
        return lv
    if expect_form and result["pages"] and result["form_tags"] == 0:
        result["problems"].append(
            "RENDER: The plan includes a form (contact, login or sign-up) but no <form> "
            "appears on any page."
        )
    if reviewer is not None and result.get("jpeg"):
        try:
            score, defects = reviewer(result["jpeg"])
        except Exception as exc:  # the eyes are optional; never fail a build on them
            score, defects = -1, []
            lv.evidence["visual_review"] = f"unavailable ({str(exc)[:80]})"
        if score >= 0:
            lv.evidence["visual_score"] = score
            # 0-4: clearly broken or unfinished; 5-6: works but needs polish.
            tag = "RENDER" if score <= 4 else "UX"
            if score <= 6:
                for d in defects[:5] or ["looks unfinished"]:
                    result["problems"].append(
                        f"{tag}: visual review {score}/10 (a vision model looked at a screenshot): {d}"
                    )
    # Broken functionality first, then UI/UX polish (the repair loop works top-down).
    msgs = list(dict.fromkeys(result["problems"]))
    for msg in sorted(msgs, key=lambda m: m.startswith("UX")):
        lv.fail(msg)
    lv.evidence.update(
        {
            "pages": result["pages"],
            "screenshots": result["shots"],
            "buttons_clicked": result["clicked"],
            "forms_submitted": result["forms"],
        }
    )
    return lv


# ── level 5 ──────────────────────────────────────────────────────────


_NO_BROWSER = re.compile(
    r"No module named 'playwright'|Executable doesn't exist|playwright install|"
    r"BrowserType\.launch: .*(?:missing dependencies|Host system is missing)",
    re.I,
)


def e2e_tests(ws: Workspace, url: str) -> Level:
    lv = Level("e2e")
    if not (ws.folder / "tests" / "e2e_test.py").exists():
        lv.skipped = True
        return lv
    # Jarvis's own Python has Playwright; the project venv doesn't need browsers.
    try:
        import playwright.sync_api  # noqa: F401
    except Exception:
        lv.skipped = True
        lv.evidence["reason"] = "Playwright isn't installed in Jarvis's Python"
        return lv
    # Run a copy outside the project so the backend's conftest isn't loaded.
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy2(ws.folder / "tests" / "e2e_test.py", Path(tmp) / "e2e_test.py")
        code, out = run_cmd(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--tb=short",
                "e2e_test.py",
            ],
            Path(tmp),
            timeout=240,
            env={"BASE_URL": url.rstrip("/")},
        )
    out = out.replace(tmp, str(ws.folder / "tests"))
    m = re.search(r"(\d+) passed", out)
    lv.evidence["passed"] = int(m.group(1)) if m else 0
    if code == 5 or "no tests ran" in out:
        lv.fail(
            "tests/e2e_test.py contains no test functions (name them test_...).",
            "tests/e2e_test.py",
        )
    elif code != 0 and _NO_BROWSER.search(out):
        # Not the project's fault: the test browser isn't installed here.
        lv.skipped = True
        lv.evidence["reason"] = "the Playwright browser isn't installed (run: playwright install chromium)"
    elif code != 0:
        f, ln = _locate(ws, out)
        lv.fail(
            "Browser workflow test failed:\n" + out.strip()[-1800:],
            f or "tests/e2e_test.py",
            ln,
        )
    return lv


def report(levels: List[Level]) -> str:
    lines = []
    for lv in levels:
        state = (
            "skipped"
            if lv.skipped
            else ("passed" if lv.ok else f"FAILED ({len(lv.problems)})")
        )
        lines.append(f"{lv.name}: {state}")
    return ", ".join(lines)


def all_problems(levels: List[Level], limit: int = 12) -> List[Problem]:
    out: List[Problem] = []
    for lv in levels:
        out.extend(lv.problems)
    return out[:limit]


def static_server(folder: Path) -> Optional[Any]:
    """Serve a static site on a free port (so the browser tests use http://)."""
    import functools
    import http.server
    import socketserver

    from openjarvis.desktop.forge.workspace import free_port

    port = free_port(8600, 8999)
    class Quiet(http.server.SimpleHTTPRequestHandler):
        # Setting log_message on a functools.partial did nothing, so every
        # request was printed into Jarvis's own terminal.
        def log_message(self, *args: Any, **kwargs: Any) -> None:
            pass

    handler = functools.partial(Quiet, directory=str(folder))
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    httpd.url = f"http://127.0.0.1:{port}/"  # type: ignore[attr-defined]
    return httpd
